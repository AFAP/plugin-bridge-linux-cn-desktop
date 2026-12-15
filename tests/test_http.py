# -*- coding: utf-8 -*-
"""HTTP 接口集成测试：路由、无鉴权访问、执行、SSE、文件、窗口流水、错误处理。"""

import contextlib
import io
import json
import os
import sys
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote

from tests.support import ServerHarness, python_command

IS_WINDOWS = os.name == "nt"


def parse_sse(text):
    """把 SSE 文本解析成 ``[(event, data_dict)]``。"""
    events = []
    for block in text.split("\n\n"):
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                raw = line[len("data:"):].strip()
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = raw
        if name:
            events.append((name, data))
    return events


class HttpBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = ServerHarness()

    @classmethod
    def tearDownClass(cls):
        cls.harness.stop()

    def setUp(self):
        self.h = self.harness


class TestBasics(HttpBase):
    def test_health(self):
        status, body = self.h.get("/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service"], "cn-desktop-bridge")
        self.assertNotIn("auth_required", body)

    def test_head_health_has_no_body(self):
        status, payload, headers = self.h.request("HEAD", "/health", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload, b"")
        self.assertIn("Content-Length", headers)

    def test_dashboard_html(self):
        status, payload, headers = self.h.get("/", raw=True)
        self.assertEqual(status, 200)
        text = payload.decode("utf-8")
        self.assertIn("国产桌面 AI 桥接器", text)
        self.assertIn("/probe", text)
        self.assertNotIn("访问令牌", text)
        self.assertEqual(headers.get("Content-Type"), "text/html; charset=utf-8")

    def test_favicon(self):
        status, payload, _ = self.h.get("/favicon.ico", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", payload)

    def test_unknown_endpoint_returns_json_404(self):
        status, body = self.h.get("/nope")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "endpoint_not_found")
        self.assertTrue(body["request_id"])

    def test_method_not_allowed(self):
        status, body = self.h.delete("/health")
        self.assertEqual(status, 405)
        self.assertEqual(body["error"]["code"], "method_not_allowed")

    def test_api_v1_alias(self):
        status, body = self.h.get("/api/v1/info")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_help_lists_endpoints(self):
        status, body = self.h.get("/help")
        self.assertEqual(status, 200)
        paths = {(item["method"], item["path"]) for item in body["endpoints"]}
        self.assertIn(("POST", "/exec"), paths)
        self.assertIn(("GET", "/probe"), paths)
        self.assertIn(("POST", "/sessions"), paths)
        self.assertEqual(body["auth"], "无（默认不限制来源，可用 allowed_clients 收紧）")

    def test_options_without_cors_is_forbidden(self):
        status, body = self.h.request("OPTIONS", "/exec")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "cors_denied")


class TestNoAuth(HttpBase):
    """服务**不做鉴权**：任何内网来源直接可用，令牌头被忽略。"""

    def test_info_without_any_header(self):
        status, body = self.h.get("/info")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertNotIn("auth_required", body)

    def test_authorization_header_is_ignored(self):
        status, body = self.h.get("/info", headers={"Authorization": "Bearer whatever"})
        self.assertEqual(status, 200)

    def test_exec_without_token(self):
        status, body = self.h.post("/exec", {"command": "echo no-auth", "timeout": 10})
        self.assertEqual(status, 200)
        self.assertEqual(body["exit_code"], 0)

    def test_public_interface_has_no_auth_error_path(self):
        # 曾经会返回 401 的场景现在必须直接成功
        status, body = self.h.get("/info")
        self.assertNotEqual(status, 401)
        self.assertNotIn("unauthorized", json.dumps(body))


