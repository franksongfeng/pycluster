#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.
import argparse
import sys

from . import __version__
from .constants import Config, PLUGIN_PKG
from .misc import get_similar_cls

if __name__ == '__main__':
    # parse arguments
    parser = argparse.ArgumentParser(description="Commandline arguments")
    parser.add_argument("--id", type=str, required=True, help="Instance identification")
    parser.add_argument("--plugin", type=str, default="administrator", help="Application module")
    parser.add_argument("--host", type=str, required=True, help="Host access address")
    parser.add_argument("--port", type=int, required=True, help="Listening port")
    parser.add_argument("--access", type=str, default="0.0.0.0", help="Allowable access source")
    parser.add_argument("--parent", type=str, default="", help="Parent")
    parser.add_argument("--log", action="store_true", help="Log Support")
    parser.add_argument("--severity", type=str, default="debug", help="Log level")
    parser.add_argument("--ssl", action="store_true", help="SSL/TLS Support")
    parser.add_argument("--certfile", type=str, default="", help="Certification file")
    parser.add_argument("--keyfile", type=str, default="", help="Private key file")
    parser.add_argument("--additional", type=str, default="", help="Additional string")
    args = parser.parse_args()

    globals()["__version__"] = __version__

    srv_cls = get_similar_cls("{}.{}".format(PLUGIN_PKG, args.plugin), 'Manager', 1)
    if srv_cls:
        cmd_args = vars(args)
        srv_cls.getInstance(config=Config(**cmd_args)).start()
    else:
        sys.exit("Err: the plugin {} is not found!".format(args.plugin))
