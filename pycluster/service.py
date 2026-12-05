#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

##############################################################################
# Libraries
##############################################################################

import os
import sys
import subprocess
import json
import re
import time
import shlex
import urllib3
from typing import Optional, Dict, List, Any

import requests
import tornado.gen
import tornado.process

from pycluster.constants import CLUSTER, Config, LOCAL_DB, LOCAL_DB_URL, LOG_FILE
from pycluster.log import Log


##############################################################################
# Constants and Variables and Functions
##############################################################################

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SERVICE_DIR = "/etc/systemd/system"
SERVICE_TMPL = """
[Unit]
Description={}
After={}
Requires={}
{}

[Service]
Type=simple
WorkingDirectory={}
{}ExecStartPre=/bin/sleep 1.0s
ExecStart={}
Restart=on-failure
TimeoutStopSec=30

CPUQuota=50%
MemoryMax=512M

PrivateTmp=yes
ProtectHome=yes

StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""

# socket activation：监听 socket 由 systemd 持有，服务重启期间端口不会关闭，
# 新连接进入内核队列等待新进程，实现重启/升级时不出现 connection refused。
SOCKET_TMPL = """
[Unit]
Description={} socket
{}

[Socket]
ListenStream={}
NoDelay=true
Backlog=128
Service={}.service

