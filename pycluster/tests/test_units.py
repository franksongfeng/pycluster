#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.

"""systemd socket activation 单元生成的测试。"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pycluster import service
from pycluster.constants import Config
from pycluster.service import generate_service_file, generate_socket_file


def _config(**overrides):
    fields = dict(
        id="demo", plugin="helloworld", host="localhost", port=9001,
        access="127.0.0.1", parent="admin", log=True, severity="info",
        ssl=False, certfile="", keyfile="", additional="",
    )
    fields.update(overrides)
    return Config(**fields)


@mock.patch.object(service, "CLUSTER", "cluster1")
class UnitGenerationTests(unittest.TestCase):
    def test_service_requires_socket(self):
        text = generate_service_file(_config())
        self.assertIn("Requires=cluster1-admin.service cluster1-demo.socket", text)
        self.assertIn("After=cluster1-admin.service cluster1-demo.socket", text)
        self.assertIn("PartOf=cluster1-admin.service", text)
        self.assertIn("TimeoutStopSec=30", text)

    def test_root_service_after_network(self):
        text = generate_service_file(_config(parent=""))
        # network.target 只保留在 After 中，不再作为 Requires
        self.assertIn("Requires=cluster1-demo.socket", text)
        self.assertIn("After=network.target cluster1-demo.socket", text)
        self.assertNotIn("Requires=network.target", text)
        self.assertNotIn("PartOf=", text)

    def test_socket_listen_address(self):
        text = generate_socket_file(_config())
        self.assertIn("ListenStream=127.0.0.1:9001", text)
        self.assertIn("Service=cluster1-demo.service", text)
        self.assertIn("PartOf=cluster1-admin.service", text)

    def test_socket_without_parent_has_no_partof(self):
        text = generate_socket_file(_config(parent=""))
        self.assertNotIn("PartOf=", text)

    def test_service_status_explicitly_selects_service_unit(self):
        with mock.patch.object(service, "_get_unit_status") as status:
            service.get_service_status("demo.socket")
        status.assert_called_once_with("cluster1-demo.socket.service")


@mock.patch.object(service, "CLUSTER", "cluster1")
class UnitCleanupTests(unittest.TestCase):
    def test_systemctl_failure_preserves_unit_files(self):
        for command in ("stop_socket", "disable_socket", "stop_service", "disable_service"):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as directory:
                unit_files = [Path(directory) / name
                              for name in ("cluster1-demo.service", "cluster1-demo.socket")]
                for path in unit_files:
                    path.touch()
                with mock.patch.object(service, "SERVICE_DIR", directory), \
                        mock.patch.multiple(service, **{
                            name: mock.Mock(return_value=name != command)
                            for name in ("stop_socket", "disable_socket",
                                         "stop_service", "disable_service")
                        }), mock.patch.object(service, "reload_systemd") as reload:
                    self.assertFalse(service.close_service("demo"))
                reload.assert_not_called()
                self.assertTrue(all(path.is_file() for path in unit_files))

    def test_cleanup_can_retry_reload_after_units_have_been_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "cluster1-demo.service").touch()
            (Path(directory) / "cluster1-demo.socket").touch()
            with mock.patch.object(service, "SERVICE_DIR", directory), \
                    mock.patch.object(service, "_run_systemctl") as run, \
                    mock.patch.object(service, "_get_unit_status", return_value={
                        "LoadState": "not-found", "ActiveState": "inactive"}):
                run.side_effect = [True, True, True, True, False, True]
                self.assertFalse(service.close_service("demo"))
                self.assertTrue(service.close_service("demo"))
            self.assertEqual(run.call_args_list[-2:], [mock.call(["daemon-reload"])] * 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
