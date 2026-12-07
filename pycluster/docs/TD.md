# 技术文档

## 类层次

```mermaid
classDiagram
    class Workerable {
    }

    class Worker {
        loop
        getInstance
        testService
        waitService
        postJson
        postForm
        getInfo
        getAddr
        getLocalAddr
    }

    class Manager {
        _start_child
        _upgrade_child
        _stop_child
        _test_child
        _deploy_child
        _upload_plugin
        _download_plugin
        _clean_plugin
    }

    class Administrator {
        _
        _start_service
        _upgrade_service
        _stop_service
        _debug
        _view_log
    }

    Workerable <|-- Worker
    
    Worker <|-- Manager

    Manager <|-- Administrator

```

- **Workerable** 定义应用或服务的基础接口。
- **Worker** 实现 Web 请求调度。
- **Manager** 提供子服务和插件管理 API。
- **Administrator** 提供子服务管理界面，页面路由包括 `/`、`/start_service`、`/upgrade_service`、`/stop_service`、`/view_log` 和 `/debug`。

## 系统架构

```mermaid
flowchart TD
    s1["admin（administrator）"]

    a["a（业务插件）"]
    s2["s2（administrator）"]
    
    d["d（业务插件）"]
    e["e（业务插件）"]

    s1 --> a
    s1 --> s2

    s2 --> d
    s2 --> e
```

- 一个集群由根 administrator 服务和它管理的子服务组成。子 administrator 服务也可以管理自己的子服务。
- 箭头表示上级启动和停止下级服务。业务插件通常位于叶节点。
- 启用 Caddy 后，同一域名可容纳多个集群，路由 ID 为 `<cluster>-<id>`，服务入口为 `https://<host>/<cluster>/<id>/`。

### 子服务代理

父服务通过 `/proxy/<子服务 ID>/<路径>` 向已登记的子服务转发普通 HTTP、SSE 和 WebSocket。子服务 ID 对应配置中的 `id` 字段。省略路径时转发到子服务的根路径，查询参数会一并转发。

以下示例假设父服务的 ID 为 `admin`，集群为 `default`，子服务的 ID 为 `hello1`。

| 访问方式 | 子服务的 `/get_info` 地址 |
| --- | --- |
| 直接访问父服务 | `http://127.0.0.1:8000/proxy/hello1/get_info` |
| 经 Caddy 访问父服务 | `https://example.com/default/admin/proxy/hello1/get_info` |

SSE 沿用对应的 HTTP 或 HTTPS 地址，WebSocket 使用 `ws://` 或 `wss://`。子服务需实现相应端点。父服务根据子服务自身的证书配置选择上游协议。

### Store

每个服务实例在集群共享的 SQLite 数据库中使用独立的状态表 `t_<服务 ID>`。服务启动时先调用 `set_store_table(service_id)` 指定表名，再调用 `open_database(conn, plugin_module=...)` 初始化数据库并注册插件的 ORM 模型。

| 字段 | 定义 |
| --- | --- |
| `id` | 最长 36 字符的字符串，是整张状态表的主键。 |
| `agg` | 最长 36 字符的可空字符串，用于分组。同一个 `agg` 可对应多条记录。 |
| `value` | 可空的 JSON 值，用于保存服务状态或子服务配置。 |

`open_database()` 会为当前服务的旧状态表补上缺失的 `agg` 列。原有记录的 `id` 和 `value` 会保留，新增列初始为 `NULL`。通过存储模块使用 PostgreSQL 时，初始化连接需要有权限修改状态表结构。

`pycluster.store.Store` 的以下方法均为异步类方法，调用时使用 `await`。

| 方法 | 行为 |
| --- | --- |
| `getAggs()` | 返回整张表中去重后的 `agg` 列表。存在未分组记录时包含一个 `None`，空表返回 `[]`。 |
| `getValues(agg=None)` | 返回匹配分组的 `{id: value}` 字典。省略 `agg` 或传入 `None` 时，只返回未分组记录。其他值按 `agg` 精确匹配。 |
| `getValue(id)` | 按主键读取 `value`。键不存在或 `value` 为 `None` 时均返回 `None`。 |
| `checkId(id)` | 检查主键是否存在。键存在时返回 `True`，包括 `value` 为 `None` 的记录。空 `id` 或键不存在时返回 `False`。 |
| `addValue(id, value, agg=None)` | 新建记录。成功返回 `True`，主键已存在时返回 `False` 并保留原记录。 |
| `updateValue(id, value)` | 更新已有记录的 `value` 并保留原 `agg`。更新成功返回 `True`，键不存在时返回 `False`。 |
| `delValue(id)` | 按主键直接删除记录。删除成功返回 `True`，键不存在时返回 `False`。 |

`Worker` 通过 `self._store` 引用 `Store` 模型类，并提供同名的异步实例方法。`Manager` 继承这个引用和这些方法。插件可调用 `await self.getValues(agg)` 或 `await self.addValue(id, value, agg=agg)` 指定分组，通过 `await self.getAggs()` 枚举分组，通过 `await self.checkId(id)` 检查主键是否存在。子服务配置使用随机 UUID 作为主键，分组为 `Children`，服务标识保存在 `value.id` 中。子服务列表和按服务标识查找均通过 `getValues(agg="Children")` 读取配置。

### 启停管理

#### 容器内的服务进程入口

根 administrator 服务的启动脚本和各子服务的 systemd 单元都调用 `python -m pycluster`。下列命令展示容器内根服务的启动形式：

```bash
PYCLUSTER_CLUSTER=default /opt/venv/bin/python -u -m pycluster --id admin --plugin administrator --host localhost --port 8000 --access 0.0.0.0 --log --severity info
```

