# -*- coding: utf-8 -*-
"""入口脚本的运维辅助逻辑：运行态文件、PID 校验、清理、参数映射。

这些逻辑不启动真实服务，重点验证「PID 被复用时不误判」和状态文件的生命周期。
"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

import bridge_server
from bridge.config import Config


class TestRuntimeFiles(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="cnbridge-cli-")
        self.config_path = os.path.join(self.tmpdir, "config.json")
        with open(self.config_path, "w", encoding="utf-8") as stream:
            json.dump({"port": 18765}, stream)
        self.config = Config.load(self.config_path, env={})

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_write_and_clear_runtime(self):
        payload = bridge_server.write_runtime(self.config, "0.0.0.0", 18765, ["http://192.168.1.9:18765"])
        self.assertEqual(payload["pid"], os.getpid())
        self.assertTrue(os.path.exists(self.config.runtime_path))
        self.assertTrue(os.path.exists(self.config.pid_path))
        with open(self.config.runtime_path, encoding="utf-8") as stream:
            stored = json.load(stream)
        self.assertEqual(stored["port"], 18765)
        self.assertEqual(stored["urls"], ["http://192.168.1.9:18765"])
        self.assertNotIn("token", stored)
        self.assertEqual(bridge_server.read_pid(self.config), os.getpid())

        bridge_server.clear_runtime(self.config)
        self.assertFalse(os.path.exists(self.config.runtime_path))
        self.assertFalse(os.path.exists(self.config.pid_path))

    def test_read_pid_falls_back_to_runtime_json(self):
        with open(self.config.runtime_path, "w", encoding="utf-8") as stream:
            json.dump({"pid": 4242}, stream)
        self.assertEqual(bridge_server.read_pid(self.config), 4242)

    def test_read_pid_missing(self):
        self.assertIsNone(bridge_server.read_pid(self.config))

    def test_pid_alive_self(self):
        self.assertTrue(bridge_server.pid_alive(os.getpid()))
        self.assertFalse(bridge_server.pid_alive(0))
        self.assertFalse(bridge_server.pid_alive(None))

    def test_pid_alive_impossible_pid(self):
        self.assertFalse(bridge_server.pid_alive(999999))

    def test_looks_like_ours_rejects_foreign_process(self):
        # 当前进程活着，但既不是桥接器、端口也没服务
        self.assertFalse(bridge_server._looks_like_ours(os.getpid(), self.config, {"port": 1}))

    def test_resolve_urls_loopback(self):
        self.assertEqual(bridge_server.resolve_urls(self.config, "127.0.0.1", 8767), ["http://127.0.0.1:8767"])

    def test_resolve_urls_explicit_host(self):
        self.assertEqual(bridge_server.resolve_urls(self.config, "192.168.1.5", 9000), ["http://192.168.1.5:9000"])

    def test_resolve_urls_wildcard(self):
        urls = bridge_server.resolve_urls(self.config, "0.0.0.0", 8767)
        self.assertTrue(urls)
        self.assertTrue(all(url.startswith("http://") and url.endswith(":8767") for url in urls))


class TestParserDefaults(unittest.TestCase):
    def test_parser_flags(self):
        parser = bridge_server.build_parser()
        args = parser.parse_args(["--port", "9000", "--no-discovery", "--host", "127.0.0.1"])
        self.assertEqual(args.port, 9000)
        self.assertTrue(args.no_discovery)
        self.assertEqual(args.host, "127.0.0.1")
        overrides = bridge_server.config_overrides(args)
        self.assertEqual(overrides["port"], 9000)
        self.assertEqual(overrides["bind_host"], "127.0.0.1")
        self.assertFalse(overrides["discovery_enabled"])

    def test_quiet_and_feature_flags(self):
        parser = bridge_server.build_parser()
        args = parser.parse_args(["--quiet", "--allow-public", "--no-fs", "--no-sessions", "--no-dashboard"])
        overrides = bridge_server.config_overrides(args)
        self.assertTrue(overrides["allow_public"])
        self.assertFalse(overrides["fs_enabled"])
        self.assertFalse(overrides["sessions_enabled"])
        self.assertFalse(overrides["dashboard_enabled"])
        self.assertFalse(overrides["console_requests"])
        self.assertFalse(overrides["console_commands"])

    def test_allow_clients_override(self):
        parser = bridge_server.build_parser()
        args = parser.parse_args(["--allow-clients", "192.168.1.0/24, 10.0.0.5"])
        overrides = bridge_server.config_overrides(args)
        self.assertEqual(overrides["allowed_clients"], ["192.168.1.0/24", "10.0.0.5"])

    def test_allow_any_override(self):
        parser = bridge_server.build_parser()
        args = parser.parse_args(["--allow-any"])
        overrides = bridge_server.config_overrides(args)
        self.assertEqual(overrides["allowed_clients"], ["*"])

    def test_no_daemon_or_token_flags(self):
        parser = bridge_server.build_parser()
        names = {action.dest for action in parser._actions}
        self.assertNotIn("daemon", names)
        self.assertNotIn("stop", names)
        self.assertNotIn("token", names)
        self.assertNotIn("show_token", names)
        self.assertNotIn("auth_required", names)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--daemon"])


class TestAccessDescription(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="cnbridge-access-")
        self.path = os.path.join(self.tmpdir, "config.json")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_default_is_unrestricted(self):
        config = Config.load(self.path, env={})
        self.assertEqual(config.allowed_clients, ["*"])
        self.assertIn("不限制", bridge_server.describe_access(config))

    def test_whitelist_description(self):
        config = Config.load(self.path, env={}, overrides={"allowed_clients": ["192.168.1.0/24"]})
        self.assertEqual(bridge_server.describe_access(config), "白名单：192.168.1.0/24")

    def test_lan_only_description(self):
        config = Config.load(self.path, env={}, overrides={"allowed_clients": []})
        self.assertIn("仅内网", bridge_server.describe_access(config))


if __name__ == "__main__":
    unittest.main()
