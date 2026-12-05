#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

import os
import re
from collections import namedtuple

SOFTWARE_ID = "pycluster"
PLUGIN_PKG = f"{SOFTWARE_ID}.plugins"
PLUGIN_DIR = f"{SOFTWARE_ID}/plugins"
RES_DIR_TEMP = PLUGIN_DIR + "/{}/static"
PYTHON_MIME_TYPE = "text/x-python"
ZIP_MIME_TYPE = "application/zip"

# 运行数据目录：数据库、日志、备份等可变文件都放这里。
# 容器部署时用 PYCLUSTER_DATA_DIR=/data 挂载持久化卷；
# 未设置该变量时退回当前工作目录。
DATA_DIR = os.path.abspath(os.environ.get("PYCLUSTER_DATA_DIR", "."))

# 集群标识同时用于数据库文件名、systemd 单元和代理路径。
CLUSTER = os.environ.get("PYCLUSTER_CLUSTER", "default")
if not re.fullmatch(r"[a-z0-9_]+", CLUSTER):
    raise ValueError(f"Invalid PYCLUSTER_CLUSTER {CLUSTER!r}: use only a-z, 0-9, and _")
LOCAL_DB = os.path.join(DATA_DIR, f"{CLUSTER}.db")
LOCAL_DB_URL = "sqlite:///" + LOCAL_DB
LOG_FILE = os.path.join(DATA_DIR, f"{CLUSTER}.log")

Config = namedtuple('Config', ['id', 'plugin', 'host', 'port', 'access', 'parent', 'log', 'severity', 'ssl', 'certfile', 'keyfile', 'additional'])
