from unittest import mock

from pywebio import config
from pywebio.output import put_text
from tornado.testing import AsyncHTTPTestCase, gen_test
from tornado.web import Application
from tornado.websocket import websocket_connect

from pycluster.pycluster import UiHandler


class UiHandlerTests(AsyncHTTPTestCase):
    def get_app(self):
        @config(theme="yeti")
        async def page(service):
            put_text(service.message)

        service = mock.Mock(message="async page rendered")
        with mock.patch.dict(UiHandler.path_map, {"/": page}):
            return Application([(r"/", UiHandler("/", service))])

    @gen_test
    async def test_configured_async_page_renders_over_websocket(self):
        response = await self.http_client.fetch(self.get_url("/"))
        self.assertIn(b"/bs-theme/yeti.min.css", response.body)

        socket = await websocket_connect(
            self.get_url("/?session=NEW").replace("http://", "ws://", 1)
        )
        try:
            message = await socket.read_message()
            while message is not None and "async page rendered" not in message:
                message = await socket.read_message()
            self.assertIsNotNone(message)
        finally:
            socket.close()
