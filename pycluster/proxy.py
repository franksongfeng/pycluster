#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

##############################################################################
# Libraries
##############################################################################

import json
import traceback
from urllib.parse import urlparse
from typing import Optional

from tornado.httpclient import AsyncHTTPClient, HTTPRequest
from tornado.locks import Lock

from pycluster.constants import CLUSTER


##############################################################################
# Constants and Variables and Functions
##############################################################################

# 强制使用 CurlAsyncHTTPClient，解决 SimpleAsyncHTTPClient 的 chunked/trailer 兼容性问题
AsyncHTTPClient.configure("tornado.curl_httpclient.CurlAsyncHTTPClient")

CADDY_ADMIN  = "http://127.0.0.1:2019"
_lock = Lock()                      # tornado.locks.Lock，支持 async with


async def caddy_find_server_by_site_address(site_address: str) -> Optional[str]:
    """
    根据 Caddyfile 中的站点地址（如 "https://example.com"）查找对应的 server_name。

    :param site_address: 站点地址，可带协议（https://example.com）或纯域名（example.com）
    :return: server_name（如 "srv0"）；未找到时返回 None
    """
    # 1. 解析出域名（host）
    domain = _extract_domain(site_address)
    if not domain:
        return None

    # 2. 拉取全部 server 配置
    try:
        resp = await _fetch("GET", f"{CADDY_ADMIN}/config/apps/http/servers")
        if resp.code >= 400:
            return None
        servers = json.loads(resp.body or b"{}") or {}
    except Exception:
        traceback.print_exc()
        return None

    # 3. 遍历每个 server，检查其 routes 中的 host 匹配器
    for server_name, cfg in servers.items():
        try:
            routes = cfg.get("routes") or []
            if _domain_in_routes(routes, domain):
                return server_name
        except Exception:
            traceback.print_exc()
            continue

    return None


def _extract_domain(site_address: str) -> Optional[str]:
    """
    从站点地址中提取域名。
    支持 "https://example.com"、"http://example.com"、"example.com"、":443" 等形式。
    """
    site_address = site_address.strip()
    if not site_address:
        return None

    # 如果看起来像 URL（含 ://），用 urlparse
    if "://" in site_address:
        parsed = urlparse(site_address)
        return parsed.hostname.lower() if parsed.hostname else None

    # 纯域名或带端口的域名
    # 去掉可能存在的端口（如 "example.com:8080"）
    if ":" in site_address:
        # 纯端口（如 ":443"）表示无域名，返回 None
        host_part = site_address.split(":", 1)[0]
        if not host_part:
            return None
        return host_part.lower()

    return site_address.lower()


def _domain_in_routes(routes: list, domain: str) -> bool:
    for route in routes or []:
        for matcher in route.get("match") or []:
            for host in matcher.get("host") or []:
                if _host_matches(host, domain):
                    return True
        for handler in route.get("handle") or []:
            if handler.get("handler") == "subroute":
                if _domain_in_routes(handler.get("routes") or [], domain):
                    return True
            elif handler.get("routes"):
                if _domain_in_routes(handler.get("routes") or [], domain):
                    return True
    return False


def _host_matches(pattern: str, domain: str) -> bool:
    pattern, domain = pattern.strip().lower(), domain.strip().lower()
    if pattern == domain:
        return True
    if not pattern or "*" not in pattern:
        return False
    if pattern.startswith("*."):
        suffix = pattern[2:]
        return domain.endswith("." + suffix) and domain.count(".") == suffix.count(".") + 1
    if pattern.endswith("*"):
        return domain.startswith(pattern[:-1])
    return False


# ── 路由构造 ────────────────────────────────────────────────
# Caddy 的 @id 是全局命名空间，集群名在同一个 Caddy 实例内应唯一。
def _rid(srv_id: str) -> str:
    return f"{CLUSTER}-{srv_id}"


def _prefix(srv_id: str) -> str:
    return f"/{CLUSTER}/{srv_id}"


def _route_match(srv_host: str, srv_id: str) -> list:
    prefix = _prefix(srv_id)
    return [{"host": [srv_host], "path": [prefix, f"{prefix}/*"]}]


def _routes_url(server_name: str) -> str:
    return f"{CADDY_ADMIN}/config/apps/http/servers/{server_name}/routes"


