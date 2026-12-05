#!/bin/bash
# 删除一个 PyCluster 集群。
#
# 默认删除容器和站点关联，保留数据卷和插件卷。
# Caddy 站点由同域名下的集群共享。
# 加 --purge 才会删除命名卷（不可恢复，请先备份）。
#
# 用法:
#   ./deploy/remove.sh <cluster>
#   ./deploy/remove.sh <cluster> --purge
set -euo pipefail

if [ "$#" -lt 1 ]; then
    echo "usage: $0 <cluster> [--purge]" >&2
    exit 1
fi

CLUSTER="$1"
shift

PURGE=false
for arg in "$@"; do
    case "${arg}" in
        --purge) PURGE=true ;;
        *)
            echo "unknown option: ${arg}" >&2
            echo "usage: $0 <cluster> [--purge]" >&2
            exit 1
            ;;
    esac
done

cd "$(dirname "$0")/.."
source deploy/lib-cluster.sh
source deploy/lib-caddy.sh
validate_cluster_name "$CLUSTER"

if [ "${PURGE}" = "true" ]; then
    echo "WARNING: --purge will delete data, plugins and certs volumes" >&2
fi

NAME="pycluster-${CLUSTER}-admin"
sites_dir="$PWD/deploy/caddy-sites"
caddy_running=false
if docker inspect pycluster-caddy >/dev/null 2>&1; then
    sites_dir=$(caddy_sites_dir)
    caddy_running=$(docker inspect -f '{{.State.Running}}' pycluster-caddy)
fi
exec 9>"$sites_dir/.pycluster-sites.lock"
flock 9

container_host=
if docker inspect "${NAME}" >/dev/null 2>&1; then
    container_host=$(caddy_container_host "$NAME")
    # 先按容器 stop signal 正常停止 systemd，再强制移除，避免直接 kill。
    docker stop -t 30 "${NAME}" >/dev/null 2>&1 || true
    docker rm -fv "${NAME}" >/dev/null
    echo "removed container ${NAME}"
else
    echo "container ${NAME} not found"
fi

caddy_release_site "$sites_dir" "$CLUSTER" "$container_host"

# Caddy reload 会丢弃动态路由；重启剩余集群让它们重新注册。
if [ "$CADDY_SITE_CHANGED" = "true" ] && [ "$caddy_running" = "true" ]; then
    ./deploy/sync-caddy.sh
fi

if [ "${PURGE}" = "true" ]; then
    for suffix in data plugins certs; do
        volume="pycluster-${CLUSTER}-${suffix}"
        if docker volume inspect "${volume}" >/dev/null 2>&1; then
            docker volume rm "${volume}" >/dev/null
            echo "removed volume ${volume}"
        fi
    done
else
    echo "volumes retained:"
    echo "  pycluster-${CLUSTER}-data"
    echo "  pycluster-${CLUSTER}-plugins"
    echo "use --purge to delete them"
fi

echo "cluster ${CLUSTER} removed"
