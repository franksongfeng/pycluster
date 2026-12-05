#!/bin/bash
# pycluster administrator cluster container entrypoint.
#
# 一个容器 = 一个 administrator 服务集群。本脚本：
#   1. 安装可选的 PYCLUSTER_LIBS；
#   2. 生成根 administrator 的 systemd unit；
#   3. 把集群级环境写入 systemd DefaultEnvironment，供子服务继承；
#   4. exec systemd，使 PID 1 为 systemd。
set -euo pipefail

: "${PYCLUSTER_ID:=admin}"
: "${PYCLUSTER_PLUGIN:=administrator}"
: "${PYCLUSTER_HOST:=127.0.0.1}"
: "${PYCLUSTER_PORT:=8000}"
: "${PYCLUSTER_ACCESS:=0.0.0.0}"
: "${PYCLUSTER_SEVERITY:=info}"
: "${PYCLUSTER_DATA_DIR:=/data}"
PYCLUSTER_CLUSTER=$(/opt/venv/bin/python -c \
    'from pycluster.constants import CLUSTER; print(CLUSTER)')

# ── 可选的 pip 依赖 ────────────────────────────────────────────────────────
if [ -n "${PYCLUSTER_LIBS:-}" ]; then
    set -f
    pkgs=$(printf '%s' "${PYCLUSTER_LIBS}" | tr ',' ' ')
    if [ -n "${pkgs}" ]; then
        echo "[entrypoint] installing libs: ${pkgs}"
        # shellcheck disable=SC2086
        /opt/venv/bin/python -m pip install \
            --no-cache-dir --disable-pip-version-check ${pkgs}
    fi
    set +f
fi

# ── 生成 administrator 启动脚本（避免手写 systemd 转义）───────────────────
args=(
    --id "${PYCLUSTER_ID}"
    --plugin "${PYCLUSTER_PLUGIN}"
    --host "${PYCLUSTER_HOST}"
    --port "${PYCLUSTER_PORT}"
    --access "${PYCLUSTER_ACCESS}"
    --severity "${PYCLUSTER_SEVERITY}"
)
[ -n "${PYCLUSTER_PARENT:-}" ] && args+=(--parent "${PYCLUSTER_PARENT}")
[ "${PYCLUSTER_LOG:-false}" = "true" ] && args+=(--log)
[ "${PYCLUSTER_SSL:-false}" = "true" ] && args+=(--ssl)
[ -n "${PYCLUSTER_CERTFILE:-}" ] && args+=(--certfile "${PYCLUSTER_CERTFILE}")
[ -n "${PYCLUSTER_KEYFILE:-}" ] && args+=(--keyfile "${PYCLUSTER_KEYFILE}")
[ -n "${PYCLUSTER_ADDITIONAL:-}" ] && args+=(--additional "${PYCLUSTER_ADDITIONAL}")

{
    echo '#!/bin/bash'
    printf 'exec /opt/venv/bin/python -u -m pycluster'
    printf ' %q' "${args[@]}"
    echo
} > /opt/pycluster/start-unit.sh
chmod +x /opt/pycluster/start-unit.sh

# ── administrator systemd units ────────────────────────────────────────────
# 根服务和子服务统一使用 <cluster>-<id>。
UNIT_NAME="${PYCLUSTER_CLUSTER}-${PYCLUSTER_ID}"
cat > "/etc/systemd/system/${UNIT_NAME}.socket" <<EOF
[Unit]
Description=pycluster ${PYCLUSTER_ID} socket (${PYCLUSTER_CLUSTER})

[Socket]
ListenStream=${PYCLUSTER_ACCESS}:${PYCLUSTER_PORT}
NoDelay=true
Backlog=128
Service=${UNIT_NAME}.service

[Install]
WantedBy=sockets.target
EOF

cat > "/etc/systemd/system/${UNIT_NAME}.service" <<EOF
[Unit]
Description=pycluster ${PYCLUSTER_ID} (${PYCLUSTER_CLUSTER})
After=network.target ${UNIT_NAME}.socket
Requires=${UNIT_NAME}.socket

[Service]
Type=simple
WorkingDirectory=/opt/pycluster
ExecStart=/opt/pycluster/start-unit.sh
Restart=on-failure
RestartSec=3
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
EOF

mkdir -p /etc/systemd/system/multi-user.target.wants \
    /etc/systemd/system/sockets.target.wants
ln -sf "/etc/systemd/system/${UNIT_NAME}.socket" \
    "/etc/systemd/system/sockets.target.wants/${UNIT_NAME}.socket"
ln -sf "/etc/systemd/system/${UNIT_NAME}.service" \
    "/etc/systemd/system/multi-user.target.wants/${UNIT_NAME}.service"

# 容器里不需要的设备/登录服务
for unit in \
    systemd-udevd.service \
    systemd-logind.service \
    systemd-resolved.service \
    systemd-resolved.socket \
    systemd-timesyncd.service \
    getty@tty1.service; do
    ln -sf /dev/null "/etc/systemd/system/${unit}"
done

# ── 让所有 systemd 子服务继承集群级运行参数 ───────────────────────────────
# 子 administrator 和普通服务都需要这些集群级参数；路径/数字/布尔值不含空格，
# 因此可以直接写入 DefaultEnvironment。
{
    echo '[Manager]'
    printf 'DefaultEnvironment='
    printf ' "PYCLUSTER_CLUSTER=%s"' "${PYCLUSTER_CLUSTER}"
    printf ' "PYCLUSTER_DATA_DIR=%s"' "${PYCLUSTER_DATA_DIR}"
    printf ' "PYTHONPATH=/opt/pycluster"'
    printf ' "PATH=/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"'
    printf ' "LANG=C.UTF-8"'
    printf ' "TZ=%s"' "${TZ:-Asia/Shanghai}"
    echo
} > /etc/systemd/system.conf.d/10-pycluster.conf

mkdir -p /run/systemd /run/lock

echo "[entrypoint] starting systemd for cluster ${PYCLUSTER_CLUSTER}"
exec /lib/systemd/systemd --system --unit=multi-user.target
