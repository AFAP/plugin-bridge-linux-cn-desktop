# -*- coding: utf-8 -*-
"""控制台流水：请求行的格式、安静模式、预览截断。

窗口就是这个产品的界面，所以这些格式化逻辑值得单独测。
"""

import contextlib
import io
import unittest

from bridge import console


def capture(func, *args, **kwargs):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        func(*args, **kwargs)
    return buffer.getvalue()


class TestAccessLine(unittest.TestCase):
    def setUp(self):
        console.set_quiet(False)

    def tearDown(self):
        console.set_quiet(False)

    def test_basic_line(self):
        text = capture(console.access, "192.168.1.35", "GET", "/health", 200, 12.4)
        self.assertRegex(text, r"\d{2}:\d{2}:\d{2}")
        self.assertIn("#", text)
        self.assertIn("192.168.1.35", text)
        self.assertIn("GET", text)
        self.assertIn("/health", text)
        self.assertIn("200", text)
        self.assertIn("12ms", text)

    def test_summary_and_detail(self):
        text = capture(
            console.access,
            "10.0.0.5", "POST", "/exec", 200, 63,
            summary="命令: uname -a",
            detail="退出码 0 · 63ms · completed",
        )
        self.assertIn("命令: uname -a", text)
        self.assertIn("退出码 0", text)

    def test_preview_lines(self):
        text = capture(
            console.access,
            "10.0.0.5", "POST", "/exec", 0, 10,
            preview="line1\nline2\nline3", preview_lines=2,
        )
        self.assertIn("line1", text)
        self.assertIn("line2", text)
        self.assertNotIn("line3", text)
        self.assertIn("预览只显示前 2 行", text)

    def test_preview_char_limit(self):
        text = capture(
            console.access,
            "10.0.0.5", "POST", "/exec", 0, 10,
            preview="x" * 100, preview_chars=20, preview_lines=10,
        )
        self.assertIn("预览已截断", text)

    def test_quiet_suppresses_error_lines_too(self):
        console.set_quiet(True)
        text = capture(console.access, "10.0.0.5", "POST", "/exec", 500, 5, detail="错误: internal_error")
        self.assertEqual(text, "")

    def test_quiet_suppresses_normal_lines(self):
        console.set_quiet(True)
        text = capture(console.access, "10.0.0.5", "GET", "/info", 200, 5)
        self.assertEqual(text, "")

    def test_duration_formatting(self):
        text = capture(console.access, "1.2.3.4", "GET", "/probe", 200, 1234)
        self.assertIn("1.2s", text)

    def test_cjk_padding_stays_aligned(self):
        text = capture(console.access, "1.2.3.4", "GET", "/fs/list", 200, 5)
        # 路径列至少留出固定宽度，后续列不会因为中文而错位
        self.assertRegex(text, r"GET\s+/fs/list\s+200")


class TestNote(unittest.TestCase):
    def test_note_kinds(self):
        self.assertIn("✓", capture(console.note, "ok", "ok"))
        self.assertIn("!", capture(console.note, "warn", "warn"))
        self.assertIn("✗", capture(console.note, "error", "error"))


class TestBanner(unittest.TestCase):
    def test_banner_contains_labels(self):
        text = capture(
            console.banner,
            "标题",
            [("监听", "http://0.0.0.0:8767"), ("鉴权", "无")],
            footer=["提示"],
        )
        self.assertIn("监听", text)
        self.assertIn("http://0.0.0.0:8767", text)
        self.assertIn("提示", text)


if __name__ == "__main__":
    unittest.main()
