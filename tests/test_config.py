# -*- coding: utf-8 -*-
"""配置：默认值、覆盖优先级、校验、控制台选项。"""

import json
import os
import shutil
import stat
import tempfile
import unittest

from bridge.config import Config, DEFAULT_CONFIG, default_config_path


class ConfigTestBase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="cnbridge-cfg-")
        self.path = os.path.join(self.tmpdir, "config.json")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def write_config(self, payload):
        with open(self.path, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        return self.path


class TestDefaults(ConfigTestBase):
    def test_default_port_and_bind(self):
        config = Config.load(self.path, env={})
        self.assertEqual(config.port, 8767)
        self.assertEqual(config.bind_host, "0.0.0.0")
        # 默认不限制来源 IP；需要时可用白名单收紧
        self.assertEqual(config.allowed_clients, ["*"])
        self.assertTrue(config.exec_enabled)
        self.assertIn("~", config.fs_roots)
        self.assertEqual(DEFAULT_CONFIG["max_timeout"], 600)

    def test_no_auth_keys(self):
        config = Config.load(self.path, env={})
        self.assertNotIn("auth_required", config.data)
        self.assertNotIn("token", config.data)

    def test_console_defaults(self):
        config = Config.load(self.path, env={})
        self.assertTrue(config.console_requests)
        self.assertTrue(config.console_commands)
        self.assertEqual(config.console_output_preview_lines, 6)
        self.assertGreater(config.console_output_preview_chars, 0)

    def test_missing_file_is_ok(self):
        config = Config.load(os.path.join(self.tmpdir, "nope.json"), env={})
        self.assertEqual(config.port, 8767)

    def test_invalid_json_raises(self):
        with open(self.path, "w", encoding="utf-8") as stream:
            stream.write("{oops")
        with self.assertRaises(ValueError):
            Config.load(self.path, env={})

    def test_unknown_keys_are_kept(self):
        self.write_config({"future_option": True})
        config = Config.load(self.path, env={})
        self.assertTrue(config.get("future_option"))

    def test_default_config_path_uses_xdg(self):
        old = os.environ.get("XDG_CONFIG_HOME")
        try:
            os.environ["XDG_CONFIG_HOME"] = self.tmpdir
            self.assertTrue(default_config_path().startswith(self.tmpdir))
        finally:
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old


class TestOverrides(ConfigTestBase):
    def test_file_overrides_defaults(self):
        self.write_config({"port": 9000, "name": "lab-01", "default_timeout": 12})
        config = Config.load(self.path, env={})
        self.assertEqual(config.port, 9000)
        self.assertEqual(config.display_name, "lab-01")
        self.assertEqual(config.default_timeout, 12)

    def test_env_overrides_file(self):
        self.write_config({"port": 9000, "log_level": "ERROR"})
        config = Config.load(self.path, env={"CN_BRIDGE_PORT": "9100", "CN_BRIDGE_LOG_LEVEL": "DEBUG"})
        self.assertEqual(config.port, 9100)
        self.assertEqual(config.log_level, "DEBUG")

    def test_explicit_overrides_win(self):
        self.write_config({"port": 9000})
        config = Config.load(
            self.path, env={"CN_BRIDGE_PORT": "9100"}, overrides={"port": 9200, "bind_host": "127.0.0.1"}
        )
        self.assertEqual(config.port, 9200)
        self.assertEqual(config.bind_host, "127.0.0.1")

    def test_boolean_env_is_coerced(self):
        config = Config.load(self.path, env={"CN_BRIDGE_DISCOVERY": "0", "CN_BRIDGE_DASHBOARD": "false"})
        self.assertFalse(config.discovery_enabled)
        self.assertFalse(config.dashboard_enabled)

    def test_console_requests_can_be_disabled(self):
        config = Config.load(self.path, env={"CN_BRIDGE_CONSOLE_REQUESTS": "0"})
        self.assertFalse(config.console_requests)

    def test_fs_roots_from_env_string(self):
        config = Config.load(self.path, env={"CN_BRIDGE_FS_ROOTS": "~,/tmp"})
        self.assertEqual(config.fs_roots, ["~", "/tmp"])


class TestValidation(ConfigTestBase):
    def test_port_clamped(self):
        self.write_config({"port": 70000})
        self.assertEqual(Config.load(self.path, env={}).port, 65535)
        self.write_config({"port": -5})
        self.assertEqual(Config.load(self.path, env={}).port, 1)

    def test_max_timeout_not_below_default(self):
        self.write_config({"default_timeout": 60, "max_timeout": 10})
        config = Config.load(self.path, env={})
        self.assertGreaterEqual(config.max_timeout, config.default_timeout)

    def test_log_level_normalized(self):
        self.write_config({"log_level": "debug"})
        self.assertEqual(Config.load(self.path, env={}).log_level, "DEBUG")
        self.write_config({"log_level": "LOUD"})
        self.assertEqual(Config.load(self.path, env={}).log_level, "INFO")

    def test_shell_normalized(self):
        self.write_config({"shell": "BASH"})
        self.assertEqual(Config.load(self.path, env={}).shell, "bash")
        self.write_config({"shell": "fish"})
        self.assertEqual(Config.load(self.path, env={}).shell, "auto")

    def test_invalid_denylist_regex_dropped(self):
        self.write_config({"command_denylist": ["ok-pattern", "[unclosed"]})
        config = Config.load(self.path, env={})
        self.assertEqual(config.command_denylist, ["ok-pattern"])
        self.assertTrue(config.warnings)

    def test_allowed_clients_string(self):
        self.write_config({"allowed_clients": "192.168.1.0/24, 10.0.0.5"})
        self.assertEqual(Config.load(self.path, env={}).allowed_clients, ["192.168.1.0/24", "10.0.0.5"])

    def test_preview_limits_clamped(self):
        self.write_config({"console_output_preview_lines": 999, "console_output_preview_chars": -5})
        config = Config.load(self.path, env={})
        self.assertLessEqual(config.console_output_preview_lines, 100)
        self.assertGreaterEqual(config.console_output_preview_chars, 0)

    def test_summary_contains_limits(self):
        config = Config.load(self.path, env={})
        summary = config.summary()
        self.assertIn("limits", summary)
        self.assertEqual(summary["name"], config.display_name)
        self.assertNotIn("token", summary)


class TestPersistence(ConfigTestBase):
    def test_save_and_reload(self):
        config = Config.load(self.path, env={})
        config.set("port", 8899)
        config.set("name", "lab-02")
        config.save()
        self.assertTrue(os.path.exists(self.path))
        again = Config.load(self.path, env={})
        self.assertEqual(again.port, 8899)
        self.assertEqual(again.display_name, "lab-02")

    def test_config_file_permissions(self):
        if os.name != "posix":
            self.skipTest("仅 POSIX 校验权限位")
        config = Config.load(self.path, env={})
        config.save()
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_to_dict_includes_console_options(self):
        config = Config.load(self.path, env={})
        payload = config.to_dict()
        self.assertIn("console_requests", payload)
        self.assertIn("console_commands", payload)


if __name__ == "__main__":
    unittest.main()
