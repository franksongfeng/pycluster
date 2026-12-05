#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

"""Manager 子服务巡检（DrvHandler 调度与连续失败清理）的测试。"""

import time
import unittest
from datetime import timedelta
from unittest import mock

from tornado import gen
from tornado.locks import Event
from tornado.testing import AsyncTestCase, gen_test

from pycluster.constants import Config

try:
    from pycluster import pycluster as xs
    from pycluster.plugins.administrator import administrator as admin
except Exception as exc:            # pragma: no cover - 仅影响依赖不全的开发机
    xs = None
    admin = None
    XS_IMPORT_ERROR = exc
else:
    XS_IMPORT_ERROR = None

SKIP_REASON = "administrator 无法导入: {}".format(XS_IMPORT_ERROR)


class _NullLogger:
    def debug(self, *args, **kwargs):
        pass

    info = warning = error = critical = debug


def _config(**overrides):
    fields = dict(
        id="admin", plugin="administrator", host="localhost", port=8000,
        access="0.0.0.0", parent="", log=True, severity="info",
        ssl=False, certfile="", keyfile="", additional="",
    )
    fields.update(overrides)
    return Config(**fields)


def _bare_server():
    srv = object.__new__(xs.Manager)
    srv._config = _config()
    srv._logger = _NullLogger()
    srv._child_failures = {}
    srv._reaping = False
    return srv


@unittest.skipIf(admin is None, SKIP_REASON)
class ChildReaperTests(AsyncTestCase):
    def setUp(self):
        super().setUp()
        self.srv = _bare_server()
        self.srv._ioloop = self.io_loop
        self.srv.getValues = mock.AsyncMock(return_value={})
        self.srv.postJson = mock.AsyncMock(return_value={"id": "child1"})
        self.srv.delValue = mock.AsyncMock(return_value=True)

    def _child(self, child_id="child1", **overrides):
        fields = {"id": child_id, "parent": "admin", "port": 8935}
        fields.update(overrides)
        return _config(**fields)._asdict()

    @gen_test
    async def test_controller_schedules_inherited_reaper(self):
        self.assertIs(admin.Administrator._reap_dead_children, xs.Manager._reap_dead_children)
        if xs.CHILD_REAP_INTERVAL <= 0:
            self.skipTest("子服务巡检已通过环境变量禁用")

        polled = Event()

        async def get_values(agg=None):
            polled.set()
            return {}

        self.srv.getValues.side_effect = get_values
        controller = xs.DrvHandler(self.srv)
        controller.start(time.monotonic() - xs.CHILD_REAP_INTERVAL)
        try:
            await gen.with_timeout(timedelta(seconds=1), polled.wait())
            self.srv.getValues.assert_awaited_once_with(agg="Children")
        finally:
            await controller.stop()

    @gen_test
    async def test_dead_child_removed_after_threshold(self):
        key = "181de0ed-ba8d-4a28-a964-7567d3f6693f"
        self.srv.getValues.side_effect = lambda agg=None: {key: self._child()} if agg else {}
        self.srv.postJson.side_effect = Exception("down")
        with mock.patch.object(xs, "close_service", return_value=True) as close:
            for _ in range(xs.CHILD_DEAD_THRESHOLD - 1):
                await self.srv._reap_dead_children()
            self.srv.delValue.assert_not_awaited()

            await self.srv._reap_dead_children()
            self.srv.delValue.assert_awaited_once_with(key)
            close.assert_called_once_with("child1")

    @gen_test
    async def test_failed_cleanup_preserves_registration_for_next_poll(self):
        self.srv.getValues.return_value = {"child1": self._child()}
        self.srv.postJson.side_effect = OSError("unreachable")
        with mock.patch.object(xs, "close_service",
                               side_effect=[False, OSError("systemd unavailable"), True]) as close:
            for _ in range(xs.CHILD_DEAD_THRESHOLD + 1):
                await self.srv._reap_dead_children()
            self.srv.delValue.assert_not_awaited()

            await self.srv._reap_dead_children()
            self.srv.delValue.assert_awaited_once_with("child1")
            self.assertEqual(close.call_count, 3)
            self.assertNotIn("child1", self.srv._child_failures)

    @gen_test
    async def test_alive_child_kept(self):
        self.srv.getValues.return_value = {"child1": self._child()}
        for _ in range(xs.CHILD_DEAD_THRESHOLD + 2):
            await self.srv._reap_dead_children()
        self.srv.delValue.assert_not_awaited()
        self.assertNotIn("child1", self.srv._child_failures)

    @gen_test
    async def test_failure_counter_resets_after_success(self):
        self.srv.getValues.return_value = {"child1": self._child()}
        self.srv.postJson.side_effect = Exception("down")
        await self.srv._reap_dead_children()
        await self.srv._reap_dead_children()
        self.assertEqual(self.srv._child_failures.get("child1"), 2)

        self.srv.postJson.side_effect = None
        self.srv.postJson.return_value = {"id": "child1"}
        await self.srv._reap_dead_children()
        self.assertNotIn("child1", self.srv._child_failures)

    @gen_test
    async def test_ignores_non_config_and_other_parent(self):
        self.srv.getValues.return_value = {
            "state": True,
            "other": _config(id="other", parent="someone-else")._asdict(),
        }
        await self.srv._reap_dead_children()
        self.srv.postJson.assert_not_awaited()
        self.srv.delValue.assert_not_awaited()

    @gen_test
    async def test_child_without_port_is_removed(self):
        self.srv.getValues.return_value = {"noport": self._child("noport", port=0)}
        with mock.patch.object(xs, "close_service", return_value=True):
            for _ in range(xs.CHILD_DEAD_THRESHOLD):
                await self.srv._reap_dead_children()
        self.srv.postJson.assert_not_awaited()
        self.srv.delValue.assert_awaited_once_with("noport")

    @gen_test
    async def test_reaping_guard(self):
        # 上一次巡检未结束时，新的回调直接返回，不会重复跑
        self.srv._reaping = True
        await self.srv._reap_dead_children()
        self.srv.getValues.assert_not_awaited()
        self.assertTrue(self.srv._reaping)


if __name__ == "__main__":
    unittest.main(verbosity=2)
