from asyncio import CancelledError
from datetime import timedelta
from unittest import mock

from tornado import gen
from tornado.concurrent import Future
from tornado.locks import Condition, Event
from tornado.queues import Queue
from tornado.testing import AsyncTestCase, gen_test

from pycluster.pycluster import ApiHandler, Worker


class RequestQueueTests(AsyncTestCase):
    def setUp(self):
        super().setUp()
        self.server = mock.Mock()
        self.server._req_queue = Queue()

    def enqueue(self, path):
        result = Future()
        condition = Condition()
        notified = condition.wait()
        self.server._req_queue.put_nowait((result, condition, path, {}, b"{}"))
        return result, notified

    @gen_test
    async def test_cancelled_plugin_does_not_stop_next_request(self):
        async def cancelled(server, headers, data):
            raise CancelledError()

        async def healthy(server, headers, data):
            return {"ok": True}

        with mock.patch.dict(ApiHandler.path_map, {"/cancel": cancelled, "/ok": healthy}):
            failed, first_notice = self.enqueue("/cancel")
            next_result, second_notice = self.enqueue("/ok")
            worker = gen.convert_yielded(Worker.loop(self.server))
            try:
                await gen.with_timeout(timedelta(seconds=2), self.server._req_queue.join())
                self.assertIs(failed.result(), False)
                self.assertEqual(next_result.result(), {"ok": True})
                self.assertTrue(first_notice.result())
                self.assertTrue(second_notice.result())
            finally:
                worker.cancel()
                with self.assertRaises(CancelledError):
                    await worker

    @gen_test
    async def test_cancelling_busy_consumer_cancels_plugin(self):
        started = Event()
        stopped = Event()

        async def slow(server, headers, data):
            started.set()
            try:
                await Event().wait()
            finally:
                stopped.set()

        with mock.patch.dict(ApiHandler.path_map, {"/slow": slow}):
            self.enqueue("/slow")
            worker = gen.convert_yielded(Worker.loop(self.server))
            try:
                await gen.with_timeout(timedelta(seconds=2), started.wait())
            finally:
                worker.cancel()
                with self.assertRaises(CancelledError):
                    await worker
            self.assertTrue(stopped.is_set())
            await gen.with_timeout(timedelta(seconds=2), self.server._req_queue.join())
