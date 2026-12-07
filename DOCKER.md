# Docker 容器化部署

## 1. 架构

容器边界是 **administrator 服务集群**：

```
宿主机
├── pycluster-caddy                     可选：共享 TLS / 反向代理
├── pycluster-default-admin             default 集群
│   └── 根 administrator + 全部普通服务 / 子 administrator
└── ...
```

- **一个集群 = 一个容器**。根 administrator 和它管理的所有服务都在同一个容器内，由容器里的 systemd 管理。根 administrator 对子服务采取“静态停止绑定 + 运行时启动编排”的管理方式。
- **同一镜像可供多个集群使用**。域名、集群名、根服务名和端口在 `docker run` 时通过环境变量传入。
- 全部用 `docker build` / `docker run` 完成，不使用 Docker Compose。
- 基础系统默认是 **Ubuntu 20.04 / Python 3.8**，也可构建 **Ubuntu 24.04 / Python 3.12** 镜像。
- 集群之间通过独立的容器名、数据卷和插件卷隔离。
- Caddy 可由仓库脚本启动为独立容器，也可使用宿主机已有的 Caddy。启用代理时，服务通过 Admin API 注册 `/<cluster>/<id>/` 及其子路径。

镜像包含所选的 Ubuntu、对应的系统 Python、systemd、sqlite3 和 curl。

## 2. 部署文件

| 文件 | 作用 |
|---|---|
| `Dockerfile` | 所有集群共用的通用镜像 |
| `docker/install-deps.py` | 从 `pyproject.toml` 安装运行时 Python 依赖 |
| `docker/entrypoint.sh` | 生成 administrator 的 systemd unit，设置集群级环境，最后 `exec systemd` |
| **`deploy/build.sh`** | 构建通用镜像 `pycluster:latest`；`PYCLUSTER_PUSH=true` 时构建后自动推送 |
| **`deploy/push.sh`** | 把本地镜像推送到指定镜像仓库（多标签、`--all-tags`、自动登录） |
| **`deploy/pull.sh`** | 从镜像仓库拉取镜像，默认重命名为 `pycluster:latest`，支持按摘要拉取 |
| `deploy/lib-image.sh` | `push.sh` / `pull.sh` 共用的镜像引用解析、校验和 `docker login` 函数 |
| **`deploy/cluster.sh`** | 部署一个集群：准备卷、选项、Caddy 站点并启动容器 |
| `deploy/caddy.sh` | 启动共享 Caddy 容器（可选） |
| `deploy/sync-caddy.sh` | reload Caddy，并重启已有集群容器以恢复动态路由 |
| `deploy/backup.sh` | 在线备份集群 SQLite 数据库和插件目录，并复制到宿主机 |
| `deploy/remove.sh` | 删除集群容器及站点关联；`--purge` 同时删除数据卷、插件卷及可选的证书卷 |
| `deploy/Caddyfile` | Caddy 主配置，导入 `deploy/caddy-sites/*.caddy` |
| `deploy/caddy-sites/*.caddy` | 按域名共享的站点块 |

从宿主机使用 `deploy/*.sh` 和 `docker` 命令管理集群。容器内由 systemd 通过 `python -m pycluster` 启动服务进程，`pycluster/service.py` 提供生成单元和管理服务的内部函数。

## 3. 快速开始（单集群）

前置条件为 Docker Engine 20.10+。首次启动仓库托管的 Caddy 时，宿主机 80、443 和 2019 端口须空闲。各集群的根服务和子服务监听端口也须避免冲突。

```bash
chmod +x deploy/*.sh

# 1) 构建一次通用镜像
./deploy/build.sh

# 2) 在 example.com 上部署 default 集群
./deploy/cluster.sh default example.com 8000
```

> 如果镜像已经发布到镜像仓库，可以跳过构建，用 `./deploy/pull.sh <registry>/<namespace>/pycluster:<tag>` 拉到本机再部署，见第 4 节。

访问：

```
https://example.com/default/admin/
```

`deploy/caddy-sites/@example.com.caddy` 默认使用 `tls internal`（Caddy 内部 CA），浏览器需要信任该 CA。生产环境可配置 `tls <cert> <key>`，或交给 Caddy 自动申请证书。

PyCluster 容器的构建与启动参数如下。

