# -*- coding: utf-8 -*-
"""通用小工具：时间、字节、终端文本清洗、IP 判定、原子写文件。

这里刻意不引入第三方依赖，也不使用 Python 3.7+ 才有的语法
（目标环境可能是 UOS 20 自带的 Python 3.7，甚至更老的 3.6）。
"""

import errno
import ipaddress
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime

# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------


def now_ts():
    """当前 Unix 时间戳（秒，浮点）。"""
    return time.time()


def now_iso(ts=None):
    """本地时区的 ISO8601 字符串，精确到秒。"""
    moment = datetime.fromtimestamp(now_ts() if ts is None else ts)
    return moment.astimezone().isoformat(timespec="seconds")


def human_bytes(value):
    """字节数带单位，1024 进制。"""
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "-"
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024.0
        index += 1
    if index == 0:
        return "{0:.0f} B".format(size)
    return "{0:.1f} {1}".format(size, units[index])


# ---------------------------------------------------------------------------
# 文本处理
# ---------------------------------------------------------------------------

_ANSI_RE = re.compile(
    r"""
    \x1b\[[0-?]*[ -/]*[@-~]        # CSI 序列（颜色、光标移动）
    | \x1b\][^\x07\x1b]*(?:\x07|\x1b\\)  # OSC 序列（改标题、超链接）
    | \x1b[@-Z\\-_]                # 其它双字符转义
    """,
    re.VERBOSE,
)


def strip_ansi(text):
    """去掉终端转义序列，并把 CRLF 归一化成 LF。

    AI 直接读 PTY 原始输出会被颜色码、回车覆盖行干扰，因此读会话时
    默认会走这个函数；需要原样（例如 TUI 界面）时显式关闭。
    """
    if not text:
        return ""
    cleaned = _ANSI_RE.sub("", text)
    cleaned = cleaned.replace("\r\n", "\n")
    return cleaned.replace("\r", "")


def preview_text(value, limit=200):
    """把任意文本压成单行可安全打印的预览（控制字符转义、超长截断）。"""
    raw = "" if value is None else str(value)
    truncated = len(raw) > limit
    if truncated:
        raw = raw[:limit]
    out = []
    for char in raw:
        code = ord(char)
        if char in ("\n", "\t"):
            out.append(char)
        elif code < 32 or code == 127:
            out.append("\\x{0:02x}".format(code))
        else:
            out.append(char)
    text = "".join(out)
    if truncated:
        text += "…"
    return text


# ---------------------------------------------------------------------------
# 数值与布尔
# ---------------------------------------------------------------------------


def clamp(value, low, high):
    """把数值夹在 [low, high] 之间。"""
    if value < low:
        return low
    if value > high:
        return high
    return value


def as_int(value, default=None, low=None, high=None):
    """宽容地把输入转成整数；失败返回 default。"""
    if value is None or value == "":
        return default
    try:
        number = int(str(value).strip(), 10)
    except (TypeError, ValueError):
        try:
            number = int(float(str(value).strip()))
        except (TypeError, ValueError):
            return default
    if low is not None and number < low:
        number = low
    if high is not None and number > high:
        number = high
    return number


def as_bool(value, default=False):
    """宽容地解析布尔值，支持 true/1/yes/on/是。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y", "是", "开"):
        return True
    if text in ("0", "false", "no", "off", "n", "否", "关"):
        return False
    return default


# ---------------------------------------------------------------------------
# 网络
# ---------------------------------------------------------------------------


def is_lan_ip(ip_text):
    """判断是否属于内网/本机/链路本地地址。

    用于展示局域网地址和过滤 UDP 发现请求；HTTP 来源由 ``allowed_clients`` 另行控制。
    """
    try:
        ip = ipaddress.ip_address(str(ip_text).strip())
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_private:
        return True
    # IPv4 映射的 IPv6，例如 ::ffff:192.168.1.2
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        return is_lan_ip(str(mapped))
    return False


def is_loopback_ip(ip_text):
    """判断是否本机地址。"""
    try:
        return ipaddress.ip_address(str(ip_text).strip()).is_loopback
    except ValueError:
        return False


def format_host_port(host, port):
    """拼 ``host:port``，IPv6 自动加方括号。"""
    host = str(host)
    if ":" in host and not host.startswith("["):
        return "[{0}]:{1}".format(host, port)
    return "{0}:{1}".format(host, port)


def local_ipv4_list():
    """尽力枚举本机的 IPv4 地址（用于启动时打印访问地址）。"""
    addresses = []
    try:
        import socket

        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addr = info[4][0]
            if addr not in addresses:
                addresses.append(addr)
    except (OSError, RuntimeError, UnicodeError):
        pass
    if not addresses:
        addresses.append("127.0.0.1")
    # 内网地址优先展示
    lan = [addr for addr in addresses if is_lan_ip(addr) and not is_loopback_ip(addr)]
    loop = [addr for addr in addresses if is_loopback_ip(addr)]
    rest = [addr for addr in addresses if addr not in lan and addr not in loop]
    return lan + rest + loop


def usable_lan_ipv4_list():
    """只保留「看起来能让别的机器连上」的地址。

    过滤掉回环、链路本地（169.254.x）和公网地址——本机装了 VPN/虚拟网卡时，
    ``getaddrinfo`` 会返回一堆稀奇古怪的地址，直接展示会误导用户。
    """
    result = []
    for addr in local_ipv4_list():
        if is_loopback_ip(addr) or addr.startswith("169.254."):
            continue
        if not is_lan_ip(addr):
            continue
        result.append(addr)
    return result


# ---------------------------------------------------------------------------
# 文件
# ---------------------------------------------------------------------------


def ensure_dir(path, mode=0o700):
    """创建目录（含父目录），返回 Path 字符串。"""
    if not path:
        return path
    if not os.path.isdir(path):
        try:
            os.makedirs(path, mode)
        except OSError as exc:
            if exc.errno != errno.EEXIST:
                raise
    return path


def atomic_write_text(path, text, mode=0o600):
    """原子写文本文件：先写临时文件再 rename，避免断电后残留半截配置。"""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    ensure_dir(directory, 0o700)
    handle = None
    temp_path = None
    try:
        handle, temp_path = tempfile.mkstemp(prefix=".cnbridge-", dir=directory)
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            handle = None
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temp_path, mode)
        except OSError:
            pass
        os.replace(temp_path, path)
        temp_path = None
        return path
    finally:
        if handle is not None:
            try:
                os.close(handle)
            except OSError:
                pass
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def atomic_write_json(path, payload, mode=0o600):
    """原子写 JSON，中文不转义，便于人工查看。"""
    return atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode)


def read_json_file(path, default=None):
    """宽容地读 JSON 文件；不存在或解析失败返回 default。"""
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def read_text_tail(path, max_lines=200, max_bytes=256 * 1024):
    """读文本文件末尾若干行（用于 ``/audit/tail``）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as stream:
            if size > max_bytes:
                stream.seek(size - max_bytes)
                stream.readline()  # 丢掉可能被截断的半行
            data = stream.read()
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    if max_lines and len(lines) > max_lines:
        lines = lines[-max_lines:]
    return lines


def disk_free_bytes(path):
    """返回路径所在分区剩余字节数；失败返回 None。"""
    try:
        usage = shutil.disk_usage(path)
        return usage.free
    except OSError:
        return None
