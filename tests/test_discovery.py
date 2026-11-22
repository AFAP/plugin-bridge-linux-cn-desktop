# -*- coding: utf-8 -*-
"""局域网 UDP 发现：服务端应答 + 客户端 discover 子命令。"""

import json
import os
import socket
import subprocess
import sys
import unittest

from bridge.discovery import DISCOVERY_MAGIC, DISCOVERY_SERVICE, DiscoveryResponder, build_reply

CLIENT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "skill",
    "cn-desktop-bridge",
    "scripts",
    "bridge.py",
)


class _NullLogger(object):
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass


def free_udp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class TestResponder(unittest.TestCase):
    def setUp(self):
        self.port = free_udp_port()
        self.responder = DiscoveryResponder(
            self.port,
            lambda: build_reply("lab-pc", "1.0.0", 8767, "lab-pc", "debian"),
            _NullLogger(),
        )
        self.assertTrue(self.responder.start())
        self.client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.client.settimeout(3)

    def tearDown(self):
        self.responder.stop()
        self.client.close()

    def test_replies_to_magic(self):
        self.client.sendto(DISCOVERY_MAGIC, ("127.0.0.1", self.port))
        data, _ = self.client.recvfrom(4096)
        payload = json.loads(data.decode("utf-8"))
        self.assertEqual(payload["service"], DISCOVERY_SERVICE)
        self.assertEqual(payload["name"], "lab-pc")
        self.assertEqual(payload["http_port"], 8767)
        self.assertEqual(payload["os_family"], "debian")

    def test_ignores_garbage(self):
        self.client.settimeout(0.6)
        self.client.sendto(b"hello?", ("127.0.0.1", self.port))
        with self.assertRaises(socket.timeout):
            self.client.recvfrom(4096)


class TestClientDiscover(unittest.TestCase):
    def test_discover_via_cli(self):
        port = free_udp_port()
        responder = DiscoveryResponder(
            port,
            lambda: build_reply("kylin-lab", "1.0.0", port, "kylin-lab", "debian"),
            _NullLogger(),
        )
        if not responder.start():
            self.skipTest("UDP 端口无法监听")
        try:
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            process = subprocess.run(
                [
                    sys.executable,
                    CLIENT,
                    "discover",
                    "--port",
                    str(port),
                    "--broadcast",
                    "127.0.0.1",
                    "--wait",
                    "2",
                    "--json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                timeout=60,
            )
            self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
            payload = json.loads(process.stdout.decode("utf-8"))
            self.assertTrue(payload, "没有发现任何桥接器")
            reply = list(payload.values())[0]
            self.assertEqual(reply["service"], DISCOVERY_SERVICE)
            self.assertEqual(reply["name"], "kylin-lab")
        finally:
            responder.stop()


if __name__ == "__main__":
    unittest.main()