class TestExec(HttpBase):
    def test_echo(self):
        status, body = self.h.exec("echo hello-cn-bridge")
        self.assertEqual(status, 200)
        self.assertEqual(body["exit_code"], 0)
        self.assertIn("hello-cn-bridge", body["stdout"])
        self.assertEqual(body["stopped_reason"], "completed")
        self.assertFalse(body["truncated"])

    def test_nonzero_exit_code(self):
        status, body = self.h.exec(python_command("import sys; sys.exit(7)"))
        self.assertEqual(status, 200)
        self.assertEqual(body["exit_code"], 7)

    def test_stderr_captured(self):
        status, body = self.h.exec(python_command("import sys; sys.stderr.write('boom-detail')"))
        self.assertEqual(status, 200)
        self.assertIn("boom-detail", body["stderr"])

    def test_missing_command(self):
        status, body = self.h.post("/exec", {"timeout": 5})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "missing_command")

    def test_invalid_json(self):
        status, body = self.h.post(
            "/exec", "not-json", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "invalid_json")

    def test_bad_cwd(self):
        status, body = self.h.exec("echo x", cwd=os.path.join(self.h.tmpdir, "nope"))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "cwd_not_found")

    def test_stdin(self):
        command = python_command("import sys; sys.stdout.write(sys.stdin.read().upper())")
        status, body = self.h.exec(command, stdin="abc")
        self.assertEqual(status, 200)
        self.assertIn("ABC", body["stdout"])

    def test_env_override(self):
        command = python_command("import os; print(os.environ.get('CNB_TEST_ENV',''))")
        status, body = self.h.exec(command, env={"CNB_TEST_ENV": "value-42"})
        self.assertEqual(status, 200)
        self.assertIn("value-42", body["stdout"])

    @unittest.skipIf(IS_WINDOWS, "Windows 上受权限限制无法可靠杀进程树；该行为在 Linux 上验证")
    def test_timeout_kills_process(self):
        command = python_command("import time; time.sleep(20)")
        status, body = self.h.exec(command, timeout=1)
        self.assertEqual(status, 200)
        self.assertTrue(body["timed_out"])
        self.assertEqual(body["stopped_reason"], "timeout")
        self.assertEqual(body["exit_code"], -1)
        self.assertLess(body["duration_ms"], 10000)

    def test_output_encoding_cn(self):
        command = python_command(u"print(u'\u4f60\u597d\uff0c\u4e2d\u6587')")
        status, body = self.h.exec(command)
        self.assertIn(u"你好", body["stdout"])

    def test_batch(self):
        payload = {
            "commands": [
                {"name": "a", "command": "echo one"},
                {"name": "b", "command": "echo two"},
                {"name": "c", "command": ""},
            ]
        }
        status, body = self.h.post("/batch", payload)
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 3)
        self.assertTrue(body["results"][0]["ok"])
        self.assertIn("one", body["results"][0]["stdout"])
        self.assertFalse(body["results"][2]["ok"])

    def test_exec_disabled(self):
        harness = ServerHarness(overrides={"exec_enabled": False})
        try:
            status, body = harness.post("/exec", {"command": "echo x"})
            self.assertEqual(status, 503)
            self.assertEqual(body["error"]["code"], "exec_disabled")
        finally:
            harness.stop()

    def test_denylist(self):
        harness = ServerHarness(overrides={"command_denylist": ["rm\\s+-rf"]})
        try:
            status, body = harness.post("/exec", {"command": "rm -rf /tmp/x"})
            self.assertEqual(status, 403)
            self.assertEqual(body["error"]["code"], "command_denied")
        finally:
            harness.stop()


