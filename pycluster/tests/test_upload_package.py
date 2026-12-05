#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

"""上传插件统一转换为同名包目录的测试。"""

import io
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

import pycluster.pycluster as xs
import pycluster.validation as validation
from tornado.testing import AsyncTestCase, gen_test

from pycluster.plugins.administrator import administrator as admin


class _NullLogger:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def _administrator():
    srv = object.__new__(admin.Administrator)
    srv._logger = _NullLogger()
    srv._config = xs.Config(id="admin", plugin="administrator", host="localhost",
                            port=8000, access="127.0.0.1", parent="", log=True,
                            severity="info", ssl=False, certfile="", keyfile="", additional="")
    return srv


def _zip_demo(source):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("demo/__init__.py", source)
    return buf.getvalue()


class UploadPackageTests(AsyncTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="pycluster-upload-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patches = [
            mock.patch.object(xs, "PLUGIN_DIR", self.tmp),
            mock.patch.object(validation, "PLUGIN_DIR", self.tmp),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.srv = object.__new__(xs.Manager)
        self.srv._logger = _NullLogger()

    @gen_test
    async def test_py_becomes_package_and_overwrites_old(self):
        old_module = os.path.join(self.tmp, "demo.py")
        with open(old_module, "wb") as f:
            f.write(b"old module")
        old_pkg = os.path.join(self.tmp, "demo")
        os.makedirs(old_pkg)
        with open(os.path.join(old_pkg, "old.py"), "wb") as f:
            f.write(b"old file")
        nested = os.path.join(old_pkg, "nested")
        os.makedirs(nested)
        with open(os.path.join(nested, "keep.txt"), "wb") as f:
            f.write(b"stale")

        ok = await self.srv._upload_plugin(
            None, b"class Demo: pass\n", "demo.py", {})

        self.assertTrue(ok)
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "demo")))
        with open(os.path.join(self.tmp, "demo", "__init__.py"), "rb") as f:
            self.assertEqual(f.read(), b"class Demo: pass\n")
        self.assertFalse(os.path.exists(old_module))
        self.assertFalse(os.path.exists(os.path.join(old_pkg, "old.py")))
        self.assertFalse(os.path.exists(os.path.join(nested, "keep.txt")))

    @gen_test
    async def test_zip_overwrites_package(self):
        pkg = os.path.join(self.tmp, "demo")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "old.py"), "wb") as f:
            f.write(b"old")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("demo/__init__.py", "class Demo: pass\n")
            z.writestr("demo/helper.py", "VALUE = 1\n")

        ok = await self.srv._upload_plugin(
            None, buf.getvalue(), "demo.zip", {})

        self.assertTrue(ok)
        with open(os.path.join(pkg, "__init__.py"), "r") as f:
            self.assertIn("class Demo", f.read())
        self.assertFalse(os.path.exists(os.path.join(pkg, "old.py")))

    @gen_test
    async def test_zip_without_init_is_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("demo/module.py", "class Demo: pass\n")
        old = os.path.join(self.tmp, "demo.py")
        with open(old, "wb") as f:
            f.write(b"old")

        ok = await self.srv._upload_plugin(
            None, buf.getvalue(), "demo.zip", {})

        self.assertFalse(ok)
        self.assertTrue(os.path.exists(old))

    @gen_test
    async def test_zip_broken_init_is_normalized(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("demo/__init__.py",
                       "from .missing import Manager\n")
            z.writestr("demo/impl.py",
                       "class Demo(Manager):\n    pass\n")

        ok = await self.srv._upload_plugin(
            None, buf.getvalue(), "demo.zip", {})

        self.assertTrue(ok)
        with open(os.path.join(self.tmp, "demo", "__init__.py")) as f:
            init = f.read()
        self.assertIn("from .impl import Demo", init)

    @gen_test
    async def test_create_installs_metadata_before_importing_plugin(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("demo/__init__.py",
                       '# /// script\n# dependencies = ["requests>=2"]\n# ///\n')
            z.writestr("demo/impl.py",
                       '# /// script\n# dependencies = ["click[extra]>=8", "requests>=2"]\n# ///\n'
                       'class Demo(Manager):\n    pass\n')

        with mock.patch.object(xs.subprocess, "run") as pip:
            def find_class(stem):
                pip.assert_called_once()
                return type("Demo", (), {})

            with mock.patch.object(xs, "_plugin_class_available", side_effect=find_class):
                ok = await self.srv._install_plugin(
                    buf.getvalue(), "demo.zip", {}, validate=True, install_dependencies=True)

        self.assertTrue(ok)
        self.assertEqual(pip.call_args.args[0], [
            xs.sys.executable, "-m", "pip", "install", "--no-input", "--",
            "requests>=2", "click[extra]>=8",
        ])

    @gen_test
    async def test_start_page_installs_renamed_zip_under_its_package_name(self):
        srv = _administrator()
        srv.checkId = mock.AsyncMock(return_value=False)
        srv.getValues = mock.AsyncMock(return_value={})
        srv._start_child = mock.AsyncMock(return_value=True)
        srv._test_child = mock.AsyncMock(return_value=True)
        form = {
            "id": "child", "port": 8001, "severity": "info",
            "source": {"filename": "发布包 (1).ZIP", "content": _zip_demo("class Demo: pass\n")},
        }
        demo_class = type("Demo", (), {"__module__": "pycluster.plugins.demo"})
        with mock.patch.multiple(admin, set_env=mock.DEFAULT, put_html=mock.DEFAULT,
                                 put_error=mock.DEFAULT, put_success=mock.DEFAULT,
                                 input=mock.DEFAULT, select=mock.DEFAULT, textarea=mock.DEFAULT,
                                 file_upload=mock.DEFAULT, input_group=mock.AsyncMock(return_value=form)) as ui, \
                mock.patch.object(admin, "is_port_used", return_value=False), \
                mock.patch.object(admin, "_get_plugin_class", return_value=demo_class) as load_class, \
                mock.patch.object(admin.Tortoise, "init_models"), \
                mock.patch.object(xs, "_plugin_class_available", return_value=demo_class), \
                mock.patch.dict(os.environ):
            await xs.UiHandler.path_map["/start_service"](srv)

        srv.checkId.assert_awaited_once_with("child")
        load_class.assert_called_once_with("demo")
        self.assertEqual(srv._start_child.await_args.args[1]["plugin"], "demo")
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "demo", "__init__.py")))
        ui["put_error"].assert_not_called()
        ui["put_success"].assert_called_once()

    async def run_upgrade_page(self, pip_error=None, zip_filename=None):
        srv = _administrator()
        child = srv._config._replace(id="child", parent="admin", plugin="demo", port=8001)
        srv.getValues = mock.AsyncMock(return_value={"child": child._asdict()})
        srv.getValue = mock.AsyncMock(return_value=child._asdict())
        srv.postJson = mock.AsyncMock(return_value={"class": "Demo"})
        srv._upgrade_child = mock.AsyncMock(return_value={"pid": 123})
        uploaded = b'# /// script\n# dependencies = ["pysmb"]\n# ///\nclass Demo: pass\n'
        if zip_filename is not None:
            uploaded = _zip_demo(uploaded)
        form = {"id": "child", "source": {"filename": zip_filename or "demo.py", "content": uploaded}}
        with mock.patch.multiple(admin, set_env=mock.DEFAULT, put_html=mock.DEFAULT,
                                 put_info=mock.DEFAULT, put_error=mock.DEFAULT,
                                 put_success=mock.DEFAULT, select=mock.DEFAULT,
                                 file_upload=mock.DEFAULT, input_group=mock.AsyncMock(return_value=form)) as ui, \
                mock.patch.object(xs.subprocess, "run", side_effect=pip_error) as pip, \
                mock.patch.object(xs, "_plugin_class_available", return_value=type("Demo", (), {})):
            await xs.UiHandler.path_map["/upgrade_service"](srv)
        self.assertEqual(pip.call_args.args[0], [
            xs.sys.executable, "-m", "pip", "install", "--no-input", "--", "pysmb"])
        return srv, ui

    @gen_test
    async def test_upgrade_page_installs_new_requirement(self):
        srv, ui = await self.run_upgrade_page()
        srv._upgrade_child.assert_awaited_once_with(None, {"id": "child"})
        ui["put_success"].assert_called_once()

    @gen_test
    async def test_upgrade_page_installs_renamed_zip(self):
        srv, ui = await self.run_upgrade_page(zip_filename="发布包 (2).zip")
        srv._upgrade_child.assert_awaited_once_with(None, {"id": "child"})
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "demo", "__init__.py")))
        ui["put_error"].assert_not_called()
        ui["put_success"].assert_called_once()

    def test_zip_upload_requires_zip_extension(self):
        content = _zip_demo("class Demo: pass\n")
        for filename in ("发布包", "发布包.txt", "发布包.py"):
            with self.subTest(filename=filename), self.assertRaisesRegex(ValueError, r"\.zip"):
                admin._get_plugin_upload_target({"filename": filename, "content": content})

    def test_zip_extension_requires_zip_content(self):
        with self.assertRaisesRegex(ValueError, "有效的 ZIP"):
            admin._get_plugin_upload_target({"filename": "发布包.zip", "content": b"class Demo: pass\n"})

    @gen_test
    async def test_upgrade_page_keeps_service_running_on_dependency_failure(self):
        pkg = os.path.join(self.tmp, "demo")
        os.mkdir(pkg)
        init = os.path.join(pkg, "__init__.py")
        with open(init, "wb") as source:
            source.write(b"# original")
        failure = subprocess.CalledProcessError(1, ["pip"], stderr="offline")
        srv, ui = await self.run_upgrade_page(failure)
        srv._upgrade_child.assert_not_awaited()
        self.assertIn("offline", ui["put_error"].call_args.args[0])
        with open(init, "rb") as source:
            self.assertEqual(source.read(), b"# original")

    @gen_test
    async def test_pip_failure_preserves_existing_plugin(self):
        pkg = os.path.join(self.tmp, "demo")
        os.makedirs(pkg)
        init = os.path.join(pkg, "__init__.py")
        with open(init, "wb") as source:
            source.write(b"# old plugin\n")

        uploaded = b'# /// script\n# dependencies = ["does-not-exist"]\n# ///\n'
        failure = subprocess.CalledProcessError(1, ["pip"], stderr="No matching distribution")
        with mock.patch.object(xs.subprocess, "run", side_effect=failure), \
                mock.patch.object(xs, "_plugin_class_available") as find_class:
            with self.assertRaisesRegex(xs.PluginDependencyError, "No matching distribution"):
                await self.srv._install_plugin(
                    uploaded, "demo.py", {}, validate=True, install_dependencies=True)

        find_class.assert_not_called()
        with open(init, "rb") as source:
            self.assertEqual(source.read(), b"# old plugin\n")
        self.assertEqual(os.listdir(self.tmp), ["demo"])

    @gen_test
    async def test_invalid_metadata_stops_creation_before_pip(self):
        uploaded = b'# /// script\n# dependencies = ["package=>1"]\n# ///\n'
        with mock.patch.object(xs.subprocess, "run") as pip:
            with self.assertRaisesRegex(xs.PluginDependencyError, "__init__.py"):
                await self.srv._install_plugin(
                    uploaded, "demo.py", {}, validate=True, install_dependencies=True)
        pip.assert_not_called()
        self.assertEqual(os.listdir(self.tmp), [])

    @gen_test
    async def test_expected_class_mismatch_restores_old(self):
        pkg = os.path.join(self.tmp, "demo")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "__init__.py"), "w") as f:
            f.write("old package\n")

        new_cls = type("NewClass", (), {})
        with mock.patch.object(
                xs, "_plugin_class_available", return_value=new_cls):
            ok = await self.srv._install_plugin(
                b"class NewClass: pass\n", "demo.py", {},
                validate=True, expected_class="OldClass")

        self.assertFalse(ok)
        with open(os.path.join(pkg, "__init__.py")) as f:
            self.assertEqual(f.read(), "old package\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
