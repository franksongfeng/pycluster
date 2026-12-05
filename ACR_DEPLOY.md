# 从阿里云镜像仓库部署 PyCluster 集群

本文从阿里云 `lepli/pycluster` 拉取应用镜像，并标记为本地 `pycluster:latest`。如果要自行构建应用镜像，参见 [源码部署指南](SOURCE_DEPLOY.md)。

本指南适用于 Linux 服务器上的首次部署。示例集群名为 `default`，administrator 管理入口为服务器上的 `http://127.0.0.1:8000/`。除本地电脑的 SSH 命令外，其余命令按顺序在同一个服务器 Bash 会话中执行。

## 1. 准备服务器

从本地电脑登录服务器，将 `user@server` 换成实际的 SSH 登录地址。

```bash
ssh user@server
```

- 安装并启动 Docker Engine 20.10 或更高版本。当前登录用户需要有权执行 Docker 命令。
- 准备 `curl`、CA 证书和 `ss`。Ubuntu 上缺少这些工具时，可运行 `sudo apt-get update` 和 `sudo apt-get install -y curl ca-certificates iproute2`。
- 使用支持 Docker `host` 网络、特权容器和宿主 cgroup 命名空间的 Linux 主机。一个集群运行在一个容器内，由容器内的 systemd 管理 administrator 和子服务。

```bash
docker version
docker info --format '服务器架构 {{.Architecture}}'
ss -lnt 'sport = :8000'
```

`docker version` 应同时显示客户端和服务端信息。选择一个空闲端口，并在启动、验证和 SSH 隧道命令中使用同一个服务器端口。本指南使用 `8000`。

## 2. 从阿里云拉取镜像

仓库主机为 `crpi-m4bj6bz4tut6oeyx.cn-hangzhou.personal.cr.aliyuncs.com`，命名空间和仓库为 `lepli/pycluster`。使用有拉取权限的 ACR 账户登录。Docker 会提示输入仓库凭据。

```bash
REGISTRY=crpi-m4bj6bz4tut6oeyx.cn-hangzhou.personal.cr.aliyuncs.com
REMOTE_TAG=latest
LOCAL_IMAGE=pycluster:latest

read -r -p 'ACR 用户名: ' ACR_USER
docker login --username "$ACR_USER" "$REGISTRY"
```

需要使用其他已发布版本时，修改 `REMOTE_TAG`。拉取后统一添加本地标签 `pycluster:latest`。

```bash
REMOTE_IMAGE="$REGISTRY/lepli/pycluster:$REMOTE_TAG"
docker pull "$REMOTE_IMAGE" && docker tag "$REMOTE_IMAGE" "$LOCAL_IMAGE"
```

拉取和标记成功后，可以记录阿里云镜像的仓库摘要。

```bash
docker image inspect "$REMOTE_IMAGE" --format '{{json .RepoDigests}}'
```

启动前先检查本地镜像的平台和应用版本。版本检查使用的临时容器会在命令结束后自动删除。

```bash
docker image inspect pycluster:latest --format '{{.Id}} {{.Os}}/{{.Architecture}}'
docker run --rm --network none --entrypoint /opt/venv/bin/python pycluster:latest \
    -c 'from pycluster import __version__; print(__version__)'
```

在阿里云 VPC 内使用内网地址时，请确认服务器能访问该仓库实例，再将 `REGISTRY` 改为分配的 VPC 域名，并重新生成 `REMOTE_IMAGE`。地址示例见 [阿里云镜像仓库说明](pycluster/docs/ACR.md)。

## 3. 启动 administrator 集群

使用本地镜像 `pycluster:latest` 启动 `default` 集群，管理入口为服务器上的 `http://127.0.0.1:8000/`。

```bash
CLUSTER=default
PORT=8000
CONTAINER="pycluster-${CLUSTER}-admin"

docker run -d --name "$CONTAINER" \
    --label pycluster.managed=true --label "pycluster.cluster=$CLUSTER" --label pycluster.role=root \
    --network host --privileged --cgroupns=host \
    --stop-signal SIGRTMIN+3 --stop-timeout 30 --restart unless-stopped \
    --tmpfs /run --tmpfs /run/lock --tmpfs /tmp \
    -e "PYCLUSTER_CLUSTER=$CLUSTER" -e "PYCLUSTER_PORT=$PORT" \
    -e PYCLUSTER_ACCESS=127.0.0.1 -e PYCLUSTER_SSL=false -e PYCLUSTER_LOG=true \
    -v "pycluster-${CLUSTER}-data:/data" \
    -v "pycluster-${CLUSTER}-plugins:/opt/pycluster/pycluster/plugins" \
    pycluster:latest
```

数据保存在 `pycluster-<集群名>-data` 卷，插件保存在 `pycluster-<集群名>-plugins` 卷。

## 4. 验证和访问

在服务器上确认容器状态为 `running`，管理入口返回 `HTTP 200`。

```bash
docker inspect "$CONTAINER" --format '{{.State.Status}} {{.Config.Image}}'
curl -fsS --noproxy '*' --retry 10 --retry-connrefused --max-time 5 \
    -o /dev/null -w 'HTTP %{http_code}\n' "http://127.0.0.1:$PORT/"
```

在本地电脑另开终端建立 SSH 隧道，保持连接后访问 `http://127.0.0.1:8000/`。将 `user@server` 替换为服务器的登录地址。

```bash
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 user@server
```

域名和 HTTPS 配置见 [Docker 部署说明](DOCKER.md)。

## 5. 排查启动问题

```bash
docker logs --tail 100 "$CONTAINER"
docker exec "$CONTAINER" journalctl -u "${CLUSTER}-admin.service" -n 100 --no-pager
ss -lnt "sport = :$PORT"
```