#### 服务管理

每个集群运行在独立容器内。容器内由 systemd 管理服务，实例对应的单元名为 `<cluster>-<id>.service` 和 `<cluster>-<id>.socket`。

| 操作 | 命令 |
| --- | --- |
| 部署 / 更新集群 | `./deploy/cluster.sh <cluster> <host> <root-port>` |
| 在线备份数据库与插件 | `./deploy/backup.sh <cluster>` |
| 删除集群（保留卷） | `./deploy/remove.sh <cluster>` |
| 删除集群并清除卷 | `./deploy/remove.sh <cluster> --purge` |
| 重启集群 | `docker restart pycluster-<cluster>-admin` |
| 查看容器内单元 | `docker exec pycluster-<cluster>-admin systemctl status <cluster>-<id>.service --no-pager` |
| 修改共享 Caddy 的域名站点 | 编辑 `deploy/caddy-sites/@<host>.caddy` 后执行 `./deploy/sync-caddy.sh` |

完整的容器模型、卷、备份与运维说明见 [容器部署指南](../../DOCKER.md)。

##### 参数

应用容器从启动环境读取集群和根 administrator 服务的配置。下表列出 `docker run` 可传入的变量，脚本使用方式见[容器部署指南](../../DOCKER.md)。

| 参数 | 环境变量 |
| --- | --- |
| 集群名称 | `PYCLUSTER_CLUSTER`，默认 `default`，匹配 `[a-z0-9_]+` |
| `id` | `PYCLUSTER_ID` |
| `plugin` | `PYCLUSTER_PLUGIN` |
| `host` | `PYCLUSTER_HOST` |
| `port` | `PYCLUSTER_PORT` |
| `access` | `PYCLUSTER_ACCESS` |
| `parent` | `PYCLUSTER_PARENT` |
| `log` / `severity` | `PYCLUSTER_LOG` / `PYCLUSTER_SEVERITY` |
| `ssl` / `certfile` / `keyfile` | `PYCLUSTER_SSL` / `PYCLUSTER_CERTFILE` / `PYCLUSTER_KEYFILE` |
| `additional` | `PYCLUSTER_ADDITIONAL` |

- `id` 是服务实例标识，`plugin` 是插件名称。
- `host` 是对外域名或 IP，`port` 是服务监听端口。
- `access` 是服务绑定的监听地址。`0.0.0.0` 监听所有 IPv4 接口，`127.0.0.1` 只监听回环接口。
- `parent` 是启动当前服务的上级实例地址。
- `log` 控制是否记录日志，`severity` 指定日志级别。
- `ssl` 启用 HTTPS。手动部署时，若同时传入 `certfile` 和 `keyfile`，服务在其监听端口处理 TLS。证书和私钥参数均为空时，由 Caddy 终止 TLS，服务在本地提供 HTTP。

| 部署方式 | 示例入口 | 本地后端 |
| --- | --- | --- |
| 直接提供 HTTP | `http://192.0.2.10:8000/` | `http://127.0.0.1:8000/` |
| 手动配置证书，直接提供 HTTPS | `https://example.com:8000/` | HTTPS 端口 8000 |
| 由 Caddy 提供 HTTPS | `https://example.com/default/admin/` | `http://127.0.0.1:8000/` |

### 容器部署

[Dockerfile](../../Dockerfile) 构建应用镜像。[入口脚本](../../docker/entrypoint.sh) 生成根服务的 systemd 单元，然后让 systemd 作为容器的 PID 1 运行。启用代理时，多个集群可共用独立的 Caddy 容器或宿主机已有的 Caddy。完整命令、站点配置和卷的使用方式见[容器部署指南](../../DOCKER.md)。

在宿主机上执行以下命令部署默认集群，直接通过 HTTP 访问 8000 端口。

```bash
PYCLUSTER_SSL=false ./deploy/cluster.sh default 192.0.2.10 8000
```

验证容器内的 systemd 和根服务，再检查 HTTP 健康端点。将示例 IP 换成部署机器的地址。

```bash
docker exec pycluster-default-admin ps -p 1 -o comm=
docker exec pycluster-default-admin systemctl is-active default-admin.service default-admin.socket
curl -fsS http://192.0.2.10:8000/ping
```

启用 Caddy 时，使用所配置的域名和集群路径检查代理是否可用。使用 Caddy 内部 CA 时，客户端需信任该 CA。

```bash
curl -fsS https://example.com/default/admin/ping
```

Caddy 重新加载站点配置后，动态路由需要重新注册。用仓库的 `deploy/sync-caddy.sh` 更新托管的 Caddy 时，脚本会重启相关集群。外部 Caddy 重新加载站点后，可手动重启相关集群。

通过界面启动子服务后，可以按实际实例 ID 查看单元状态。SQLite 数据库位于持久化卷中的 `/data/default.db`。在线备份请用脚本同时导出数据库和插件。

```bash
docker exec pycluster-default-admin systemctl is-active default-hello.service default-hello.socket
./deploy/backup.sh default
```

远程运维可以通过 SSH 登录部署宿主机并执行仓库脚本，也可以使用 Docker Context 查看远程容器状态。

```bash
docker context create pycluster-prod --docker 'host=ssh://ops@192.0.2.10'
docker --context pycluster-prod ps --filter label=pycluster.managed=true
docker --context pycluster-prod logs pycluster-default-admin
```

### 未来
- Auth：完善服务的鉴权和权限
- TLS：`internal`场景下实现 https 访问


### 历史样例

[systemd 状态记录](service_status.txt)和 [Caddy 路由记录](caddy_srv0.txt)来自旧版部署，记录中的单元名和路由路径仅用于回顾。
