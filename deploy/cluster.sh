#!/bin/bash
# 在同一台服务器上部署一个 administrator 服务集群。
#
# 一个集群 = 一个容器 = 根 administrator + 它管理的全部服务。
# 所有集群复用同一个 pycluster 镜像，不使用 Docker Compose。
#
# 用法:
#   ./deploy/cluster.sh <cluster> <host> <root-port>
#
# 例:
#   ./deploy/cluster.sh default example.com 8000
#
# 前置条件:
#   Docker Engine 20.10+（无需 Compose）
#
# 镜像来源:
#   默认用本地 PYCLUSTER_IMAGE，缺失时 ./deploy/build.sh 构建；
#   PYCLUSTER_PULL=true 改为从镜像仓库拉取，PYCLUSTER_PULL=always 每次部署都拉取。
set -euo pipefail

if [ "$#" -ne 3 ]; then
    echo "usage: $0 <cluster> <host> <root-port>" >&2
    exit 1
fi

CLUSTER="$1"
HOST="${2,,}"
ROOT_PORT="$3"

if [ -z "${HOST}" ]; then
    echo "host must not be empty" >&2
    exit 1
fi
if ! [[ "${HOST}" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "invalid host (use a domain or IPv4 address, without scheme/path): ${HOST}" >&2
    exit 1
fi

is_port() {
    [[ "$1" =~ ^[0-9]+$ ]] && [ "$1" -ge 1 ] && [ "$1" -le 65535 ]
}

if ! is_port "${ROOT_PORT}"; then
    echo "invalid root port: ${ROOT_PORT}" >&2
    exit 1
fi

cd "$(dirname "$0")/.."
source deploy/lib-cluster.sh
source deploy/lib-caddy.sh
validate_cluster_name "$CLUSTER"

IMAGE="${PYCLUSTER_IMAGE:-pycluster:latest}"
NAME="pycluster-${CLUSTER}-admin"
DATA_VOLUME="pycluster-${CLUSTER}-data"
PLUGIN_VOLUME="pycluster-${CLUSTER}-plugins"
SSL="${PYCLUSTER_SSL:-true}"
MANAGE_CADDY="${PYCLUSTER_MANAGE_CADDY:-true}"
ACCESS="${PYCLUSTER_ACCESS:-}"
ROOT_ID="${PYCLUSTER_ID:-admin}"
if ! [[ "${ROOT_ID}" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$ ]]; then
    echo "invalid administrator instance ID: ${ROOT_ID}" >&2
    exit 1
fi
if [ -z "${ACCESS}" ]; then
    if [ "${SSL}" = "true" ]; then
        # 启用 Caddy 时服务只监听回环地址，由 Caddy 统一对外。
        ACCESS=127.0.0.1
    else
        ACCESS=0.0.0.0
    fi
fi

# ── 1. 所有集群共用的镜像 ─────────────────────────────────────────────────
# 默认：本地没有 PYCLUSTER_IMAGE 时用 ./deploy/build.sh 构建。
# PYCLUSTER_PULL=true   本地没有时从镜像仓库拉取（PYCLUSTER_IMAGE 需为仓库引用）
# PYCLUSTER_PULL=always 每次部署都拉取，用于仓库里已有新镜像的滚动升级
PULL_MODE="${PYCLUSTER_PULL:-false}"
case "${PULL_MODE}" in
    true|always|false) ;;
    *)
        echo "invalid PYCLUSTER_PULL: ${PULL_MODE} (use true | always | false)" >&2
        exit 1
        ;;
esac

