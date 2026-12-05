from unittest import mock

from tornado import gen, locks
from tornado.httpclient import HTTPClientError, HTTPRequest
from tornado.tcpclient import TCPClient
from tornado.testing import AsyncHTTPTestCase, gen_test
from tornado.web import Application, RequestHandler
from tornado.websocket import WebSocketHandler, websocket_connect

from pycluster.tests.test_validation import _make_config
from pycluster.pycluster import ProxyHandler, Worker


COOKIES = [
    "session=abc; Path=/; HttpOnly",
    "theme=dark; Expires=Wed, 09 Jun 2032 10:18:14 GMT",
]


class Upstream(RequestHandler):
    def get(self):
        self.set_header("X-Seen-Proto", self.request.headers.get("X-Forwarded-Proto", ""))
        for cookie in COOKIES:
            self.add_header("Set-Cookie", cookie)

    def echo(self):
        self.write(self.request.method.encode() + b":" + self.request.body)

    post = put = patch = echo


class Redirect(RequestHandler):
    def get(self):
        self.redirect("/socket")


class Events(RequestHandler):
    async def get(self):
        self.set_header("Content-Type", "text/event-stream")
        self.set_header("Connection", "x-upstream-only")
        self.set_header("X-Upstream-Only", "hidden")
        self.write("data: {}\n\n".format(self.request.headers.get("Last-Event-ID", "first")))
        await self.flush()
        await self.settings["finish_events"].wait()
        if not self.settings["events_disconnected"].is_set():
            self.write("data: second\n\n")

    def on_connection_close(self):
        self.settings["events_disconnected"].set()
        self.settings["finish_events"].set()


class CloseDelimitedEvents(RequestHandler):
    async def get(self):
        stream = self.detach()
        try:
            await stream.write(
                b"HTTP/1.0 200 OK\r\nContent-Type: text/event-stream\r\n"
                b"Connection: close, x-upstream-only\r\nX-Upstream-Only: hidden\r\n\r\n"
                b"data: resume\n\n")
            await self.settings["finish_events"].wait()
            await stream.write(b"data: second\n\n")
        finally:
            stream.close()


class EchoSocket(WebSocketHandler):
    def select_subprotocol(self, subprotocols):
        return "echo" if "echo" in subprotocols else None

    async def on_message(self, message):
        if message == "close":
            self.close(4000, "done")
        else:
            await self.write_message(message, binary=isinstance(message, bytes))

    def on_close(self):
        self.settings["socket_closed"].set()


