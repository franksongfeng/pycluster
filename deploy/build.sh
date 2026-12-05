#!/bin/bash
# 构建所有集群共用的 PyCluster 镜像。
#
# 用法:
#   PYCLUSTER_IMAGE=pycluster:latest ./deploy/build.sh
#   UBUNTU_VERSION=24.04 ./deploy/build.sh
#
# 国内网络可选用：
#   APT_MIRROR=http://mirrors.aliyun.com/ubuntu \
#   PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ \
#   ./deploy/build.sh
#
# 构建并推送到镜像仓库：
#   PYCLUSTER_PUSH=true \
#   PYCLUSTER_REPO=registry.cn-hangzhou.aliyuncs.com/my-ns/pycluster \
#   ./deploy/build.sh
set -euo pipefail

cd "$(dirname "$0")/.."

UBUNTU_VERSION="${UBUNTU_VERSION:-20.04}"
case "${UBUNTU_VERSION}" in
    20.04|24.04) ;;
    *) echo "Unsupported Ubuntu version: ${UBUNTU_VERSION} (expected 20.04 or 24.04)" >&2; exit 1 ;;
esac
IMAGE="${PYCLUSTER_IMAGE:-pycluster:latest}"
BASE_IMAGE="ubuntu:${UBUNTU_VERSION}"

args=(--build-arg "UBUNTU_VERSION=${UBUNTU_VERSION}")
if [ -n "${APT_MIRROR:-}" ]; then
    args+=(--build-arg "APT_MIRROR=${APT_MIRROR}")
fi
if [ -n "${PIP_INDEX_URL:-}" ]; then
    args+=(--build-arg "PIP_INDEX_URL=${PIP_INDEX_URL}")
fi

if ! docker image inspect "${BASE_IMAGE}" >/dev/null 2>&1; then
    echo "base image ${BASE_IMAGE} not found, pulling..."
    if ! docker pull "${BASE_IMAGE}"; then
        echo "failed to pull ${BASE_IMAGE}." >&2
        echo "Configure a Docker registry mirror, or pull a mirror image and tag it as ${BASE_IMAGE}." >&2
        echo "See the '国内网络 / Docker Hub 不可达' section in DOCKER.md." >&2
        exit 1
    fi
fi

# 不强制 --pull，允许使用预先下载并标记的本地基础镜像。
docker build "${args[@]}" -t "${IMAGE}" -f Dockerfile .
echo "built ${IMAGE}"

# 构建即推送：构建完成后把同一个镜像推到 PYCLUSTER_REPO。
if [ "${PYCLUSTER_PUSH:-false}" = "true" ]; then
    if [ -z "${PYCLUSTER_REPO:-}" ]; then
        echo "PYCLUSTER_PUSH=true 需要同时设置 PYCLUSTER_REPO（镜像仓库地址）" >&2
        exit 1
    fi
    PYCLUSTER_IMAGE="${IMAGE}" ./deploy/push.sh
fi
