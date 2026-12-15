# -*- coding: utf-8 -*-
"""访问控制：来源 IP 策略、限流、命令拦截。

本服务**不做鉴权**——它是显性窗口程序，安全边界是：

* 默认不限制来源 IP（``allowed_clients=["*"]``）；可用 IP/CIDR 白名单收紧，
  或把 ``allowed_clients`` 设为空列表后只接受内网/本机来源；
* 每个来源 IP 有请求频率上限，防止误写的脚本把机器拖垮；
* 可选的正则黑名单，拦住明知危险的命令；
* 没有后台模式：窗口关掉服务就停，不存在"忘了关"的常驻风险。

真正的边界是「人」：启动窗口的是你，窗口里显示的是谁在调用。
"""

import ipaddress
import re
import threading
import time
from collections import deque

from .util import is_lan_ip, is_loopback_ip

_WILDCARD = ("*", "0.0.0.0/0", "::/0")


def parse_client_rules(rules):
    """把 ``allowed_clients`` 解析成 ``(原始文本, ip_network|None)`` 列表。

    ``None`` 表示无法解析的规则（例如写错的主机名），会被忽略并返回在
    ``invalid`` 里，让调用方打日志提醒。
    """
    parsed = []
    invalid = []
    for item in rules or []:
        text = str(item).strip()
        if not text:
            continue
        if text in _WILDCARD:
            parsed.append((text, None, True))
            continue
        try:
            network = ipaddress.ip_network(text, strict=False)
        except ValueError:
            invalid.append(text)
            continue
        parsed.append((text, network, False))
    return parsed, invalid


class IpPolicy(object):
    """来源 IP 白名单/内网限制。"""

    def __init__(self, allowed_clients=None, allow_public=False):
        self.rules, self.invalid = parse_client_rules(allowed_clients)
        self.allow_public = bool(allow_public)
        self.allow_any = any(flag for _, _, flag in self.rules)

    def check(self, ip_text):
        """返回 ``(allowed, reason)``。"""
        try:
            address = ipaddress.ip_address(str(ip_text).strip())
        except ValueError:
            return False, "来源地址无法解析"
        if address.is_loopback:
            return True, "本机"
        if self.rules:
            for text, network, wildcard in self.rules:
                if wildcard:
                    return True, "白名单 {0}".format(text)
                if network is not None and address in network:
                    return True, "白名单 {0}".format(text)
            return False, "来源地址不在 allowed_clients 白名单内"
        if is_lan_ip(ip_text):
            return True, "内网地址"
        if self.allow_public:
            return True, "允许公网（allow_public=true）"
        return False, "来源地址不是内网地址；如确需公网访问请设置 allow_public=true"


class RateLimiter(object):
    """按 key（通常是来源 IP）的滑动窗口限流。"""

    def __init__(self, limit_per_window, window_seconds=60):
        self.limit = max(0, int(limit_per_window))
        self.window = float(window_seconds)
        self._hits = {}
        self._lock = threading.Lock()

    def check(self, key):
        """返回 ``(allowed, retry_after_seconds, remaining)``。"""
        if self.limit <= 0:
            return True, 0, -1
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry = max(1, int(round(bucket[0] + self.window - now)))
                return False, retry, 0
            bucket.append(now)
            remaining = self.limit - len(bucket)
            if len(self._hits) > 2048:  # 防止长时间运行后字典无限增长
                self._prune(cutoff)
            return True, 0, remaining

    def _prune(self, cutoff):
        stale = []
        for key, bucket in self._hits.items():
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if not bucket:
                stale.append(key)
        for key in stale:
            self._hits.pop(key, None)

    def reset(self, key=None):
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


class CommandGuard(object):
    """可选的命令拦截（正则黑名单）。默认规则为空，即不干预。"""

    def __init__(self, patterns=None):
        self.patterns = []
        for pattern in patterns or []:
            try:
                self.patterns.append((str(pattern), re.compile(str(pattern), re.IGNORECASE)))
            except re.error:
                continue

    def check(self, command):
        """命中黑名单返回命中的正则文本，否则返回 None。"""
        text = str(command or "")
        for source, compiled in self.patterns:
            if compiled.search(text):
                return source
        return None


def client_ip(peer_address, headers, trust_forwarded_for=False):
    """取请求来源 IP；只有在显式信任反向代理时才看 ``X-Forwarded-For``。"""
    if peer_address:
        peer = str(peer_address).split("%")[0]
    else:
        peer = "0.0.0.0"
    if not trust_forwarded_for:
        return peer
    forwarded = headers.get("X-Forwarded-For") if headers else None
    if not forwarded:
        return peer
    first = str(forwarded).split(",")[0].strip()
    try:
        return str(ipaddress.ip_address(first))
    except ValueError:
        return peer


def is_loopback(ip_text):
    return is_loopback_ip(ip_text)