class TestStream(HttpBase):
    def _stream(self, path):
        url = self.h.base + path
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read().decode("utf-8", "replace")

    def test_stream_events(self):
        text = self._stream("/stream?command=echo%20stream-hello")
        events = parse_sse(text)
        names = [name for name, _ in events]
        self.assertEqual(names[0], "start")
        self.assertIn("stdout", names)
        self.assertIn("exit", names)
        self.assertEqual(names[-1], "end")
        stdout = "".join(data.get("data", "") for name, data in events if name == "stdout")
        self.assertIn("stream-hello", stdout)
        exit_payload = dict(events)["exit"]
        self.assertEqual(exit_payload["exit_code"], 0)

    def test_stream_post(self):
        url = self.h.base + "/stream"
        request = urllib.request.Request(
            url,
            data=json.dumps({"command": "echo post-stream"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            events = parse_sse(response.read().decode("utf-8", "replace"))
        stdout = "".join(data.get("data", "") for name, data in events if name == "stdout")
        self.assertIn("post-stream", stdout)

    def test_stream_error_reported(self):
        text = self._stream("/stream?command=echo%20x&timeout=1")
        events = parse_sse(text)
        self.assertEqual(events[-1][0], "end")

    def test_stream_releases_concurrency_slot(self):
        """并发上限为 1 时连续流式执行多条，不能因为没释放信号量而卡死。"""
        harness = ServerHarness(overrides={"max_concurrent_commands": 1})
        try:
            for index in range(3):
                request = urllib.request.Request(
                    harness.base + "/stream?command=echo%20run{0}".format(index)
                )
                with urllib.request.urlopen(request, timeout=30) as response:
                    events = parse_sse(response.read().decode("utf-8", "replace"))
                self.assertIn("exit", [name for name, _ in events], "第 {0} 次流式执行没有退出事件".format(index))
        finally:
            harness.stop()


class TestFileSystem(HttpBase):
    def test_put_get_roundtrip(self):
        target = os.path.join(self.h.workspace, "hello.txt")
        status, body = self.h.put("/fs/put?path=" + quote(target), b"hello file \xe4\xbd\xa0\xe5\xa5\xbd")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["bytes"], len(b"hello file \xe4\xbd\xa0\xe5\xa5\xbd"))
        status, payload, _ = self.h.get("/fs/get?path=" + quote(target), raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload.decode("utf-8"), u"hello file 你好")
        self.assertTrue(os.path.exists(target))

    def test_list_and_stat(self):
        target = os.path.join(self.h.workspace, "listdir")
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, "a.txt"), "w", encoding="utf-8") as stream:
            stream.write("abc")
        status, body = self.h.get("/fs/list?path=" + quote(target))
        self.assertEqual(status, 200)
        names = [item["name"] for item in body["entries"]]
        self.assertIn("a.txt", names)
        status, body = self.h.get("/fs/stat?path=" + quote(target))
        self.assertEqual(status, 200)
        self.assertEqual(body["type"], "dir")

    def test_mkdir_and_rm(self):
        target = os.path.join(self.h.workspace, "newdir", "deep")
        status, body = self.h.post("/fs/mkdir", {"path": target, "parents": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(os.path.isdir(target))
        status, body = self.h.post("/fs/rm", {"path": os.path.join(self.h.workspace, "newdir"), "recursive": True})
        self.assertEqual(status, 200)
        self.assertFalse(os.path.exists(os.path.join(self.h.workspace, "newdir")))

    def test_path_traversal_denied(self):
        outside = "C:\\Windows\\win.ini" if IS_WINDOWS else "/etc/passwd"
        status, body = self.h.get("/fs/stat?path=" + quote(outside))
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "path_not_allowed")

    def test_dotdot_escape_denied(self):
        escape = os.path.join(self.h.workspace, "..", "..", "..", "..", "etc", "passwd")
        status, body = self.h.get("/fs/stat?path=" + quote(escape))
        self.assertEqual(status, 403)

    def test_oversized_upload(self):
        harness = ServerHarness(overrides={"fs_max_upload_bytes": 1024})
        try:
            target = os.path.join(harness.workspace, "big.bin")
            status, body = harness.put("/fs/put?path=" + quote(target), b"x" * 4096)
            self.assertEqual(status, 413, body)
            self.assertEqual(body["error"]["code"], "upload_too_large")
        finally:
            harness.stop()


class TestSessions(HttpBase):
    def test_list_sessions(self):
        status, body = self.h.get("/sessions")
        self.assertEqual(status, 200)
        self.assertIsInstance(body["sessions"], list)

    @unittest.skipIf(not sys.platform.startswith("linux"), "PTY 只在 Linux 上可用")
    def test_create_and_read_session(self):
        status, body = self.h.post("/sessions", {"shell": "sh", "cols": 100, "rows": 30})
        self.assertEqual(status, 200, body)
        session_id = body.get("id")
        self.assertTrue(session_id, body)
        try:
            write_status, write_body = self.h.post(
                "/sessions/{0}/write".format(session_id), {"data": "echo session-hello\n"}
            )
            self.assertEqual(write_status, 200, write_body)
            time.sleep(0.8)
            status, read = self.h.get("/sessions/{0}/read?cursor=0".format(session_id))
            listing = self.h.get("/sessions")[1]
            self.assertEqual(status, 200, {"id": session_id, "read": read, "sessions": listing})
            self.assertIn("session-hello", read["data"])
        finally:
            self.h.delete("/sessions/{0}".format(session_id))

    def test_unknown_session(self):
        status, body = self.h.get("/sessions/doesnotexist")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "session_not_found")

    def test_path_params_reach_the_handler(self):
        """路由里的 {id} 必须真的传进 handler（历史 bug：ctx.params 从未赋值）。"""
        status, body = self.h.get("/sessions/abc123/read")
        self.assertEqual(status, 404)
        self.assertIn("abc123", body["error"]["message"])
        status, body = self.h.post("/sessions/abc123/write", {"data": "x"})
        self.assertEqual(status, 404)
        self.assertIn("abc123", body["error"]["message"])
        status, body = self.h.delete("/sessions/abc123")
        self.assertEqual(status, 404)
        self.assertIn("abc123", body["error"]["message"])