def _route_obj(srv_host: str, srv_id: str, port: int) -> dict:
    """按域名和集群路径转发，并为服务首页补齐尾斜杠。"""
    prefix = _prefix(srv_id)
    return {
        "@id": _rid(srv_id),
        "match": _route_match(srv_host, srv_id),
        "terminal": True,
        "handle": [
            {
                "handler": "subroute",
                "routes": [
                    {
                        "match": [{"path": [prefix]}],
                        "handle": [{
                            "handler": "static_response",
                            "status_code": "308",
                            "headers": {"Location": [prefix + "/{http.request.orig_uri.prefixed_query}"]},
                        }],
                    },
                    {
                        "handle": [
                            {"handler": "rewrite", "strip_path_prefix": prefix},
                            {
                                "handler": "reverse_proxy",
                                "upstreams": [{"dial": f"127.0.0.1:{port}"}],
                            },
                        ],
                    },
                ]
            },
        ],
    }


# ── 底层 HTTP 封装 ──────────────────────────────────────────
async def _fetch(method: str, url: str, body: bytes = None, timeout: float = 5.0,
                 etag: Optional[str] = None):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if etag is not None:
        headers["If-Match"] = etag
    req = HTTPRequest(
        url,
        method=method,
        headers=headers,
        body=body,
        request_timeout=timeout,
    )
    return await AsyncHTTPClient().fetch(req, raise_error=False)


async def caddy_is_running(timeout: float = 3.0) -> bool:
    """
    检测 Caddy 是否在运行（Admin API 可达即为运行）。

    - 返回 True：Caddy 进程存活 + Admin API 正常响应
    - 返回 False：进程未启动、Admin API 不可达、超时、或返回非 2xx

    注意：连接失败时 tornado 的 fetch 仍会抛异常（raise_error=False 只对 4xx/5xx 生效），
    必须 try/except 捕获，不能只看返回值。
    """
    try:
        resp = await _fetch("GET", f"{CADDY_ADMIN}/config/", timeout=timeout)
        return 200 <= resp.code < 300
    except Exception:
        traceback.print_exc()
        return False


# ── 对外接口（动态路由增删）─────────────────────────────────
async def _update_route(srv_host: str, srv_id: str, replacement: Optional[dict]) -> bool:
    rid = _rid(srv_id)
    match = _route_match(srv_host, srv_id)
    async with _lock:
        try:
            # 不同容器中的进程共享 Caddy，使用 If-Match 防止覆盖并发修改。
            for _ in range(8):
                server_name = await caddy_find_server_by_site_address(srv_host)
                if not server_name:
                    print(f"[caddy] no server found for host {srv_host}", flush=True)
                    return False

                url = _routes_url(server_name)
                resp = await _fetch("GET", url)
                etag = resp.headers.get("ETag")
                if resp.code != 200 or not etag:
                    print(f"[caddy] could not read routes with ETag: {resp.code}", flush=True)
                    return False

                routes = json.loads(resp.body) or []
                updated = []
                for route in routes:
                    if route.get("@id") != rid:
                        updated.append(route)
                    elif route.get("match") != match:
                        print(f"[caddy] route ID {rid} belongs to a different host or path", flush=True)
                        return False

                if replacement is not None:
                    updated.insert(0, replacement)
                if updated == routes:
                    return True
                resp = await _fetch("PATCH", url, json.dumps(updated).encode("utf-8"), etag=etag)
                if resp.code == 412:
                    continue
                if not (200 <= resp.code < 300):
                    print(f"[caddy] PATCH {resp.code}: "
                          f"{(resp.body or b'').decode('utf-8', 'replace')[:1500]}", flush=True)
                    return False
                return True
            print(f"[caddy] too many concurrent changes for {rid}", flush=True)
            return False
        except Exception:
            traceback.print_exc()
            return False


async def caddy_add_route(srv_host: str, srv_id: str, port: int) -> bool:
    """注册或替换本服务的路由。"""
    srv_host = srv_host.lower()
    return await _update_route(srv_host, srv_id, _route_obj(srv_host, srv_id, port))


async def caddy_del_route(srv_host: str, srv_id: str) -> bool:
    """删除本服务的路由。"""
    return await _update_route(srv_host.lower(), srv_id, None)