```bash
./deploy/build.sh

docker run -d --name pycluster-default-admin \
    --label pycluster.managed=true \
    --label pycluster.cluster=default \
    --label pycluster.role=root \
    --network host --privileged --cgroupns=host \
    --stop-signal SIGRTMIN+3 --stop-timeout 30 --restart unless-stopped \
    --tmpfs /run --tmpfs /run/lock --tmpfs /tmp \
    -e PYCLUSTER_CLUSTER=default \
    -e PYCLUSTER_ID=admin \
    -e PYCLUSTER_PLUGIN=administrator \
    -e PYCLUSTER_HOST=example.com \
    -e PYCLUSTER_PORT=8000 \
    -e PYCLUSTER_ACCESS=127.0.0.1 \
    -e PYCLUSTER_SSL=true \
    -e PYCLUSTER_LOG=true \
    -e PYCLUSTER_SEVERITY=info \
    -e PYCLUSTER_DATA_DIR=/data \
    -v pycluster-default-plugins:/opt/pycluster/pycluster/plugins \
    -v pycluster-default-data:/data \
    pycluster:latest
```

上面只列出 PyCluster 容器本身；Caddy 的启动、站点写入和动态路由恢复由 `deploy/cluster.sh` 完成。

### 选择 Ubuntu 版本

`UBUNTU_VERSION` 选择容器的基础系统，支持 `20.04` 和 `24.04`。两个版本都使用 `pycluster:latest` 作为默认标签。要构建并启动 Ubuntu 24.04 镜像，先运行构建脚本，再部署：

```bash
UBUNTU_VERSION=24.04 ./deploy/build.sh
./deploy/cluster.sh default example.com 8000
```

需要在本机同时保留两个版本时，构建和部署同一版本时使用相同的自定义标签：

```bash
UBUNTU_VERSION=20.04 PYCLUSTER_IMAGE=pycluster:ubuntu20.04 ./deploy/build.sh
UBUNTU_VERSION=24.04 PYCLUSTER_IMAGE=pycluster:ubuntu24.04 ./deploy/build.sh
```

### 使用宿主机已有 Caddy

如果宿主机已经用 systemd 运行 Caddy，并且已经配置好 `https://example.com` 和真实证书，就不要启动 `pycluster-caddy` 容器，否则会抢占 80/443/2019：

```bash
PYCLUSTER_MANAGE_CADDY=false \
    ./deploy/cluster.sh default example.com 8000
```

前提：

- 宿主机 Caddy 正在运行，Admin API 为 `127.0.0.1:2019`
- 宿主机 Caddy 已有 `https://example.com` 站点
- 宿主机上的旧 PyCluster 服务已停止，8000 端口空闲

此时 PyCluster 容器只负责业务进程，启动时会向宿主机 Caddy 注入 `/<cluster>/<id>/` 路由。重启或 reload 宿主机 Caddy 后，动态路由会丢失，需要重启相关容器恢复：

```bash
systemctl reload caddy
docker restart pycluster-default-admin
```

### 国内网络 / Docker Hub 不可达

如果 Docker 在拉取 `ubuntu:20.04` 或 `ubuntu:24.04` 时报告连接超时，可为宿主机 Docker daemon 配置镜像加速器，然后重启 Docker：

```
sudo mkdir -p /etc/docker
sudo tee /etc/docker/daemon.json >/dev/null <<'EOF'
{
  "registry-mirrors": ["https://<你的加速器ID>.mirror.aliyuncs.com"]
}
EOF
sudo systemctl daemon-reload
sudo systemctl restart docker
```

> 请使用镜像加速器服务为你的账号提供的地址。

拉取基础镜像：

```bash
docker pull ubuntu:20.04
# 构建 24.04 镜像时使用
# docker pull ubuntu:24.04
```

> 如果 `/etc/docker/daemon.json` 已存在，请只把 `registry-mirrors` 合并进去，不要覆盖其他配置。

基础镜像拉取成功后，接下来构建 `pycluster:latest`。

```bash
cd /opt/pycluster

APT_MIRROR=http://mirrors.aliyun.com/ubuntu \
PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ \
./deploy/build.sh
```

> `build.sh` 会先检查所选 Ubuntu 基础镜像是否已在本地。`APT_MIRROR` 同时适用于 20.04 的 `sources.list` 和 24.04 的 `ubuntu.sources`。
>
> 构建过程中如果出现 `legacy builder is deprecated`，可以忽略。