class ProxyTests(AsyncHTTPTestCase):
    def get_app(self):
        self.finish_events = locks.Event()
        self.events_disconnected = locks.Event()
        self.socket_closed = locks.Event()
        return Application([
            (r"/children/([^/]+)(?:/(.*))?", ProxyHandler),
            (r"/", Upstream),
            (r"/upstream", Upstream),
            (r"/redirect", Redirect),
            (r"/events", Events),
            (r"/close-delimited-events", CloseDelimitedEvents),
            (r"/socket", EchoSocket),
        ], finish_events=self.finish_events, events_disconnected=self.events_disconnected,
            socket_closed=self.socket_closed)

    def setUp(self):
        super().setUp()
        self.child_config = _make_config(id="child", port=self.get_http_port())._asdict()
        server = object.__new__(Worker)
        server.getValues = mock.AsyncMock(
            return_value={"181de0ed-ba8d-4a28-a964-7567d3f6693f": self.child_config})
        server.eLog = mock.Mock()
        patcher = mock.patch.object(Worker, "getInstance", return_value=server)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get_httpserver_options(self):
        return {"xheaders": True}

    def test_empty_request_bodies(self):
        for method in ("POST", "PUT", "PATCH"):
            with self.subTest(method=method):
                response = self.fetch("/children/child/upstream", method=method, body=b"")
                self.assertEqual(response.code, 200)
                self.assertEqual(response.body, method.encode() + b":")

    def test_multiple_set_cookie_headers(self):
        response = self.fetch("/children/child/upstream")
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers.get_list("Set-Cookie"), COOKIES)

    def test_proxy_uses_child_root_when_path_is_omitted(self):
        for path in ("/children/child", "/children/child/"):
            with self.subTest(path=path):
                response = self.fetch(path)
                self.assertEqual(response.code, 200)
                self.assertEqual(response.headers.get_list("Set-Cookie"), COOKIES)

    def test_unregistered_child_returns_not_found(self):
        response = self.fetch("/children/unknown/upstream", raise_error=False)
        self.assertEqual(response.code, 404)
        self.assertIn(b"unknown", response.body)

    def test_tls_termination_keeps_upstream_on_http(self):
        self.child_config["ssl"] = True
        response = self.fetch("/children/child/upstream", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers["X-Seen-Proto"], "https")

    @gen_test
    async def test_sse_flushes_before_upstream_finishes(self):
        await self._assert_sse_streams("/children/child/events")

    @gen_test
    async def test_close_delimited_sse_flushes_before_upstream_finishes(self):
        await self._assert_sse_streams("/children/child/close-delimited-events")

    async def _assert_sse_streams(self, path):
        received = locks.Event()
        chunks = []

        def on_chunk(chunk):
            chunks.append(chunk)
            if b"data: resume\n\n" in b"".join(chunks):
                received.set()

        request = HTTPRequest(self.get_url(path),
                              headers={"Last-Event-ID": "resume"}, streaming_callback=on_chunk)
        response_future = self.http_client.fetch(request)
        try:
            await gen.with_timeout(self.io_loop.time() + 2, received.wait())
            self.assertFalse(response_future.done())
        finally:
            self.finish_events.set()
        response = await response_future
        self.assertEqual(response.headers.get_list("Content-Type"), ["text/event-stream"])
        self.assertNotIn("X-Upstream-Only", response.headers)
        self.assertEqual(b"".join(chunks), b"data: resume\n\ndata: second\n\n")

    @gen_test
    async def test_sse_disconnect_closes_upstream(self):
        client = TCPClient()
        try:
            stream = await client.connect("127.0.0.1", self.get_http_port())
            try:
                await stream.write(b"GET /children/child/events HTTP/1.1\r\nHost: localhost\r\n\r\n")
                await stream.read_until(b"data: first\n\n")
            finally:
                stream.close()
            await gen.with_timeout(self.io_loop.time() + 2, self.events_disconnected.wait())
        finally:
            self.finish_events.set()
            client.close()

    @gen_test
    async def test_websocket_relays_subprotocol_messages_and_close(self):
        url = self.get_url("/children/child/socket")
        request = HTTPRequest(url.replace("http:", "ws:", 1), headers={"Origin": self.get_url("")})
        connection = await websocket_connect(request, subprotocols=["echo"])
        try:
            self.assertEqual(connection.selected_subprotocol, "echo")
            for message in ("text", b"\x00\xff"):
                await connection.write_message(message, binary=isinstance(message, bytes))
                self.assertEqual(await connection.read_message(), message)
            await connection.write_message("close")
            self.assertIsNone(await connection.read_message())
            self.assertEqual((connection.close_code, connection.close_reason), (4000, "done"))
        finally:
            connection.close()
        await gen.with_timeout(self.io_loop.time() + 2, self.socket_closed.wait())

    @gen_test
    async def test_websocket_client_disconnect_closes_upstream(self):
        url = self.get_url("/children/child/socket").replace("http:", "ws:", 1)
        connection = await websocket_connect(url)
        connection.close()
        await gen.with_timeout(self.io_loop.time() + 2, self.socket_closed.wait())

    @gen_test
    async def test_http_passes_redirect_and_websocket_does_not_follow_it(self):
        url = self.get_url("/children/child/redirect")
        response = await self.http_client.fetch(url, follow_redirects=False, raise_error=False)
        self.assertEqual((response.code, response.headers["Location"]), (302, "/socket"))
        with self.assertRaises(HTTPClientError) as error:
            await websocket_connect(url.replace("http:", "ws:", 1))
        self.assertEqual(error.exception.code, 502)
