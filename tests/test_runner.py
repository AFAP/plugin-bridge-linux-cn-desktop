# -*- coding: utf-8 -*-
"""命令执行引擎：退出码、超时、截断、解码、shell 选择。"""

import os
import sys
import unittest

from bridge.errors import ApiError
from bridge.runner import (
    build_env,
    decode_output,
    resolve_cwd,
    resolve_shell,
    run_command,
    which,
)
from tests.support import python_command

IS_WINDOWS = os.name == "nt"


class TestShell(unittest.TestCase):
    def test_auto_prefers_available_shell(self):
        spec = resolve_shell("auto")
        self.assertTrue(spec.argv_prefix)
        if not IS_WINDOWS:
            self.assertIn(spec.name, ("bash", "zsh", "dash", "sh"))
            self.assertTrue(os.path.exists(spec.argv_prefix[0]))

    def test_login_shell_flag(self):
        if IS_WINDOWS:
            self.skipTest("登录 shell 仅 POSIX")
        spec = resolve_shell("sh", login=True)
        self.assertIn("-l", spec.argv_prefix)
        self.assertIn("-c", spec.argv_prefix)

    def test_unknown_shell_falls_back(self):
        spec = resolve_shell("fish")
        self.assertTrue(spec.argv_prefix)

    def test_label(self):
        if IS_WINDOWS:
            self.skipTest("Windows 上没有 POSIX shell")
        self.assertTrue(resolve_shell("sh").label.startswith("sh"))


class TestCwd(unittest.TestCase):
    def test_default_is_home(self):
        self.assertEqual(resolve_cwd(None), os.path.realpath(os.path.expanduser("~")))

    def test_expand_tilde(self):
        self.assertEqual(resolve_cwd("~"), os.path.realpath(os.path.expanduser("~")))

    def test_missing_dir(self):
        with self.assertRaises(ApiError) as ctx:
            resolve_cwd(os.path.join(os.path.expanduser("~"), "definitely-not-here-xyz"))
        self.assertEqual(ctx.exception.code, "cwd_not_found")

    def test_file_is_not_dir(self):
        if IS_WINDOWS:
            self.skipTest("Windows 上跳过")
        with self.assertRaises(ApiError):
            resolve_cwd("/etc/hostname")


class TestEnv(unittest.TestCase):
    def test_bridge_flags(self):
        env = build_env()
        self.assertEqual(env["CN_BRIDGE"], "1")
        self.assertEqual(env["TERM"], "dumb")

    def test_override(self):
        env = build_env({"FOO": "bar"})
        self.assertEqual(env["FOO"], "bar")

    def test_nul_rejected(self):
        with self.assertRaises(ApiError):
            build_env({"X": "a\x00b"})


class TestDecode(unittest.TestCase):
    def test_utf8(self):
        text, encoding = decode_output(u"中文输出".encode("utf-8"))
        self.assertEqual(text, u"中文输出")
        self.assertEqual(encoding, "utf-8")

    def test_gb18030_fallback(self):
        text, encoding = decode_output(u"中文输出".encode("gb18030"))
        self.assertEqual(text, u"中文输出")
        self.assertEqual(encoding, "gb18030")

    def test_explicit_encoding(self):
        text, encoding = decode_output("abc".encode("ascii"), "ascii")
        self.assertEqual((text, encoding), ("abc", "ascii"))

    def test_empty(self):
        self.assertEqual(decode_output(b""), ("", "utf-8"))


class TestExecution(unittest.TestCase):
    def test_echo_and_exit_zero(self):
        result = run_command("echo hi-runner", timeout=15)
        self.assertEqual(result.exit_code, 0)
        self.assertIn("hi-runner", result.stdout)
        self.assertEqual(result.stopped_reason, "completed")
        self.assertFalse(result.truncated)

    def test_nonzero_exit(self):
        result = run_command(python_command("raise SystemExit(5)"), timeout=15)
        self.assertEqual(result.exit_code, 5)

    def test_stderr_separated(self):
        if IS_WINDOWS:
            self.skipTest("Windows cmd 的 stderr 合并行为不同")
        result = run_command("echo out; echo err 1>&2", timeout=15)
        self.assertEqual(result.stdout.strip(), "out")
        self.assertEqual(result.stderr.strip(), "err")

    def test_stdin(self):
        command = python_command("import sys; sys.stdout.write(sys.stdin.read().upper())")
        result = run_command(command, timeout=15, stdin_data="abc")
        self.assertIn("ABC", result.stdout)

    def test_env_injection(self):
        command = python_command("import os; print(os.environ.get('RUNNER_TEST',''))")
        result = run_command(command, timeout=15, env={"RUNNER_TEST": "zzz"})
        self.assertIn("zzz", result.stdout)

    def test_truncation(self):
        command = python_command("print('x' * 200000)")
        result = run_command(command, timeout=30, max_output_bytes=4096)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.stdout), 4096)
        self.assertEqual(result.stdout_bytes, 200000 + (2 if IS_WINDOWS else 1))

    def test_empty_command(self):
        with self.assertRaises(ApiError) as ctx:
            run_command("   ")
        self.assertEqual(ctx.exception.code, "empty_command")

    def test_too_long(self):
        with self.assertRaises(ApiError) as ctx:
            run_command("echo " + "a" * 70000)
        self.assertEqual(ctx.exception.code, "command_too_long")

    def test_guard_denied(self):
        class DummyGuard(object):
            def check(self, command):
                return "blocked"

        with self.assertRaises(ApiError) as ctx:
            run_command("echo x", guard=DummyGuard())
        self.assertEqual(ctx.exception.code, "command_denied")
        self.assertEqual(ctx.exception.status, 403)

    @unittest.skipIf(IS_WINDOWS, "Windows 沙箱禁止杀进程树；Linux 上验证")
    def test_timeout(self):
        result = run_command("sleep 10", timeout=1)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.stopped_reason, "timeout")
        self.assertEqual(result.exit_code, -1)

    def test_callback_stream(self):
        chunks = []
        result = run_command("echo callbacks", timeout=15, on_stdout=lambda chunk: chunks.append(chunk))
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(b"".join(chunks).strip())

    def test_stop_event(self):
        import threading

        event = threading.Event()
        event.set()
        result = run_command("echo should-not-matter", timeout=15, stop_event=event)
        self.assertEqual(result.stopped_reason, "client_closed")


class TestWhich(unittest.TestCase):
    def test_python_is_findable(self):
        self.assertIsNotNone(which(os.path.basename(sys.executable)))

    def test_absent(self):
        self.assertIsNone(which("definitely-not-a-real-binary-xyz"))


if __name__ == "__main__":
    unittest.main()
