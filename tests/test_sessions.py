# -*- coding: utf-8 -*-
"""会话模块：输出环形缓冲（跨平台可测）+ 会话管理逻辑。

真正的 PTY 只在 Linux 上可用，这里把游标/丢弃/长轮询这些最容易出错的
逻辑全部放在纯 Python 的 ``OutputBuffer`` 上测试。
"""

import unittest

from bridge.errors import ApiError
from bridge.sessions import OutputBuffer, SessionManager, pty_supported
from bridge.util import strip_ansi


class TestOutputBuffer(unittest.TestCase):
    def test_append_and_total(self):
        buffer = OutputBuffer(1024)
        buffer.append(b"abc")
        self.assertEqual(buffer.total, 3)
        data, cursor, dropped, has_more = buffer.read(0, 100)
        self.assertEqual(data, b"abc")
        self.assertEqual(cursor, 3)
        self.assertEqual(dropped, 0)
        self.assertFalse(has_more)

    def test_tail_only_when_cursor_none(self):
        buffer = OutputBuffer(1024)
        buffer.append(b"old")
        data, cursor, _, _ = buffer.read(None, 100)
        self.assertEqual(data, b"")
        self.assertEqual(cursor, 3)
        buffer.append(b"new")
        data, cursor, _, _ = buffer.read(cursor, 100)
        self.assertEqual(data, b"new")

    def test_incremental_reads(self):
        buffer = OutputBuffer(1024)
        buffer.append(b"0123456789")
        data, cursor, _, has_more = buffer.read(0, 4)
        self.assertEqual(data, b"0123")
        self.assertTrue(has_more)
        data, cursor, _, has_more = buffer.read(cursor, 4)
        self.assertEqual(data, b"4567")
        self.assertTrue(has_more)
        data, cursor, _, has_more = buffer.read(cursor, 4)
        self.assertEqual(data, b"89")
        self.assertFalse(has_more)

    def test_ring_overflow_reports_dropped(self):
        buffer = OutputBuffer(4096)
        payload = b"0123456789" * 500  # 5000 字节，超出 4096 的保留上限
        buffer.append(payload)
        self.assertEqual(buffer.start, len(payload) - 4096)
        data, cursor, dropped, _ = buffer.read(0, 8192)
        self.assertEqual(dropped, len(payload) - 4096)
        self.assertEqual(data, payload[-4096:])
        self.assertEqual(cursor, len(payload))

    def test_cursor_beyond_total_clamped(self):
        buffer = OutputBuffer(64)
        buffer.append(b"abc")
        data, cursor, _, _ = buffer.read(999, 10)
        self.assertEqual(data, b"")
        self.assertEqual(cursor, 3)

    def test_wait_returns_on_new_data(self):
        import threading
        import time

        buffer = OutputBuffer(64)
        result = {}

        def reader():
            result["value"] = buffer.read(0, 64, timeout=2.0)

        thread = threading.Thread(target=reader)
        thread.start()
        time.sleep(0.1)
        buffer.append(b"late")
        thread.join(3)
        data, cursor, _, _ = result["value"]
        self.assertEqual(data, b"late")

    def test_wait_timeout(self):
        import time

        buffer = OutputBuffer(64)
        started = time.monotonic()
        data, _, _, _ = buffer.read(0, 64, timeout=0.2)
        self.assertEqual(data, b"")
        self.assertGreaterEqual(time.monotonic() - started, 0.15)

    def test_close_wakes_reader(self):
        import threading

        buffer = OutputBuffer(64)
        result = {}

        def reader():
            result["value"] = buffer.read(0, 64, timeout=5.0)

        thread = threading.Thread(target=reader)
        thread.start()
        buffer.close()
        thread.join(2)
        self.assertIn("value", result)
        self.assertTrue(buffer.closed)


class TestAnsiStrip(unittest.TestCase):
    def test_color_codes(self):
        self.assertEqual(strip_ansi("\x1b[31mred\x1b[0m"), "red")

    def test_osc_sequence(self):
        self.assertEqual(strip_ansi("\x1b]0;title\x07text"), "text")

    def test_carriage_return(self):
        self.assertEqual(strip_ansi("a\r\nb\rc"), "a\nbc")

    def test_plain_text_untouched(self):
        self.assertEqual(strip_ansi("中文 ok"), "中文 ok")


class TestSessionManager(unittest.TestCase):
    def make_config(self, **overrides):
        class Config(object):
            sessions_enabled = True
            session_max = 2
            session_idle_timeout = 60
            session_buffer_bytes = 65536
            shell = "auto"
            login_shell = False

        config = Config()
        for key, value in overrides.items():
            setattr(config, key, value)
        return config

    def test_create_unsupported_without_pty(self):
        if pty_supported():
            self.skipTest("本机支持 PTY，跳过平台降级测试")
        manager = SessionManager(self.make_config(), _NullLogger())
        with self.assertRaises(ApiError) as ctx:
            manager.create()
        self.assertEqual(ctx.exception.code, "pty_unsupported")

    def test_disabled(self):
        if pty_supported():
            self.skipTest("本机支持 PTY")
        manager = SessionManager(self.make_config(sessions_enabled=False), _NullLogger())
        with self.assertRaises(ApiError) as ctx:
            manager.create()
        self.assertIn(ctx.exception.code, ("sessions_disabled", "pty_unsupported"))

    def test_get_unknown(self):
        manager = SessionManager(self.make_config(), _NullLogger())
        with self.assertRaises(ApiError) as ctx:
            manager.get("missing")
        self.assertEqual(ctx.exception.code, "session_not_found")

    def test_reap_closes_idle(self):
        manager = SessionManager(self.make_config(session_idle_timeout=1), _NullLogger())
        fake = _FakeSession("idle", idle_seconds=10)
        active = _FakeSession("active", idle_seconds=0)
        manager._sessions = {"idle": fake, "active": active}
        closed = manager.reap()
        self.assertEqual(closed, ["idle"])
        self.assertTrue(fake.closed)
        self.assertFalse(active.closed)
        self.assertNotIn("idle", manager._sessions)

    def test_close_all(self):
        manager = SessionManager(self.make_config(), _NullLogger())
        first = _FakeSession("a", 0)
        second = _FakeSession("b", 0)
        manager._sessions = {"a": first, "b": second}
        self.assertEqual(manager.close_all(), 2)
        self.assertTrue(first.closed and second.closed)
        self.assertEqual(manager.list(), [])


class _FakeSession(object):
    def __init__(self, session_id, idle_seconds):
        self.id = session_id
        self.last_activity = __import__("time").monotonic() - idle_seconds
        self.closed = False
        self.buffer = type("Buffer", (), {"total": 0})()

    def close(self, grace=0):
        self.closed = True

    def info(self):
        return {"id": self.id, "alive": not self.closed}


class _NullLogger(object):
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass


if __name__ == "__main__":
    unittest.main()
