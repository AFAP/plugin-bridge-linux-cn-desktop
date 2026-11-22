# -*- coding: utf-8 -*-
"""测试支撑：临时配置 + 在随机端口起一个真实 HTTP 服务。

集成测试不打桩 HTTP，而是真的监听 ``127.0.0.1:0``，这样路由、限流、SSE、
文件流都能被真实覆盖；只有 PTY 会话在非 Linux 平台跳过（该模块单独做单元测试）。

服务不做鉴权，所以请求里不需要任何令牌。
"""

import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request

from bridge import console
from bridge.config import Config
from bridge.server import BridgeApp


def quiet_logging():
    """测试期间只保留 WARNING 以上的日志，避免刷屏。"""
    console.Logger.setup(level="WARNING", log_file=None, quiet=True)
    console.set_quiet(True)


class ServerHarness(object):
    """一个用完就丢的桥接器实例。"""

    def __init__(self, overrides=None, start=True):
        quiet_logging()
        self.tmpdir = tempfile.mkdtemp(prefix="cnbridge-test-")
        self.config_path = os.path.join(self.tmpdir, "config.json")
        self.workspace = os.path.join(self.tmpdir, "workspace")
        os.makedirs(self.workspace)
        payload = {
            "bind_host": "127.0.0.1",
            "port": 0,
            "discovery_enabled": False,
            "dashboard_enabled": True,
            "fs_roots": [self.workspace, self.tmpdir],
            "fs_max_upload_bytes": 4 * 1024 * 1024,
            "log_level": "WARNING",
            "console_requests": False,
            "console_commands": False,
            "allowed_clients": [],
            "rate_limit_per_minute": 100000,
        }
        payload.update(overrides or {})
        with open(self.config_path, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        self.config = Config.load(self.config_path)
        self.app = None
        self.base = None
        if start:
            self.start()

    def start(self):
        self.app = BridgeApp(self.config)
        host, port = self.app.start_listener("127.0.0.1", 0)
        self.app.start()
        self.base = "http://127.0.0.1:{0}".format(port)
        return self.base

    def stop(self):
        if self.app is not None:
            try:
                self.app.stop()
            except Exception:  # noqa: BLE001 - 测试收尾不应掩盖真正的失败
                pass
            self.app = None
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # -- HTTP 客户端 ------------------------------------------------------

    def request(self, method, path, body=None, headers=None, timeout=30, raw=False):
        url = self.base + path
        data = None
        merged = dict(headers or {})
        if body is not None:
            if isinstance(body, (dict, list)):
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                merged.setdefault("Content-Type", "application/json")
            elif isinstance(body, bytes):
                data = body
            else:
                data = str(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=merged, method=method)
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
            status = response.status
            payload = response.read()
            response_headers = dict(response.headers.items())
        except urllib.error.HTTPError as exc:
            status = exc.code
            payload = exc.read()
            response_headers = dict(exc.headers.items()) if exc.headers else {}
        if raw:
            return status, payload, response_headers
        text = payload.decode("utf-8", "replace")
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, body=None, **kwargs):
        return self.request("POST", path, body=body, **kwargs)

    def put(self, path, body=None, **kwargs):
        return self.request("PUT", path, body=body, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    # -- 便捷断言 ---------------------------------------------------------

    def exec(self, command, timeout=20, **extra):
        payload = {"command": command, "timeout": timeout}
        payload.update(extra)
        return self.post("/exec", payload)

    def wait_until_ready(self, attempts=50):
        for _ in range(attempts):
            try:
                status, _ = self.get("/health")
                if status == 200:
                    return True
            except urllib.error.URLError:
                pass
            time.sleep(0.05)
        return False


def python_command(code):
    """跨平台的「执行一段 Python」命令，用于测试 stdout/stderr/退出码。"""
    import sys

    quoted = code.replace('"', '\\"')
    if os.name == "nt":
        return '{0} -c "{1}"'.format(os.path.basename(sys.executable), quoted)
    return "'{0}' -c \"{1}\"".format(sys.executable, quoted)