class TestPlatformSpecific(HttpBase):
    @unittest.skipIf(not IS_WINDOWS, "在 Linux 上探测是可用功能")
    def test_probe_unsupported_on_windows(self):
        status, body = self.h.get("/probe")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "unsupported_platform")

    @unittest.skipUnless(IS_WINDOWS is False and sys.platform.startswith("linux"), "需要 Linux 目标环境")
    def test_probe_on_linux(self):
        status, body = self.h.get("/probe")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["system"]["os"]["family"] in ("debian", "rpm", "unknown", "suse", "arch"))
        self.assertIn("notes", body)

    def test_cheatsheet_failure_shape(self):
        status, body = self.h.get("/cheatsheet")
        self.assertIn(status, (200, 503))
        if status == 503:
            self.assertEqual(body["error"]["code"], "unsupported_platform")


class TestAudit(HttpBase):
    def test_audit_tail(self):
        self.h.exec("echo audit-me")
        status, body = self.h.get("/audit/tail?lines=20")
        self.assertEqual(status, 200)
        self.assertTrue(any("audit-me" in line for line in body["lines"]))


class TestWindowLog(unittest.TestCase):
    """窗口流水：服务端必须把每个请求、命令正文和执行结果打到控制台。"""

    def test_request_is_printed(self):
        harness = ServerHarness(overrides={"console_requests": True, "console_commands": True})
        try:
            buffer = io.StringIO()
            # 响应先返回、流水在服务端 finally 里打印，因此要保持在重定向里等一会儿
            with contextlib.redirect_stdout(buffer):
                harness.exec("echo window-log-check")
                deadline = time.time() + 3
                while time.time() < deadline:
                    if "window-log-check" in buffer.getvalue() and "退出码" in buffer.getvalue():
                        break
                    time.sleep(0.05)
            text = buffer.getvalue()
            self.assertIn("/exec", text)
            self.assertIn("命令: echo window-log-check", text)
            self.assertIn("退出码 0", text)
            self.assertIn("window-log-check", text)
            self.assertRegex(text, r"\d{2}:\d{2}:\d{2}")
        finally:
            harness.stop()

    def test_non_exec_request_is_printed(self):
        harness = ServerHarness(overrides={"console_requests": True, "console_commands": True})
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                harness.get("/help")
                deadline = time.time() + 3
                while time.time() < deadline and "/help" not in buffer.getvalue():
                    time.sleep(0.05)
            text = buffer.getvalue()
            self.assertIn("/help", text)
            self.assertIn("200", text)
        finally:
            harness.stop()

    def test_quiet_suppresses_request_lines(self):
        harness = ServerHarness(overrides={"console_requests": False})
        try:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                harness.get("/health")
                time.sleep(0.2)
            self.assertNotIn("/health", buffer.getvalue())
        finally:
            harness.stop()


class TestRateLimit(unittest.TestCase):
    def test_rate_limit_blocks(self):
        harness = ServerHarness(overrides={"rate_limit_per_minute": 5})
        try:
            statuses = [harness.get("/health")[0] for _ in range(8)]
            self.assertIn(429, statuses)
        finally:
            harness.stop()


if __name__ == "__main__":
    unittest.main()
