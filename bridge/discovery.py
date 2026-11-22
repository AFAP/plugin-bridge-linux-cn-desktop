# -*- coding: utf-8 -*-
"""局域网 UDP 广播发现。

目标机上没有 SSH、也不一定记得住 IP，所以让桥接器在启动时监听一个 UDP 端口：
本机上的 AI 客户端发一条 ``CNBRIDGE/1 DISCOVER`` 广播，所有桥接器都应答自己的
地址、端口和系统类型。**令牌不会出现在应答里**，发现之后仍然要用户提供令牌。

UDP 与 HTTP 共用 8767 这个端口号（一个是 UDP，一个是 TCP，不冲突），
排查时记一个数字就够了。
"""

import json
import socket
import threading
import time

from .util import is_lan_ip, now_iso

DISCOVERY_MAGIC = b"CNBRIDGE/1 DISCOVER"
DISCOVERY_SERVICE = "cn-desktop-bridge"


def build_reply(name, version, http_port, hostname, os_family=None, extra=None):
    payload = {
        "service": DISCOVERY_SERVICE,
        "version": version,
        "name": name,
        "hostname": hostname,
        "http_port": int(http_port),
        "os_family": os_family,
        "ts": now_iso(),
    }
    if extra:
        payload.update(extra)
    return payload


class DiscoveryResponder(object):
    """监听广播并按需应答。"""

    def __init__(self, port, info_provider, logger, enabled=True, bind_host="0.0.0.0"):
        self.port = int(port)
        self.info_provider = info_provider
        self.logger = logger
        self.enabled = bool(enabled)
        self.bind_host = bind_host
        self._socket = None
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        if not self.enabled:
            return False
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_BROADCAST"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.port))
            sock.settimeout(0.5)
        except OSError as exc:
            self.logger.warning("局域网发现未启用：UDP %s 无法监听（%s）", self.port, exc)
            self.enabled = False
            return False

        self._socket = sock
        self._thread = threading.Thread(target=self._loop, name="discovery")
        self._thread.daemon = True
        self._thread.start()
        self.logger.info("局域网发现已启动：UDP %s", self.port)
        return True

    def _loop(self):
        while not self._stop.is_set():
            try:
                data, address = self._socket.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data or DISCOVERY_MAGIC not in data[:64]:
                continue
            client = address[0] if address else ""
            if not is_lan_ip(client):
                self.logger.debug("忽略来自非内网地址的发现请求：%s", client)
                continue
            try:
                reply = self.info_provider()
            except Exception:  # noqa: BLE001 - 探测信息失败也要能应答
                self.logger.exception("构造发现应答失败")
                continue
            payload = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            try:
                self._socket.sendto(payload, address)
            except OSError:
                continue
            self.logger.debug("应答发现请求：%s", client)

    def stop(self):
        self._stop.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None


def discover(timeout=2.0, port=8767, broadcast="255.255.255.255", logger=None):
    """客户端侧：发出广播并收集应答（供本机 AI/脚本使用）。

    返回 ``{host: reply}``，没有应答时返回空字典。
    """
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.4)
        sock.sendto(DISCOVERY_MAGIC, (broadcast, int(port)))
        deadline = time.time() + max(0.2, float(timeout))
        while time.time() < deadline:
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                reply = json.loads(data.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if reply.get("service") != DISCOVERY_SERVICE:
                continue
            found[address[0]] = reply
    except OSError as exc:
        if logger is not None:
            logger.warning("广播发现失败：%s", exc)
    finally:
        sock.close()
    return found
