# -*- coding: utf-8 -*-
"""本机客户端 CLI 集成测试：登记目标、健康检查、执行、文件、错误码。

直接以子进程方式调用 ``skill/cn-desktop-bridge/scripts/bridge.py``，覆盖
真正会被 AI 调用的那条路径。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ServerHarness

CLIENT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "skill",
    "cn-desktop-bridge",
    "scripts",
    "bridge.py",
)


class ClientTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = ServerHarness()

    @classmethod
    def tearDownClass(cls):
        cls.harness.stop()

    def setUp(self):
        self.config_dir = tempfile.mkdtemp(prefix="cnbridge-client-")
        self.env = dict(os.environ)
        self.env["CN_BRIDGE_CLIENT_DIR"] = self.config_dir
        self.env["PYTHONIOENCODING"] = "utf-8"
        for key in ("CN_BRIDGE_BASE", "CN_BRIDGE_TARGETS"):
            self.env.pop(key, None)

    def tearDown(self):
        shutil.rmtree(self.config_dir, ignore_errors=True)

    def run_client(self, *args, **kwargs):
        expect = kwargs.pop("expect", None)
        timeout = kwargs.pop("timeout", 90)
        process = subprocess.run(
            [sys.executable, CLIENT] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
            timeout=timeout,
        )
        if expect is not None:
            self.assertEqual(
                process.returncode,
                expect,
                "退出码 {0}，stdout={1!r} stderr={2!r}".format(
                    process.returncode,
                    process.stdout.decode("utf-8", "replace")[:800],
                    process.stderr.decode("utf-8", "replace")[:800],
                ),
            )
        return process

    def add_target(self, name="lab"):
        return self.run_client("targets", "add", name, self.harness.base, expect=0)


class TestTargets(ClientTestBase):
    def test_add_list_use_remove(self):
        self.add_target("uos1")
        listing = self.run_client("targets", "list", expect=0).stdout.decode("utf-8")
        self.assertIn("uos1", listing)
        self.assertIn("*", listing)  # 第一个目标自动成为默认

        process = self.run_client("targets", "add", "kylin1", self.harness.base, expect=0)
        self.assertIn("已登记", process.stdout.decode("utf-8"))

        self.run_client("targets", "use", "kylin1", expect=0)
        show = self.run_client("targets", "show", expect=0).stdout.decode("utf-8")
        self.assertIn("kylin1", show)

        self.run_client("targets", "remove", "uos1", expect=0)
        listing = self.run_client("targets", "list", expect=0).stdout.decode("utf-8")
        self.assertNotIn("uos1", listing)

    def test_remove_unknown(self):
        self.run_client("targets", "remove", "nope", expect=3)

    def test_config_file_permissions(self):
        if os.name != "posix":
            self.skipTest("仅 POSIX 检查权限")
        self.add_target()
        path = os.path.join(self.config_dir, "targets.json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_no_target_gives_guidance(self):
        process = self.run_client("health", expect=3)
        text = process.stderr.decode("utf-8")
        self.assertIn("targets add", text)
        self.assertIn("discover", text)


class TestCommands(ClientTestBase):
    def setUp(self):
        ClientTestBase.setUp(self)
        self.add_target()

    def test_health(self):
        text = self.run_client("health", expect=0).stdout.decode("utf-8")
        self.assertIn("正常", text)

    def test_selfcheck(self):
        text = self.run_client("selfcheck", expect=0).stdout.decode("utf-8")
        self.assertIn("✓", text)
        self.assertIn("健康检查", text)

    def test_exec_success(self):
        process = self.run_client("exec", "echo client-hello", expect=0)
        self.assertIn("client-hello", process.stdout.decode("utf-8"))

    def test_exec_failure_exit_code(self):
        command = 'python -c "import sys; sys.exit(9)"' if os.name == "nt" else "exit 9"
        process = self.run_client("exec", command, expect=1)
        self.assertIn("exit=9", process.stderr.decode("utf-8"))

    def test_exec_json(self):
        process = self.run_client("exec", "echo json-mode", "--json", expect=0)
        payload = json.loads(process.stdout.decode("utf-8"))
        self.assertEqual(payload["exit_code"], 0)
        self.assertIn("json-mode", payload["stdout"])

    def test_exec_timeout_option(self):
        process = self.run_client("exec", "echo slow", "--timeout", "10", expect=0)
        self.assertIn("slow", process.stdout.decode("utf-8"))

    def test_info(self):
        text = self.run_client("info", expect=0).stdout.decode("utf-8")
        self.assertIn("能力", text)

    def test_raw(self):
        process = self.run_client("raw", "GET", "/health", expect=0)
        payload = json.loads(process.stdout.decode("utf-8"))
        self.assertEqual(payload["status"], "ok")

    def test_works_without_any_token(self):
        """服务不做鉴权：登记时不需要令牌，执行时也不会 401。"""
        self.run_client("targets", "add", "plain", self.harness.base, expect=0)
        self.run_client("exec", "echo x", "--target", "plain", expect=0)

    def test_unreachable(self):
        process = self.run_client(
            "health", "--base", "http://127.0.0.1:9", expect=2, timeout=30
        )
        self.assertIn("连不上", process.stderr.decode("utf-8"))


class TestFileCommands(ClientTestBase):
    def setUp(self):
        ClientTestBase.setUp(self)
        self.add_target()
        self.local_dir = tempfile.mkdtemp(prefix="cnbridge-local-")
        self.local_file = os.path.join(self.local_dir, "payload.txt")
        with open(self.local_file, "w", encoding="utf-8") as stream:
            stream.write("from-local")

    def tearDown(self):
        shutil.rmtree(self.local_dir, ignore_errors=True)
        ClientTestBase.tearDown(self)

    def test_put_get_list_rm(self):
        remote = os.path.join(self.harness.workspace, "up", "payload.txt").replace("\\", "/")
        self.run_client("fs", "put", self.local_file, remote, expect=0)
        listing = self.run_client("fs", "ls", os.path.dirname(remote), expect=0).stdout.decode("utf-8")
        self.assertIn("payload.txt", listing)

        downloaded = os.path.join(self.local_dir, "down.txt")
        self.run_client("fs", "get", remote, downloaded, expect=0)
        with open(downloaded, "r", encoding="utf-8") as stream:
            self.assertEqual(stream.read(), "from-local")

        content = self.run_client("fs", "cat", remote, expect=0).stdout.decode("utf-8")
        self.assertEqual(content, "from-local")

        stat = self.run_client("fs", "stat", remote, expect=0).stdout.decode("utf-8")
        self.assertIn("file", stat)

        self.run_client("fs", "rm", remote, expect=0)
        self.run_client("fs", "ls", os.path.dirname(remote), "--json", expect=0)

    def test_mkdir(self):
        remote = os.path.join(self.harness.workspace, "newdir").replace("\\", "/")
        self.run_client("fs", "mkdir", remote, expect=0)
        self.assertTrue(os.path.isdir(remote))

    def test_put_missing_local(self):
        self.run_client("fs", "put", os.path.join(self.local_dir, "nope.txt"), "/tmp/x", expect=3)


if __name__ == "__main__":
    unittest.main()
