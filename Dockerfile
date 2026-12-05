# pycluster administrator 集群镜像
# 各集群复用同一镜像。容器内由 systemd 管理根 administrator 和子服务。

# 构建阶段和运行阶段共用基础系统与软件源配置。
ARG UBUNTU_VERSION=20.04
FROM ubuntu:${UBUNTU_VERSION} AS ubuntu-base
ARG APT_MIRROR=

RUN if [ -n "${APT_MIRROR}" ]; then \
        for source in /etc/apt/sources.list /etc/apt/sources.list.d/ubuntu.sources; do \
            if [ -f "$source" ]; then \
                sed -i \
                    -e "s|https\?://archive\.ubuntu\.com/ubuntu|${APT_MIRROR%/}|g" \
                    -e "s|https\?://security\.ubuntu\.com/ubuntu|${APT_MIRROR%/}|g" \
                    -e "s|https\?://ports\.ubuntu\.com/ubuntu-ports|${APT_MIRROR%/}|g" \
                    "$source"; \
            fi; \
        done; \
    fi

# 构建阶段：安装 Python 依赖
FROM ubuntu-base AS builder

ARG UBUNTU_VERSION

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        libcurl4-openssl-dev \
        libssl-dev \
        python3 \
        python3-dev \
        python3-venv \
    && rm -rf /var/lib/apt/lists/*

ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    PYTHONUNBUFFERED=1

# pip 24.3.1 是最后支持 Python 3.8 的版本。
RUN python3 -m venv /opt/venv \
    && if [ "${UBUNTU_VERSION}" = "20.04" ]; then \
        /opt/venv/bin/pip install --no-cache-dir --upgrade "pip==24.3.1" "setuptools<76" wheel tomli; \
    else \
        /opt/venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel; \
    fi

COPY pyproject.toml /tmp/pyproject.toml
COPY docker/install-deps.py /tmp/install-deps.py

RUN /opt/venv/bin/python /tmp/install-deps.py /tmp/pyproject.toml

# 运行阶段：systemd 与所选 Ubuntu 版本的系统 Python
FROM ubuntu-base

ARG UBUNTU_VERSION

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    container=docker \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    PYCLUSTER_ACCESS=0.0.0.0 \
    PYCLUSTER_DATA_DIR=/data \
    PYCLUSTER_SEVERITY=info \
    PYTHONPATH=/opt/pycluster \
    PATH="/opt/venv/bin:${PATH}"

# 安装运行时依赖，并清除安装过程中生成的 machine ID。
RUN case "${UBUNTU_VERSION}" in \
        20.04) set -- libcurl4 python3-distutils ;; \
        24.04) set -- libcurl4t64 ;; \
        *) echo "Unsupported Ubuntu version: ${UBUNTU_VERSION}" >&2; exit 1 ;; \
    esac \
    && apt-get update && apt-get install -y --no-install-recommends \
        "$@" \
        ca-certificates \
        curl \
        dbus \
        procps \
        python3 \
        sqlite3 \
        systemd \
        systemd-sysv \
        tzdata \
    && ln -fs "/usr/share/zoneinfo/${TZ}" /etc/localtime \
    && truncate -s 0 /etc/machine-id \
    && ln -sfn /etc/machine-id /var/lib/dbus/machine-id \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

COPY --from=builder /opt/venv /opt/venv
RUN /opt/venv/bin/python -m pip check \
    && /opt/venv/bin/python -c "import tornado, pywebio, pycurl, requests, psutil, tortoise, asyncpg; print('pycluster dependencies ok')"

WORKDIR /opt/pycluster

COPY pycluster ./pycluster
COPY docker/entrypoint.sh /usr/local/bin/pycluster-entrypoint

RUN sed -i 's/\r$//' /usr/local/bin/pycluster-entrypoint \
    && chmod +x /usr/local/bin/pycluster-entrypoint \
    && mkdir -p "${PYCLUSTER_DATA_DIR}" /opt/pycluster/certs \
    && mkdir -p /etc/systemd/system.conf.d /etc/systemd/system/multi-user.target.wants

VOLUME ["/data", "/opt/pycluster/pycluster/plugins"]
EXPOSE 8000
STOPSIGNAL SIGRTMIN+3

ENTRYPOINT ["/usr/local/bin/pycluster-entrypoint"]
CMD []