确认镜像：

```bash
docker images | grep pycluster
```

应看到：

```bash
pycluster    latest    ...
```

## 4. 镜像仓库：推送与拉取

镜像在开发机构建一次，通过镜像仓库分发到各台部署机，部署机就不必安装构建依赖。`deploy/push.sh` 和 `deploy/pull.sh` 只负责打标签、登录和传输，不改变“所有集群共用一个镜像”的模型。

### 4.1 约定

- 镜像引用统一写作 `<registry>/<namespace>/<repo>:<tag>`，也可以用摘要固定版本：`...@sha256:<64位十六进制>`。
- 本地镜像名由 `PYCLUSTER_IMAGE` 指定，默认 `pycluster:latest`；`cluster.sh` 按这个名字启动容器。
- 仓库地址必须**全小写**且**带命名空间**。只写 `pycluster` 会被 Docker 展开成 `docker.io/library/pycluster`，脚本会直接拒绝，避免误推/误拉官方镜像。
- 凭据只从环境变量或文件读取，不写进命令行参数，避免落进 shell 历史。
- 不写 registry 时按 Docker Hub（`docker.io`）处理。

### 4.2 推送到镜像仓库

```bash
./deploy/build.sh

# 显式给仓库和标签
./deploy/push.sh registry.example.com/my-ns/pycluster 1.2.3 latest

# 或者用环境变量固定仓库，位置参数只当标签
export PYCLUSTER_REPO=registry.example.com/my-ns/pycluster
./deploy/push.sh 1.2.3
```

推送前需要登录。交互式登录最省事，密码不会进 shell 历史：

```bash
docker login registry.example.com
```

CI 里可以交给脚本自动登录：

```bash
PYCLUSTER_REGISTRY_USER=my-name \
PYCLUSTER_REGISTRY_PASSWORD="$ACR_TOKEN" \
./deploy/push.sh registry.example.com/my-ns/pycluster 1.2.3
```

密码不想放进环境变量时改用文件（脚本会去掉文件末尾的换行和 CR）：

```bash
PYCLUSTER_REGISTRY_USER=my-name \
PYCLUSTER_REGISTRY_PASSWORD_FILE=/run/secrets/acr-password \
./deploy/push.sh registry.example.com/my-ns/pycluster 1.2.3
```

构建完直接推送：

```bash
PYCLUSTER_PUSH=true \
PYCLUSTER_REPO=registry.example.com/my-ns/pycluster \
PYCLUSTER_TAG=1.2.3 \
./deploy/build.sh
```

推送某仓库下的全部标签：

```bash
./deploy/push.sh registry.example.com/my-ns/pycluster --all-tags
```

推送成功后会打印每个标签的 `digest` 和对应的拉取命令。本地 `pycluster:latest` 不会被改名，只是额外打上了仓库标签。

### 4.3 从镜像仓库拉取

```bash
# 拉取并同时打上 pycluster:latest（默认行为）
./deploy/pull.sh registry.example.com/my-ns/pycluster:1.2.3

# 只拉取，不改本地标签
./deploy/pull.sh registry.example.com/my-ns/pycluster:1.2.3 --no-retag

# 按摘要拉取，先将 IMAGE_DIGEST_HEX 设为 sha256: 后的 64 位十六进制值
./deploy/pull.sh "registry.example.com/my-ns/pycluster@sha256:${IMAGE_DIGEST_HEX}"

# 存成另一个本地名
PYCLUSTER_IMAGE=pycluster:1.2.3 ./deploy/pull.sh registry.example.com/my-ns/pycluster:1.2.3
```

`pull.sh` 会核对拉取到的摘要与请求的摘要一致，并输出 image id。默认把拉下来的镜像重命名为 `pycluster:latest`，之后直接 `./deploy/cluster.sh ...` 即可。

也可以把“拉取”交给 `cluster.sh`，部署机不用手工执行 `pull.sh`：

```bash
# 本地没有该镜像时从仓库拉取
PYCLUSTER_IMAGE=registry.example.com/my-ns/pycluster:1.2.3 \
PYCLUSTER_PULL=true \
./deploy/cluster.sh default example.com 8000

# 每次部署都拉取，用于仓库里镜像已更新的滚动升级
PYCLUSTER_IMAGE=registry.example.com/my-ns/pycluster:1.2.3 \
PYCLUSTER_PULL=always \
./deploy/cluster.sh default example.com 8000
```