if [ "${PULL_MODE}" = "always" ] || ! docker image inspect "${IMAGE}" >/dev/null 2>&1; then
    if [ "${PULL_MODE}" = "false" ]; then
        ./deploy/build.sh
    else
        case "${IMAGE}" in
            */*) ;;
            *)
                echo "PYCLUSTER_PULL=${PULL_MODE} 需要把 PYCLUSTER_IMAGE 设为镜像仓库引用，" >&2
                echo "例如 PYCLUSTER_IMAGE=registry.example.com/my-ns/pycluster:1.2.3；当前为 ${IMAGE}" >&2
                exit 1
                ;;
        esac
        ./deploy/pull.sh --no-retag "${IMAGE}"
    fi
fi

# ── 2. Caddy（可选）：TLS 与 /<cluster>/<id> 动态路由 ───────────────────────
sites_dir=
if [ "${SSL}" = "true" ] && [ "${MANAGE_CADDY}" = "true" ]; then
    caddy_running=$(docker inspect -f '{{.State.Running}}' pycluster-caddy 2>/dev/null || true)
    ./deploy/caddy.sh
    sites_dir=$(caddy_sites_dir)
    exec 9>"$sites_dir/.pycluster-sites.lock"
    flock 9

    reload_caddy=false
    if ! caddy_site_for_host "$sites_dir" "$HOST" >/dev/null; then
        site="$sites_dir/@${HOST}.caddy"
        cat > "$site" <<EOF
https://${HOST} {
    tls internal
    handle {
        respond "Not Found" 404
    }
}
EOF
        reload_caddy=true
    fi

    # Caddy reload 会丢弃动态路由，重启已有集群容器让路由重新注册。
    if [ "$reload_caddy" = "true" ] || [ "$caddy_running" != "true" ]; then
        if ! ./deploy/sync-caddy.sh; then
            if [ "$reload_caddy" = "true" ]; then rm -- "$site"; fi
            exit 1
        fi
    fi
fi

# ── 3. 持久化卷 ───────────────────────────────────────────────────────────
docker volume create "${DATA_VOLUME}" >/dev/null
docker volume create "${PLUGIN_VOLUME}" >/dev/null

# ── 4. 启动/重建集群容器 ──────────────────────────────────────────────────
if docker inspect "${NAME}" >/dev/null 2>&1; then
    docker stop -t 30 "${NAME}" >/dev/null
    docker rm "${NAME}" >/dev/null
fi

env_args=(
    --env "PYCLUSTER_CLUSTER=${CLUSTER}"
    --env "PYCLUSTER_ID=${ROOT_ID}"
    --env "PYCLUSTER_PLUGIN=administrator"
    --env "PYCLUSTER_HOST=${HOST}"
    --env "PYCLUSTER_PORT=${ROOT_PORT}"
    --env "PYCLUSTER_ACCESS=${ACCESS}"
    --env "PYCLUSTER_SSL=${SSL}"
    --env "PYCLUSTER_LOG=${PYCLUSTER_LOG:-true}"
    --env "PYCLUSTER_SEVERITY=${PYCLUSTER_SEVERITY:-info}"
    --env "PYCLUSTER_DATA_DIR=/data"
)
if [ -n "${PYCLUSTER_LIBS:-}" ]; then
    env_args+=(--env "PYCLUSTER_LIBS=${PYCLUSTER_LIBS}")
fi
if [ -n "${PYCLUSTER_ADDITIONAL:-}" ]; then
    env_args+=(--env "PYCLUSTER_ADDITIONAL=${PYCLUSTER_ADDITIONAL}")
fi
# Manager 子服务巡检参数（见 pycluster/pycluster.py）
if [ -n "${PYCLUSTER_CHILD_REAP_INTERVAL:-}" ]; then
    env_args+=(--env "PYCLUSTER_CHILD_REAP_INTERVAL=${PYCLUSTER_CHILD_REAP_INTERVAL}")
fi
if [ -n "${PYCLUSTER_CHILD_DEAD_THRESHOLD:-}" ]; then
    env_args+=(--env "PYCLUSTER_CHILD_DEAD_THRESHOLD=${PYCLUSTER_CHILD_DEAD_THRESHOLD}")
fi
if [ -n "${PYCLUSTER_CHILD_PROBE_TIMEOUT:-}" ]; then
    env_args+=(--env "PYCLUSTER_CHILD_PROBE_TIMEOUT=${PYCLUSTER_CHILD_PROBE_TIMEOUT}")
fi
if [ -n "${PYCLUSTER_SHUTDOWN_GRACE:-}" ]; then
    env_args+=(--env "PYCLUSTER_SHUTDOWN_GRACE=${PYCLUSTER_SHUTDOWN_GRACE}")
fi

docker run -d \
    --name "${NAME}" \
    --label pycluster.managed=true \
    --label "pycluster.cluster=${CLUSTER}" \
    --label pycluster.role=root \
    --network host \
    --privileged \
    --cgroupns=host \
    --stop-signal SIGRTMIN+3 \
    --stop-timeout 30 \
    --tmpfs /run \
    --tmpfs /run/lock \
    --tmpfs /tmp \
    --restart unless-stopped \
    "${env_args[@]}" \
    --volume "${PLUGIN_VOLUME}:/opt/pycluster/pycluster/plugins" \
    --volume "${DATA_VOLUME}:/data" \
    "${IMAGE}" >/dev/null

if [ -n "$sites_dir" ]; then
    printf '%s\n' "$HOST" > "$sites_dir/.cluster-${CLUSTER}.host"
fi

echo "cluster ${CLUSTER} started"
echo "  image     : ${IMAGE}"
echo "  container : ${NAME}"
echo "  host      : ${HOST}"
echo "  root port : ${ROOT_PORT}"
echo "  access    : ${ACCESS}"
if [ "${SSL}" = "true" ] && [ "${MANAGE_CADDY}" != "true" ]; then
    echo "  caddy     : external 127.0.0.1:2019"
fi
if [ "${SSL}" = "true" ]; then
    echo "  UI        : https://${HOST}/${CLUSTER}/${ROOT_ID}/"
else
    # 不使用 Caddy 时服务直接监听端口，UI 在根路径 "/"。
    echo "  UI        : http://${HOST}:${ROOT_PORT}/"
fi
