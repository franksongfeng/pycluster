# 从 Github 源码仓库部署 PyCluster 集群

本文从 GitHub 获取源码，在服务器上构建 `pycluster:latest`。如果要直接拉取应用镜像，参见 [阿里云镜像部署指南](ACR_DEPLOY.md)。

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

## 2. 从 GitHub 下载最新源码

源码构建还需要 `git` 和 `flock`。Ubuntu 上缺少这两个工具时，可运行 `sudo apt-get install -y git util-linux`。确认服务器能访问 GitHub、Ubuntu 软件源和 Python 包索引。

以下命令会从 GitHub 将项目克隆到 `~/pycluster`，并为部署脚本添加执行权限。Git 会检出仓库的默认分支 `master`。

```bash
git clone https://github.com/franksongfeng/pycluster.git "$HOME/pycluster"
cd "$HOME/pycluster"
chmod +x deploy/*.sh
```

## 3. 在服务器上构建镜像

容器基础系统支持 Ubuntu `20.04` 和 `24.04`。以下示例使用 `24.04`，构建产物标记为 `pycluster:latest`。

```bash
UBUNTU_VERSION=24.04

UBUNTU_VERSION="$UBUNTU_VERSION" PYCLUSTER_IMAGE=pycluster:latest PYCLUSTER_PUSH=false \
    ./deploy/build.sh
```

在首次构建时，脚本会从 Docker Hub 拉取 Ubuntu 基础镜像，并根据当前源码安装 Python 依赖、构建应用镜像。

启动前先检查本地镜像的平台和应用版本。版本检查使用的临时容器会在命令结束后自动删除。

```bash
docker image inspect pycluster:latest --format '{{.Id}} {{.Os}}/{{.Architecture}}'
docker run --rm --network none --entrypoint /opt/venv/bin/python pycluster:latest \
    -c 'from pycluster import __version__; print(__version__)'
docker run --rm --network none --entrypoint /opt/venv/bin/python pycluster:latest -m pip check
```

### Docker Hub 或依赖下载受限

对于 `linux/amd64` 服务器，可以从项目使用的阿里云仓库拉取已发布的 `lepli/ubuntu:20.04` 或 `lepli/ubuntu:24.04`，然后打上构建脚本识别的本地标签。登录命令会交互式读取凭据。

```bash
ACR_HOST=crpi-m4bj6bz4tut6oeyx.cn-hangzhou.personal.cr.aliyuncs.com
BASE_REF="$ACR_HOST/lepli/ubuntu:$UBUNTU_VERSION"
docker login "$ACR_HOST"
docker pull "$BASE_REF"
docker tag "$BASE_REF" "ubuntu:$UBUNTU_VERSION"

APT_MIRROR=http://mirrors.aliyun.com/ubuntu \
PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ \
UBUNTU_VERSION="$UBUNTU_VERSION" PYCLUSTER_IMAGE=pycluster:latest PYCLUSTER_PUSH=false \
    ./deploy/build.sh
```

基础镜像仓库和 APT、PyPI 软件源是不同的下载入口。基础镜像拉取成功后，如果构建仍在 `apt-get` 或 `pip` 步骤报错，请分别检查服务器到对应软件源的 DNS、代理和网络连通性。若服务器是 ARM，请使用与其架构匹配的 Ubuntu 基础镜像和软件源。

## 4. 启动 administrator 集群

使用本地镜像 `pycluster:latest` 启动 `default` 集群，管理入口为服务器上的 `http://127.0.0.1:8000/`。

```bash
CLUSTER=default
PORT=8000
CONTAINER="pycluster-${CLUSTER}-admin"

PYCLUSTER_IMAGE=pycluster:latest PYCLUSTER_PULL=false \
PYCLUSTER_SSL=false PYCLUSTER_ACCESS=127.0.0.1 \
    ./deploy/cluster.sh "$CLUSTER" 127.0.0.1 "$PORT"
```

数据保存在 `pycluster-<集群名>-data` 卷，插件保存在 `pycluster-<集群名>-plugins` 卷。

## 5. 验证和访问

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

## 6. 排查启动问题

```bash
docker logs --tail 100 "$CONTAINER"
docker exec "$CONTAINER" journalctl -u "${CLUSTER}-admin.service" -n 100 --no-pager
ss -lnt "sport = :$PORT"
```
