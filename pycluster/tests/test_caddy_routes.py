"""Cluster-scoped Caddy routes and optimistic concurrency."""

import json
from types import SimpleNamespace
from unittest import mock

from tornado.testing import AsyncTestCase, gen_test

from pycluster import proxy


def response(code, routes=None, etag=None):
    return SimpleNamespace(code=code, body=json.dumps(routes).encode(),
                           headers={"ETag": etag} if etag else {})


class CaddyRouteTests(AsyncTestCase):
    def route(self, cluster, service_id="admin", port=8000):
        with mock.patch.object(proxy, "CLUSTER", cluster):
            return proxy._route_obj("example.com", service_id, port)

    def test_clusters_use_different_ids_and_paths_on_the_same_host(self):
        first = self.route("cluster1")
        second = self.route("cluster2", port=9000)
        for route, cluster, port in ((first, "cluster1", 8000), (second, "cluster2", 9000)):
            path = f"/{cluster}/admin"
            self.assertEqual(route["@id"], f"{cluster}-admin")
            self.assertEqual(route["match"], [{"host": ["example.com"], "path": [path, path + "/*"]}])
            redirect, upstream = route["handle"][0]["routes"]
            self.assertEqual(redirect["match"], [{"path": [path]}])
            self.assertEqual(upstream["handle"][0]["strip_path_prefix"], path)
            self.assertEqual(upstream["handle"][1]["upstreams"], [{"dial": f"127.0.0.1:{port}"}])

    @gen_test
    async def test_add_retries_conflict_without_losing_concurrent_route(self):
        sibling = self.route("cluster2", port=9000)
        with mock.patch.object(proxy, "CLUSTER", "cluster1"), \
                mock.patch.object(proxy, "caddy_find_server_by_site_address", return_value="srv0"), \
                mock.patch.object(proxy, "_fetch", side_effect=[
                    response(200, [], "old"),
                    response(412),
                    response(200, [sibling], "new"),
                    response(200),
                ]) as fetch:
            self.assertTrue(await proxy.caddy_add_route("example.com", "admin", 8000))

        patch_call = fetch.await_args_list[-1]
        self.assertEqual(patch_call.kwargs["etag"], "new")
        self.assertEqual(json.loads(patch_call.args[2]), [self.route("cluster1"), sibling])

    @gen_test
    async def test_delete_keeps_sibling_cluster_route(self):
        first = self.route("cluster1")
        sibling = self.route("cluster2", port=9000)
        with mock.patch.object(proxy, "CLUSTER", "cluster1"), \
                mock.patch.object(proxy, "caddy_find_server_by_site_address", return_value="srv0"), \
                mock.patch.object(proxy, "_fetch", side_effect=[
                    response(200, [first, sibling], "current"), response(200),
                ]) as fetch:
            self.assertTrue(await proxy.caddy_del_route("example.com", "admin"))
        self.assertEqual(json.loads(fetch.await_args.args[2]), [sibling])

    @gen_test
    async def test_existing_id_for_different_path_is_preserved(self):
        existing = self.route("cluster-extra")
        with mock.patch.object(proxy, "CLUSTER", "cluster"), \
                mock.patch.object(proxy, "caddy_find_server_by_site_address", return_value="srv0"), \
                mock.patch.object(proxy, "_fetch", return_value=response(200, [existing], "current")) as fetch:
            self.assertFalse(await proxy.caddy_add_route("example.com", "extra-admin", 9000))
            self.assertFalse(await proxy.caddy_del_route("example.com", "extra-admin"))
        self.assertEqual([call.args[0] for call in fetch.await_args_list], ["GET", "GET"])