[Install]
WantedBy=sockets.target
"""

logger = Log("service", "file", LOG_FILE, "info")


# ---------------------------------------------------------------------------
# 内部自调用辅助
#
# 云服务器（如阿里云 ECS）通常不支持 NAT hairpin：从实例内部访问自身的
# 公网 IP，流量要经 NAT 网关绕一圈回来，会超时。因此所有“对自身”的 HTTP
# 调用必须走 127.0.0.1。
#
# HTTPS 场景下，业务证书的 SAN 一般只签公网域名/IP，不包含 127.0.0.1，
# 因此内部调用必须 verify=False（本机→本机，无中间人风险）。
# ---------------------------------------------------------------------------

def get_local_url(port: int, use_ssl: bool = False) -> str:
    """本机自调用的基地址。"""
    return "{}://127.0.0.1:{}".format("https" if use_ssl else "http", port)


def get_local_verify(use_ssl: bool) -> bool:
    """
    内部自调用时 requests 的 verify 参数。

    - HTTP：True（对 http 无意义，保持默认）
    - HTTPS：False（证书 SAN 不含 127.0.0.1，必须关闭校验）
    """
    return not use_ssl


def unit_name(srv_id: str) -> str:
    """返回带集群前缀的 systemd 单元名（不含单元类型后缀）。"""
    return f"{CLUSTER}-{srv_id}"


# ---------------------------------------------------------------------------
# 所有对外接口：参数为逻辑 id；systemd unit 名直接使用该 id
# ---------------------------------------------------------------------------

def get_service_status(srv_id: str) -> Dict[str, Any]:
    """按逻辑服务 ID 查询该集群中的 service 单元。"""
    return _get_unit_status(f"{unit_name(srv_id)}.service")


def _get_unit_status(unit: str) -> Dict[str, Any]:
    try:
        result = subprocess.run(
            ["systemctl", "show", unit, "--no-page"],
            capture_output=True,
            text=True,
            check=False
        )

        status = {}
        for line in result.stdout.split('\n'):
            if '=' in line:
                key, value = line.split('=', 1)
                status[key] = value
        return status
    except Exception as e:
        logger.error(f"Failed to get service status: {e}")
        return {'name': unit, 'error': str(e)}


def get_service_status_text(srv_id: str, lines: int = 10) -> str:
    """
    获取 `systemctl status <cluster>-<id>.service` 的完整文本输出。
    """
    unit = f"{unit_name(srv_id)}.service"
    try:
        result = subprocess.run(
            ["systemctl", "status", unit,
             "-n", str(lines), "--no-pager"],
            capture_output=True, text=True, check=False,
        )
        return result.stdout or result.stderr
    except Exception as e:
        logger.error(f"Failed to get service status text: {e}")
        return ""


async def get_service_status_text_async(srv_id: str, lines: int = 20,
                                        timeout: int = 5) -> str:
    """
    异步获取 systemctl status 文本，完全基于 Tornado 事件循环，不占用任何线程。
    为避免 systemctl 在某些环境下挂住不退出，命令前置 `timeout` 工具，
    强杀超时；并在 finally 中显式回收子进程，避免残留。
    """
    unit = f"{unit_name(srv_id)}.service"
    proc = tornado.process.Subprocess(
        ["timeout", str(timeout),
         "systemctl", "status", unit,
         "-n", str(lines), "--no-pager"],
        stdout=tornado.process.Subprocess.STREAM,
        stderr=tornado.process.Subprocess.STREAM,
    )
    try:
        # 并发读两个流，避免某一端缓冲区满导致死锁
        out_b, err_b = await tornado.gen.multi([
            proc.stdout.read_until_close(),
            proc.stderr.read_until_close(),
        ])
    finally:
        # 确保子进程被回收，避免僵尸/残留
        try:
            await proc.wait_for_exit()
        except Exception:
            pass
    out = (out_b or b"").decode("utf-8", errors="replace")
    err = (err_b or b"").decode("utf-8", errors="replace")
    # systemctl status 在服务未运行时退出码非 0，但 stdout 仍有内容
    return out or err


def _run_systemctl(command: List[str]) -> bool:
    """执行 systemctl 命令的通用函数"""
    logger.info(f"_run_systemctl BEG {command}")
    try:
        subprocess.run(
            ["systemctl"] + command,
            check=True,
            capture_output=True,
            text=True
        )
        logger.info(f"systemctl {' '.join(command)} successful")
        logger.info("_run_systemctl END true")
        return True
    except subprocess.CalledProcessError as e:
        logger.error(f"systemctl {' '.join(command)} failed: {e.stderr}")
        return False


def reload_systemd() -> bool:
    """重新读取整个 systemd 的配置"""
    return _run_systemctl(["daemon-reload"])


def reload_service(srv_id: str) -> bool:
    """重新加载服务"""
    return _run_systemctl(["reload", f"{unit_name(srv_id)}.service"])

def start_service(srv_id: str) -> bool:
    """启动服务"""
    return _run_systemctl(["start", f"{unit_name(srv_id)}.service"])

def stop_service(srv_id: str) -> bool:
    """停止服务"""
    return _run_systemctl(["stop", f"{unit_name(srv_id)}.service"])

def enable_service(srv_id: str) -> bool:
    """启用服务开机自启"""
    return _run_systemctl(["enable", f"{unit_name(srv_id)}.service"])

def disable_service(srv_id: str) -> bool:
    """禁用服务开机自启"""
    return _run_systemctl(["disable", f"{unit_name(srv_id)}.service"])

def restart_service(srv_id: str) -> bool:
    return _run_systemctl(["restart", f"{unit_name(srv_id)}.service"])


def socket_active(srv_id: str) -> bool:
    """socket 单元是否处于 active（已由 systemd 持有监听端口）。"""
    result = subprocess.run(
        ["systemctl", "is-active", f"{unit_name(srv_id)}.socket"],
        capture_output=True, text=True)
    return result.returncode == 0


def upgrade_service(config: Config) -> bool:
    """热升级一个已存在的服务。

    有 socket activation 时只 restart service，socket 单元保持监听，
    重启窗口内的新连接由内核队列接住，不会 connection refused。
    旧部署（没有 socket 单元）会先停服务再补 socket，属于一次性迁移。
    """
    service_name = unit_name(config.id)
    logger.info(f"upgrade_service BEG {service_name}")
    try:
        os.makedirs(SERVICE_DIR, exist_ok=True)
        service_path = f"{SERVICE_DIR}/{service_name}.service"
        socket_path = f"{SERVICE_DIR}/{service_name}.socket"
        with open(service_path, 'w') as f:
            f.write(generate_service_file(config))
        with open(socket_path, 'w') as f:
            f.write(generate_socket_file(config))

        if not reload_systemd():
            logger.error("Failed to reload systemd!")
            return False
        enable_socket(config.id)
        enable_service(config.id)

        if not socket_active(config.id):
            # 旧部署：服务直接 bind 端口，必须先停下来让 socket 单元接管
            logger.warning(
                f"{service_name}.socket not active, migrating from direct bind")
            stop_service(config.id)
            if not start_socket(config.id):
                logger.error(f"Failed to start {service_name}.socket!")
                return False

        # 清除上次启动失败留下的 start-limit，否则 restart 会被 systemd 立即拒绝
        subprocess.run(
            ["systemctl", "reset-failed",
             f"{service_name}.service", f"{service_name}.socket"],
            capture_output=True, text=True)
        if not _run_systemctl(
                ["restart", "--no-block", f"{service_name}.service"]):
            logger.error(f"Failed to restart {service_name} service!")
            return False

        logger.info(f"upgrade_service END true {service_name}")
        return True
    except Exception as e:
        logger.error(f"Exception occurred when upgrading service: {e}")
        return False


def start_socket(srv_id: str) -> bool:
    """启动 socket activation 单元"""
    return _run_systemctl(["start", f"{unit_name(srv_id)}.socket"])


def stop_socket(srv_id: str) -> bool:
    """停止 socket activation 单元"""
    return _run_systemctl(["stop", f"{unit_name(srv_id)}.socket"])


def enable_socket(srv_id: str) -> bool:
    """设置 socket 单元开机自启"""
    return _run_systemctl(["enable", f"{unit_name(srv_id)}.socket"])


def disable_socket(srv_id: str) -> bool:
    """取消 socket 单元开机自启"""
    return _run_systemctl(["disable", f"{unit_name(srv_id)}.socket"])


# ---------------------------------------------------------------------------
# 命令行构造：用 sys.executable 保证子进程跑在本 venv 里
# ---------------------------------------------------------------------------

def get_exec_cmd(config: Config) -> str:
    cmd_parts = [
        sys.executable, "-u", "-m", "pycluster",
        "--id", shlex.quote(config.id),
        "--plugin", shlex.quote(config.plugin),
        "--host", shlex.quote(config.host),
        "--port", str(config.port)
    ]

    if config.parent:
        cmd_parts.extend(["--parent", shlex.quote(config.parent)])

    cmd_parts.extend(["--access", shlex.quote(config.access)])
    cmd_parts.extend(["--log", "--severity", shlex.quote(config.severity)])

    if config.ssl:
        cmd_parts.extend(["--ssl"])

    if config.certfile and config.keyfile:
        cmd_parts.extend(["--certfile", shlex.quote(config.certfile),
                          "--keyfile", shlex.quote(config.keyfile)])

    additional = getattr(config, "additional", "") or ""
    if additional:
        cmd_parts.extend(["--additional", shlex.quote(additional)])

    return " ".join(cmd_parts)


# ---------------------------------------------------------------------------
# systemd unit 文件生成
# ---------------------------------------------------------------------------

def generate_service_file(config: Config) -> str:
    """
    生成 systemd service 文件内容。
    unit 名直接使用服务 id；集群级环境（cluster/data dir）写入 unit，
    保证子服务使用同一个数据库。
    """
    cmd = get_exec_cmd(config)

    if config.parent:
        prior_service = f"{unit_name(config.parent)}.service"
    else:
        prior_service = 'network.target'

    description = f"{unit_name(config.id)} ({config.host}:{config.port})"

    work_dir = os.getcwd()

    env_lines = []
    for key in ("PYCLUSTER_CLUSTER", "PYCLUSTER_DATA_DIR"):
        value = os.environ.get(key)
        if value:
            value = value.replace("\\", "\\\\").replace('"', '\\"')
            env_lines.append(f'Environment="{key}={value}"')
    environment = "".join(line + "\n" for line in env_lines)

    socket_unit = f"{unit_name(config.id)}.socket"
    after = f"{prior_service} {socket_unit}"
    # network.target 只用于启动排序（After），不再放进 Requires：
    # 它只是合成 target，不应成为服务激活的强依赖。
    requires = socket_unit
    part_of = ""
    if config.parent:
        requires = f"{prior_service} {socket_unit}"
        part_of = f"PartOf={prior_service}\n"

    service_content = SERVICE_TMPL.format(
        description, after, requires, part_of,
        work_dir, environment, cmd
    )

    return service_content


def generate_socket_file(config: Config) -> str:
    """生成 systemd socket 文件：由 systemd 持有监听端口，供服务继承。"""
    part_of = ""
    if config.parent:
        part_of = "PartOf={}.service\n".format(unit_name(config.parent))
    listen = "{}:{}".format(config.access or "0.0.0.0", config.port)
    return SOCKET_TMPL.format(
        unit_name(config.id), part_of, listen, unit_name(config.id))

def _unit_belongs_to(service_path: str, config: Config) -> bool:
    """防御：unit 已存在时，校验 host/port/WorkingDirectory 是否与本 Config 一致。"""
    try:
        with open(service_path) as f:
            content = f.read()
    except Exception:
        return False
    m = re.search(r'^ExecStart=.*$', content, re.MULTILINE)
    if not m:
        return False
    line = m.group(0)
    host_ok = (f"--host {config.host}" in line) or \
              (f"--host {shlex.quote(config.host)}" in line)
    port_ok = f"--port {config.port}" in line
    work_dir = os.getcwd()
    wd_ok   = f"WorkingDirectory={work_dir}" in content
    return host_ok and port_ok and wd_ok


def open_service(config: Config) -> bool:
    logger.info(f"open_service BEG {config}")
    service_name = unit_name(config.id)
    service_path = f"{SERVICE_DIR}/{service_name}.service"

    # 防御：已存在但不属于本 Config 时拒绝覆盖
    if os.path.exists(service_path) and not _unit_belongs_to(service_path, config):
        logger.error(
            f"Unit {service_name}.service exists with different host/port; "
            f"refusing to overwrite."
        )
        return False

    try:
        os.makedirs(SERVICE_DIR, exist_ok=True)
        service_path = f"{SERVICE_DIR}/{service_name}.service"
        socket_path = f"{SERVICE_DIR}/{service_name}.socket"
        with open(service_path, 'w') as f:
            f.write(generate_service_file(config))
        with open(socket_path, 'w') as f:
            f.write(generate_socket_file(config))
        logger.info(f"Wrote unit files {service_path}, {socket_path};")

        # 先停旧服务再停旧 socket：旧版本服务可能直接占用端口，
        # 必须先释放端口，新的 socket 单元才能 bind。
        sts = get_service_status(config.id)
        if sts.get("ActiveState") == "active" and sts.get("LoadState") == "loaded":
            if not stop_service(config.id):
                logger.warning(f"Failed to stop existing {service_name}; continuing")
        stop_socket(config.id)

        if not reload_systemd():
            logger.error("Failed to reload systemd!")
            return False
        if not enable_socket(config.id):
            logger.error(f"Failed to enable {service_name}.socket!")
            return False
        if not enable_service(config.id):
            logger.error(f"Failed to enable {service_name} service!")
            return False
        # 清掉旧失败留下的 start-limit，否则重新启动会被 systemd 立即拒绝
        subprocess.run(
            ["systemctl", "reset-failed",
             f"{service_name}.service", f"{service_name}.socket"],
            capture_output=True, text=True)
        if not start_socket(config.id):
            logger.error(f"Failed to start {service_name}.socket!")
            return False
        if not start_service(config.id):
            logger.error(f"Failed to start {service_name} service!")
            return False

        logger.info(f"Started {service_name} service successfully.")
        logger.info("open_service END true")
        return True
    except Exception as e:
        logger.error(f"Exception occurred when starting service: {e}")
        return False


def close_service(srv_id: str) -> bool:
    """移除 systemd service 文件"""
    unit = unit_name(srv_id)
    logger.info(f"close_service BEG {unit}")
    try:
        service_path = f"{SERVICE_DIR}/{unit}.service"
        socket_path = f"{SERVICE_DIR}/{unit}.socket"
        # Stop the listening socket first so connections cannot reactivate the service.
        for unit_file, path, stop, disable in (
            (f"{unit}.socket", socket_path, stop_socket, disable_socket),
            (f"{unit}.service", service_path, stop_service, disable_service),
        ):
            if not os.path.exists(path):
                status = _get_unit_status(unit_file)
                if (status.get("LoadState") == "not-found"
                        and status.get("ActiveState") == "inactive"):
                    continue
            if not stop(srv_id) or not disable(srv_id):
                return False
        for path in (service_path, socket_path):
            if os.path.exists(path):
                os.unlink(path)
                logger.info(f"Deleted unit file {path}")
        rt = reload_systemd()
        logger.info(f"close_service END {rt}")
        return rt
    except Exception as e:
        logger.error(f"Exception occurred when removing service: {e}")
        return False


def reset_service(srv_id: str) -> bool:
    """重置服务（停止、禁用、重新加载）"""
    logger.info(f"reset_service BEG {unit_name(srv_id)}")
    try:
        stop_service(srv_id)
        disable_service(srv_id)
        reload_systemd()
        logger.info("reset_service END true")
        return True
    except Exception as e:
        logger.info(f"Failed to reset service {unit_name(srv_id)}: {e}")
        return False


def get_service_logs(srv_id: str, lines: int = 50) -> Optional[str]:
    """获取服务日志"""
    unit = f"{unit_name(srv_id)}.service"
    try:
        result = subprocess.run(
            ["journalctl", "-u", unit, "-n", str(lines), "--no-pager"],
            capture_output=True,
            text=True,
            check=False
        )
        logger.info(f"Get service logs {unit}")
        return result.stdout
    except Exception as e:
        logger.error(f"Failed to get service logs: {e}")
        return None


def wait_for_service_ready(srv_url: str, timeout: int = 60,
                           interval: float = 0.5,
                           verify: bool = True) -> bool:
    """
    建议传入 127.0.0.1 基地址（见 get_local_url），避免依赖云厂商 NAT
    hairpin（从服务器自身访问公网 IP）。
    HTTPS 场景下传入 verify=False，否则会因证书 SAN 不含 127.0.0.1 失败。
    """
    deadline = time.time() + timeout
    attempt = 0
    last_err = None
    while time.time() < deadline:
        attempt += 1
        try:
            resp = requests.get(srv_url + "/ping", timeout=2, verify=verify)
            if resp.status_code == 200:
                logger.info(f"Service at {srv_url} is ready "
                            f"(attempt {attempt}, verify={verify})")
                return True
            last_err = f"HTTP {resp.status_code}"
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
        time.sleep(interval)
    logger.error(f"Service at {srv_url} not ready after {timeout}s; "
                 f"attempts={attempt}, last error={last_err}")
    return False


def wait_for_service_stopped(srv_id: str, timeout: int = 30,
                             interval: float = 0.5) -> bool:
    """轮询 systemctl is-active，直到服务不再 active 或超时"""
    logger.info(f"wait_for_service_stopped BEG {timeout}s {interval}s")
    unit = f"{unit_name(srv_id)}.service"
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = subprocess.run(
            ["systemctl", "is-active", unit],
            capture_output=True, text=True, check=False
        )
        state = result.stdout.strip()
        if state not in ("active", "activating", "deactivating"):
            logger.info(f"wait_for_service_stopped END Service {unit} is stopped (state={state})")
            return True
        time.sleep(interval)
    logger.error(f"Service {unit} still active after {timeout}s")
    return False
