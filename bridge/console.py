# -*- coding: utf-8 -*-
"""控制台输出：启动信息 + **实时请求流水** + 文件日志。

这个窗口就是产品的界面：谁在什么时候调用了什么、执行结果如何，全部打在这里。
所以默认每收到一个请求就打一行，命令类请求还会带命令正文和输出预览。

窗口关掉 = 服务停止，没有后台模式，也不写守护进程日志。
"""

import itertools
import logging
import logging.handlers
import os
import sys
import threading
import time
import unicodedata

from .util import preview_text

LOGGER_NAME = "cnbridge"
_PRINT_LOCK = threading.RLock()
_SEQ = itertools.count(1)
_QUIET = False

_COLORS = {
    "DEBUG": "\033[38;5;244m",
    "INFO": "\033[36m",
    "WARNING": "\033[33m",
    "ERROR": "\033[31m",
    "CRITICAL": "\033[1;31m",
}
_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_CYAN = "\033[36m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_MAGENTA = "\033[35m"

_RULE_WIDTH = 64


# ---------------------------------------------------------------------------
# 中英文混排宽度
# ---------------------------------------------------------------------------


def display_width(text):
    """按终端显示宽度计算字符串长度（CJK 全角算 2）。"""
    width = 0
    for char in str(text):
        if unicodedata.east_asian_width(char) in ("F", "W"):
            width += 2
        elif unicodedata.combining(char):
            continue
        else:
            width += 1
    return width


def pad(text, width, align="left"):
    """按显示宽度补空格。"""
    text = "" if text is None else str(text)
    gap = max(0, width - display_width(text))
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


# ---------------------------------------------------------------------------
# 日志（写文件；控制台流水不走 logging，避免和格式化输出打架）
# ---------------------------------------------------------------------------


class _FileFormatter(logging.Formatter):
    def __init__(self):
        logging.Formatter.__init__(self, "%(asctime)s %(levelname)-7s [%(name)s] %(message)s")


class Logger(object):
    """文件日志配置。控制台只保留诊断信息（WARNING 以上 + 显式提示）。"""

    _configured = False

    @classmethod
    def setup(cls, level="INFO", log_file=None, color=None, quiet=False):
        root = logging.getLogger(LOGGER_NAME)
        for handler in list(root.handlers):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响主流程
                pass
        numeric = getattr(logging, str(level).upper(), logging.INFO)
        root.setLevel(numeric)
        root.propagate = False

        # 控制台只显示 WARNING 及以上，正常请求流水由 access() 统一打印
        console_handler = logging.StreamHandler(stream=sys.stdout)
        console_handler.setLevel(logging.WARNING)
        console_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
        root.addHandler(console_handler)

        if log_file:
            try:
                directory = os.path.dirname(os.path.abspath(log_file))
                if directory and not os.path.isdir(directory):
                    os.makedirs(directory, mode=0o700)
                file_handler = logging.handlers.RotatingFileHandler(
                    log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
                )
                file_handler.setFormatter(_FileFormatter())
                root.addHandler(file_handler)
            except OSError as exc:
                root.warning("日志文件不可写（%s），仅输出到控制台：%s", log_file, exc)

        cls._configured = True
        return root

    @classmethod
    def ready(cls):
        return cls._configured


def get_logger(name):
    """取子 logger；未配置时退化成默认配置，避免日志丢失。"""
    if not Logger.ready():
        Logger.setup()
    return logging.getLogger(LOGGER_NAME + "." + name)


# ---------------------------------------------------------------------------
# 直接打印
# ---------------------------------------------------------------------------


def _write(text, stream=None):
    stream = stream or sys.stdout
    with _PRINT_LOCK:
        try:
            stream.write(text + "\n")
            stream.flush()
            return
        except (UnicodeError, OSError, ValueError):
            pass
        # 终端编码异常（极老的 GBK 环境）时退化为 UTF-8 字节写入
        buffer = getattr(stream, "buffer", None)
        if buffer is None:
            return
        try:
            buffer.write((text + "\n").encode("utf-8", "replace"))
            buffer.flush()
        except Exception:  # noqa: BLE001
            pass


def console(text=""):
    """打印一行控制台文本（不写日志文件）。"""
    _write(str(text))


def console_error(text=""):
    _write(str(text), stream=sys.stderr)


def set_quiet(quiet):
    """静默请求流水（启动信息仍然打印）。"""
    global _QUIET
    _QUIET = bool(quiet)


def is_quiet():
    return _QUIET


def _paint(text, color, enable=True):
    if not enable or not color:
        return text
    return color + text + _RESET


def _auto_color(flag):
    """``None`` = 跟随 stdout 是否终端；True/False 显式指定。"""
    if flag is None:
        return bool(getattr(sys.stdout, "isatty", lambda: False)())
    return bool(flag)


# ---------------------------------------------------------------------------
# 启动信息 / 分隔线
# ---------------------------------------------------------------------------


def rule(title="", color=None, width=None):
    """打印分隔线，可带标题。"""
    color = _auto_color(color)
    width = width or _RULE_WIDTH
    title = "" if title is None else str(title)
    if title:
        head = "── " + title + " "
        tail = "─" * max(0, width - display_width(head))
    else:
        head, tail = "", "─" * width
    text = head + tail
    _write((_DIM + text + _RESET) if color else text)


def banner(title, lines, color=None, footer=None):
    """打印启动信息：标题分隔线 + ``标签  值`` 对齐的行 + 结尾分隔线。"""
    color = _auto_color(color)
    label_width = max([display_width(label) for label, _ in lines] + [0])
    _write("")
    head = "── " + title + " " + "─" * max(0, _RULE_WIDTH - display_width(title) - 4)
    _write((_BOLD + head + _RESET) if color else head)
    for label, value in lines:
        _write("  {0}  {1}".format(pad(label, label_width), value))
    for item in footer or []:
        text = "  " + item
        _write((_DIM + text + _RESET) if color else text)
    rule(color=color)
    _write("")


# ---------------------------------------------------------------------------
# 请求流水（窗口的主内容）
# ---------------------------------------------------------------------------


_METHOD_COLORS = {
    "GET": _CYAN,
    "POST": _GREEN,
    "PUT": _YELLOW,
    "DELETE": _RED,
    "OPTIONS": _DIM,
    "HEAD": _CYAN,
}


def _status_color(status):
    try:
        code = int(status)
    except (TypeError, ValueError):
        return _DIM
    if code >= 500:
        return _RED
    if code >= 400:
        return _YELLOW
    if code >= 300:
        return _CYAN
    return _GREEN


def _format_duration(duration_ms):
    try:
        value = float(duration_ms)
    except (TypeError, ValueError):
        return "-"
    if value < 1000:
        return "{0:.0f}ms".format(value)
    return "{0:.1f}s".format(value / 1000.0)


def _sanitize_lines(text, limit_lines, limit_chars):
    """把输出整理成可安全打印的若干行。"""
    if not text:
        return []
    limit_chars = int(limit_chars or 0)
    if limit_chars > 0 and len(text) > limit_chars:
        text = text[:limit_chars] + "\n…（预览已截断）"
    lines = []
    for raw in str(text).splitlines():
        lines.append(preview_text(raw, 400))
        if limit_lines and len(lines) >= int(limit_lines):
            lines.append("…（预览只显示前 {0} 行）".format(int(limit_lines)))
            break
    return lines


def access(client, method, path, status, duration_ms, summary=None, detail=None, preview=None,
           preview_lines=6, preview_chars=1200, color=None, error=False):
    """打印一条请求流水。

    ``summary`` 是"这个请求想干什么"（命令正文、路径、动作），
    ``detail`` 是"结果如何"（退出码、条目数、错误码），
    ``preview`` 是输出预览（只对命令/日志类请求使用）。
    """
    if _QUIET:
        return
    color = _auto_color(color)
    stamp = time.strftime("%H:%M:%S")
    seq = next(_SEQ)
    method_color = _METHOD_COLORS.get(str(method).upper(), "")
    line = "{0} {1} {2} {3} {4} {5} {6}".format(
        _paint(stamp, _DIM, color),
        _paint("#{0:04d}".format(seq), _DIM, color),
        _paint("←", _DIM, color),
        pad(client, 15),
        _paint(pad(method, 6), method_color, color),
        pad(path, 30),
        _paint("{0}".format(status), _status_color(status), color),
        # 上面已经 7 个占位，最后一个补时长
    )
    line += "  " + _paint(_format_duration(duration_ms), _DIM, color)
    body = [line]
    if summary:
        body.append("        " + _paint("│ ", _DIM, color) + "› " + str(summary))
    if detail:
        body.append("        " + _paint("│ ", _DIM, color) + "  " + str(detail))
    for item in _sanitize_lines(preview, preview_lines, preview_chars):
        body.append("        " + _paint("│ ", _DIM, color) + "  " + item)
    _write("\n".join(body))


def note(text, kind="info", color=None):
    """窗口里的独立提示（启动完成、配置变更、异常等）。"""
    color = _auto_color(color)
    tag = {"info": "·", "ok": "✓", "warn": "!", "error": "✗"}.get(kind, "·")
    paint = {"ok": _GREEN, "warn": _YELLOW, "error": _RED}.get(kind, _DIM)
    _write("{0} {1}".format(_paint(tag, paint, color), text))