`PYCLUSTER_PULL` 的三种取值：

| 值 | 行为 |
|---|---|
| `false`（默认） | 本地没有镜像时执行 `./deploy/build.sh` |
| `true` | 本地没有镜像时从 `PYCLUSTER_IMAGE` 指向的仓库拉取 |
| `always` | 每次部署都先拉取 |

> 打开 `PYCLUSTER_PULL` 后必须把 `PYCLUSTER_IMAGE` 设成带命名空间的仓库引用，例如 `registry.example.com/my-ns/pycluster:1.2.3`；仍用默认的 `pycluster:latest` 会直接报错。

### 4.4 各仓库地址示例

| 仓库 | 地址写法 | 说明 |
|---|---|---|
| 阿里云 ACR | `<实例访问域名>/<命名空间>/pycluster` | 使用实例控制台显示的仓库地址 |
| Docker Hub | `docker.io/<用户名>/pycluster` 或 `<用户名>/pycluster` | 不写 registry 时自动按 Docker Hub 处理 |
| 自建 registry（HTTPS） | `registry.example.com/<命名空间>/pycluster` | 证书需被宿主机 Docker 信任 |
| 自建 registry（HTTP） | `192.0.2.10:5000/<命名空间>/pycluster` | 需要在 daemon.json 配置 `insecure-registries` |

自建 HTTP 仓库需要额外配置（改完重启 Docker）：

```bash
sudo tee /etc/docker/daemon.json >/dev/null <<'EOF'
{
  "insecure-registries": ["192.0.2.10:5000"]
}
EOF
sudo systemctl restart docker
```

### 4.5 常见错误

| 报错 | 原因 | 处理 |
|---|---|---|
| `unauthorized: authentication required` | 没登录或凭据过期 | `docker login <registry>`，或设置 `PYCLUSTER_REGISTRY_USER` / `PYCLUSTER_REGISTRY_PASSWORD` |
| `denied: requested access to the resource is denied` | 命名空间/仓库不存在，或账号没有写权限 | 在控制台先创建命名空间和仓库，确认账号权限 |
| `http: server gave HTTP response to HTTPS client` | 私有仓库只提供 HTTP | 把仓库地址加入 `insecure-registries` |
| `x509: certificate signed by unknown authority` | 仓库使用自签证书 | 把 CA 放到 `/etc/docker/certs.d/<registry>/ca.crt` 并重启 Docker |
| `manifest unknown` / `not found` | 标签不存在（还没推成功，或 tag 写错） | `docker manifest inspect <repo>:<tag>` 核对 |
| `toomanyrequests` | Docker Hub 匿名拉取限流 | 登录后拉取，或改用私有仓库/加速器 |

### 4.6 注意事项

- `docker login` 默认把凭据以 base64 存在 `~/.docker/config.json`；共用机器建议配置 credential helper，用完执行 `docker logout <registry>`。
- 推送会额外生成仓库标签（如 `registry.../pycluster:1.2.3`），不会覆盖本地 `pycluster:latest`。同一个标签重复推送会覆盖仓库里的旧镜像，生产环境建议同时打版本号/日期这类不可变标签，并用摘要部署。
- 镜像里不含域名、端口等集群参数，同一个镜像推到仓库后可被任意数量的集群复用。

## 5. 多集群

```bash
./deploy/cluster.sh cluster1 example.com 8000
./deploy/cluster.sh cluster2 example.com 9000
```

根 Administrator 的默认实例 ID 是 `admin`。使用 `https://example.com/cluster1/admin/` 和 `https://example.com/cluster2/admin/` 分别访问。省略末尾斜杠时，Caddy 会重定向到带斜杠的地址。也可以使用 `PYCLUSTER_ID` 指定根实例 ID。

| 资源 | 命名 |
|---|---|
| 镜像 | `pycluster:latest`（共享） |
| 容器 | `pycluster-<cluster>-admin` |
| 数据卷 | `pycluster-<cluster>-data` |
| 插件卷 | `pycluster-<cluster>-plugins` |
| systemd 单元 | `<cluster>-<id>.service` 和 `<cluster>-<id>.socket` |
| Caddy 路由 ID | `<cluster>-<id>` |
| Caddy 站点 | `deploy/caddy-sites/@<host>.caddy`，同域名的集群共享 |

