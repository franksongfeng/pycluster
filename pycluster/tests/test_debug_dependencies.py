"""PEP 723 dependency handling in the administrator debug session."""

import subprocess
from datetime import timedelta
from unittest import mock

from pywebio.session.coroutinebased import CoroutineBasedSession
from tornado import gen
from tornado.locks import Event
from tornado.testing import AsyncTestCase, gen_test

from pycluster import pycluster as xs
from pycluster.plugins.administrator import administrator as admin


class DebugDependencyTests(AsyncTestCase):
    def setUp(self):
        super().setUp()
        self.service = object.__new__(admin.Administrator)
        self.service._logger = mock.Mock()
        self.service.executed = mock.Mock()

    async def run_debug(self, code):
        done = Event()

        async def target():
            await self.service._run_debug_code(code)
            done.set()

        with mock.patch.multiple(admin, put_error=mock.DEFAULT,
                                 put_code=mock.DEFAULT, put_markdown=mock.DEFAULT) as ui:
            session = CoroutineBasedSession(target, {})
            try:
                await gen.with_timeout(timedelta(seconds=3), done.wait())
            finally:
                if not session.closed():
                    session.close()
        return ui

    @gen_test
    async def test_debug_installs_requirements_before_executing_code(self):
        def install(*args, **kwargs):
            self.service.executed.assert_not_called()

        with mock.patch.object(xs.subprocess, "run", side_effect=install) as pip:
            ui = await self.run_debug(
                '# /// script\n# dependencies = ["pysmb"]\n# ///\n'
                'await tornado.gen.sleep(0)\nself.executed()\nprint("ready")')

        self.assertEqual(pip.call_args.args[0], [
            xs.sys.executable, "-m", "pip", "install", "--no-input", "--", "pysmb"])
        self.service.executed.assert_called_once()
        ui["put_code"].assert_called_once_with("ready\n", language="text")
        ui["put_error"].assert_not_called()

    @gen_test
    async def test_installation_failure_resumes_session_and_skips_code(self):
        error = subprocess.CalledProcessError(1, ["pip"], stderr="package unavailable")
        with mock.patch.object(xs.subprocess, "run", side_effect=error):
            ui = await self.run_debug(
                '# /// script\n# dependencies = ["pysmb"]\n# ///\nself.executed()')
        self.service.executed.assert_not_called()
        self.assertIn("package unavailable", ui["put_error"].call_args.args[0])

    @gen_test
    async def test_invalid_metadata_skips_installation_and_execution(self):
        with mock.patch.object(xs.subprocess, "run") as pip:
            ui = await self.run_debug(
                '# /// script\n# dependencies = ["pysmb=>1"]\n# ///\nself.executed()')
        pip.assert_not_called()
        self.service.executed.assert_not_called()
        self.assertIn("Invalid PEP 723 metadata", ui["put_error"].call_args.args[0])

    @gen_test
    async def test_code_without_metadata_executes_without_pip(self):
        with mock.patch.object(xs.subprocess, "run") as pip:
            await self.run_debug("self.executed()")
        pip.assert_not_called()
        self.service.executed.assert_called_once()