集群名须由小写英文字母、数字、下划线组成，至少一个字符。同一 Caddy 实例内的集群名须唯一。不同集群可以重复使用逻辑服务 ID，各集群的根服务和子服务需要使用不同的监听端口。

`cluster.sh` 为新域名创建站点并运行 `sync-caddy.sh`。向已运行的站点添加第二个集群时，脚本复用该站点，由新集群注册自己的动态路由。用 `remove.sh` 移除集群时，其他集群仍使用的站点会保留。

从旧版本升级时，备份并保留原数据卷和插件卷。重建容器后，可对已登记在 `Children` 分组中的子服务，按原服务 ID 调用 `/start_child` 恢复运行。Caddy reload 会丢弃动态路由，所以新增或修改站点时已有集群需要重新注册。

旧集群名若含大写字母、连字符或点号，请先用原部署版本的脚本备份，再以合法的新名字部署。恢复 SQLite 备份时使用新集群名作为数据库文件名。

未设置 `PYCLUSTER_CLUSTER` 时使用 `default`。如果旧实例未设置该变量且使用 `pycluster.db`，请在停机后将数据库备份恢复为 `default.db`。

## 6. 不使用 Caddy / 直接暴露端口

```bash
PYCLUSTER_SSL=false ./deploy/cluster.sh default example.com 8000
```

此时不启动共享 Caddy，服务直接监听该端口，UI 位于根路径：

```
http://example.com:8000/
```

要经父服务访问子服务，在父服务地址后加上 `/proxy/<子服务 ID>/<路径>`。启用 Caddy 时，保留父服务的 `/<集群名>/<父服务 ID>` 前缀。参见 [子服务代理示例](pycluster/docs/TD.md#子服务代理)。

适合内网、端口映射或前面已有负载均衡/反向代理的场景。切换为 `false` 前，可先用 `./deploy/remove.sh <cluster>` 移除旧容器及其站点关联，原数据卷和插件卷可用于重新部署。

## 7. 环境变量

镜像不写入集群配置，以下变量全部在运行时传入：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PYCLUSTER_CLUSTER` | `default` | 集群标识，匹配 `[a-z0-9_]+`，用于容器、卷、数据库和日志命名。使用 `cluster.sh` 时由第一个位置参数指定 |
| `PYCLUSTER_ID` | `admin` | 根 administrator 实例标识 |
| `PYCLUSTER_PLUGIN` | `administrator` | 根实例插件 |
| `PYCLUSTER_HOST` | `127.0.0.1` | 对外域名或 IP |
| `PYCLUSTER_PORT` | `8000` | 根 administrator 监听端口 |
| `PYCLUSTER_ACCESS` | `0.0.0.0` | 服务监听地址；cluster.sh 启用 Caddy 时默认传 `127.0.0.1` |
| `PYCLUSTER_SSL` | `false` | 是否启用 TLS；`true` 且无证书时走 Caddy |
| `PYCLUSTER_MANAGE_CADDY` | `true` | 仅供 `cluster.sh` 使用。设为 `false` 时由已有 Caddy 提供代理 |
| `PYCLUSTER_LOG` | `false` | 是否启用日志 |
| `PYCLUSTER_SEVERITY` | `info` | 日志级别 |
| `PYCLUSTER_DATA_DIR` | `/data` | 数据库、日志、备份所在目录 |
| `PYCLUSTER_LIBS` | 空 | 启动时额外安装的 pip 包，逗号分隔 |
| `PYCLUSTER_ADDITIONAL` | 空 | 原样传给根 administrator 的附加字符串 |
| `PYCLUSTER_PARENT` | 空 | 直接用 `docker run` 启动时可指定上级实例 URL |
| `PYCLUSTER_CERTFILE` / `PYCLUSTER_KEYFILE` | 空 | 直接用 `docker run` 启动时传入的一对证书和私钥路径，需自行挂载文件 |

以下选项由 Python 服务进程读取。当前容器入口脚本未将它们传入 systemd 服务环境，仅在 `cluster.sh` 或 `docker run` 中设置这些变量时，服务仍使用下表中的默认值。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PYCLUSTER_CHILD_REAP_INTERVAL` | `60` | Manager 子服务巡检间隔（秒）；`0` 关闭巡检 |
| `PYCLUSTER_CHILD_DEAD_THRESHOLD` | `3` | 连续探测失败多少次后自动清理该子服务 |
| `PYCLUSTER_CHILD_PROBE_TIMEOUT` | `5` | 单次探测 `/get_info` 的超时（秒） |
| `PYCLUSTER_SHUTDOWN_GRACE` | `2` | 收到 SIGTERM 后等待在途请求完成的秒数 |

> `deploy/cluster.sh` 默认传入 `PYCLUSTER_SSL=true` 和 `PYCLUSTER_LOG=true`；需要明文 HTTP 时用 `PYCLUSTER_SSL=false`。启用 Caddy 时脚本默认让服务只监听 `127.0.0.1`，由 Caddy 统一对外；不使用 Caddy 时默认监听 `0.0.0.0`。
>
> `PYCLUSTER_LIBS` 适合安装带 wheel 的包；需要本地编译的包请在自定义镜像中补 `build-essential`、`python3-dev` 等构建依赖。

镜像仓库相关变量（只影响 `build.sh` / `push.sh` / `pull.sh` / `cluster.sh`，不会传进容器）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PYCLUSTER_IMAGE` | `pycluster:latest` | 本地镜像名；`PYCLUSTER_PULL` 打开时需为仓库引用 |
| `UBUNTU_VERSION` | `20.04` | 源码构建选用的 Ubuntu 基础镜像版本，可设为 `24.04` |
| `PYCLUSTER_PULL` | `false` | `true`：本地无镜像时从仓库拉取；`always`：每次部署都拉取 |
| `PYCLUSTER_REPO` | 空 | 镜像仓库地址，供 `push.sh` / `pull.sh` 默认使用 |
| `PYCLUSTER_TAG` | 空 | 推送时回退到本地镜像标签；拉取时回退到 `latest` |
| `PYCLUSTER_PUSH` | `false` | `build.sh` 构建完成后自动推送，需要同时设置 `PYCLUSTER_REPO` |
| `PYCLUSTER_REGISTRY_USER` | 空 | 仓库用户名；设置后 `push.sh` / `pull.sh` 自动 `docker login` |
| `PYCLUSTER_REGISTRY_PASSWORD` | 空 | 仓库密码或访问令牌 |
| `PYCLUSTER_REGISTRY_PASSWORD_FILE` | 空 | 从文件读取密码（CI 推荐，避免密码进环境变量） |
| `PYCLUSTER_NO_LOGIN` | `false` | `true` 时跳过自动登录，使用本机已有 docker 凭据 |

## 8. 持久化与备份

| 卷 | 容器内路径 | 内容 |
|---|---|---|
| `pycluster-<cluster>-data` | `/data` | SQLite 数据库、日志、备份 |
| `pycluster-<cluster>-plugins` | `/opt/pycluster/pycluster/plugins` | 上传/安装的插件 |
| `pycluster-<cluster>-certs`（手动挂载时可选） | `/opt/pycluster/certs` | 自有证书 |

SQLite 数据库和日志分别位于 `/data/<cluster>.db` 和 `/data/<cluster>.log`。例如，`default` 集群使用 `/data/default.db` 和 `/data/default.log`。

同一集群的服务实例共享数据库文件，各自使用 `t_<服务 ID>` 状态表。升级后，每个服务在启动时会为自己的旧状态表补上缺失的 `agg` 列，原有记录的 `agg` 初始为 `NULL`，表示未分组。字段和接口见 [Store 技术文档](pycluster/docs/TD.md#store)。

管理员从 `Children` 分组读取子服务配置，包括列表和按服务 ID 查找。

命名卷第一次挂载时会由镜像内容初始化插件目录。如果改成 bind mount，需要先把镜像里的 `pycluster/plugins` 复制到宿主机目录。镜像升级后，已存在的插件卷不会自动覆盖内置插件；需要更新内置插件时应备份后重建插件卷。

在线备份 SQLite 和插件目录（推荐，运行中也可用）：

```bash
./deploy/backup.sh default
./deploy/backup.sh default ./backups
```

`deploy/backup.sh` 在容器内用 `sqlite3` 的 `.backup` 做一致性备份，并打包插件目录，再把两个文件复制到宿主机的 `backups/` 目录。备份文件同时保留在数据卷的 `/data/backups/` 中。

冷备整个数据卷前请先停止集群容器，完成后再启动。插件卷需另行打包。

```bash
docker run --rm \
    -v pycluster-default-data:/data \
    -v "$PWD":/backup \
    alpine tar czf "/backup/pycluster-default-$(date +%F).tgz" -C /data .
```

## 9. 运维

```bash
# 查看集群容器
docker ps --filter label=pycluster.managed=true

# 查看容器/PID 1
docker logs -f pycluster-default-admin
docker exec pycluster-default-admin ps -p 1 -o comm=

# 根服务的 unit 名为 <cluster>-<id>.service
docker exec pycluster-default-admin systemctl status default-admin.service --no-pager
docker exec pycluster-default-admin systemctl list-units --type=service

# 重启单个集群（保留卷）
docker restart pycluster-default-admin

# 更新镜像后重建集群（数据卷保留）
./deploy/build.sh
./deploy/cluster.sh default example.com 8000

# 推送镜像到仓库 / 从仓库拉取镜像
./deploy/push.sh registry.example.com/my-ns/pycluster 1.2.3
./deploy/pull.sh registry.example.com/my-ns/pycluster:1.2.3

# 查看镜像摘要（推送/拉取时都会打印，也可事后查询）
docker image inspect --format '{{json .RepoDigests}}' registry.example.com/my-ns/pycluster:1.2.3

# 删除集群（默认保留数据卷和插件卷）
./deploy/remove.sh default

# 删除集群并清除数据卷/插件卷（不可恢复，先备份）
./deploy/remove.sh default --purge

# 只停容器、保留卷
docker stop pycluster-default-admin
```

### 子服务热升级（systemd socket activation）

每个服务的监听端口由 systemd 的 `<cluster>-<id>.socket` 持有，服务进程通过 `LISTEN_FDS` 继承。运行 `systemctl restart <cluster>-<id>.service` 或调用 Administrator 的 `/upgrade_child` 时，新连接由 socket 缓冲，等待新进程接管。

```bash
# 1) 先更新插件文件（/upload_plugin，或直接替换插件目录里的文件）
# 2) 触发热升级
curl -sS -X POST -H 'Content-Type: application/json' \
    -d '{"id":"hello"}' http://127.0.0.1:8000/upgrade_child
# => {"id":"hello","pid":123,"addr":"http://127.0.0.1:8935"}
```

- 旧进程收到 SIGTERM 后停止接收新连接，默认最多等待 2 秒让在途请求完成。通过 systemd 服务环境设置 `PYCLUSTER_SHUTDOWN_GRACE` 时，等待时长需小于服务单元的 `TimeoutStopSec=30`。
- 接口会等到新进程 PID 接管后才返回，不会把仍在排空的旧进程 PID 当成成功。
- 新建服务会自动生成 `<cluster>-<id>.socket`。
- 确认端口归属：`ss -ltnp | grep :8935` 应同时看到 systemd（PID 1）和 python 进程。

## 10. 安全与限制

- **systemd 需要特权**：容器以 `--privileged --cgroupns=host` 运行，systemd 才能作为 PID 1 管理 unit，等价于宿主机 root。只运行可信插件和代码。
- **不再挂载 Docker socket**：集群内的 administrator 子服务也是同一个容器里的 systemd 服务，不再需要 Docker CLI 或 `/var/run/docker.sock`。
- **仓库凭据**：`push.sh` / `pull.sh` 只从环境变量或密码文件读取凭据，不写命令行；`docker login` 会把凭据以 base64 存进 `~/.docker/config.json`，共用机器上建议配置 credential helper，或用完执行 `docker logout <registry>`。
- **host 网络**：所有集群共享宿主机网络，root 端口和普通服务端口都必须人工规划，不能冲突。
- **监听地址**：启用 Caddy 时，`cluster.sh` 默认监听 `127.0.0.1`。直接提供 HTTP 时默认监听 `0.0.0.0`。可用 `PYCLUSTER_ACCESS` 覆盖。
- **共享 Caddy**：启用 Caddy 代理的集群可共享仓库托管的 `pycluster-caddy` 或宿主机已有 Caddy。Caddy 重启或 reload 后，相关集群需要重新注册动态路由。
- **Python 3.8 已 EOL**：Ubuntu 20.04 镜像固定了 Python 3.8 可用的依赖版本。新部署可选 Ubuntu 24.04 / Python 3.12。
- **SQLite 单文件**：同一集群共享 `/data/<cluster>.db`；不同集群的数据卷相互隔离。
