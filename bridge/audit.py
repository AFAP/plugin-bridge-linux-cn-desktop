# -*- coding: utf-8 -*-
"""审计日志：每个请求一行 JSON，按大小滚动。

只记录「谁在什么时候对哪台机器做了什么、结果如何」，**不记录命令输出正文**，
避免把口令、密钥等内容落到磁盘上。命令正文会截断到 2000 字符。
"""

import json
import os
import threading

from .util import ensure_dir, now_iso, read_text_tail


class AuditLog(object):
    """线程安全的 JSONL 审计日志。"""

    def __init__(self, path, enabled=True, max_bytes=10 * 1024 * 1024, backup_count=3, truncate_command=2000):
        self.path = path
        self.enabled = bool(enabled)
        self.max_bytes = max(64 * 1024, int(max_bytes))
        self.backup_count = max(1, int(backup_count))
        self.truncate_command = max(64, int(truncate_command))
        self._lock = threading.Lock()
        self._handle = None
        self._size = 0
        if self.enabled and path:
            try:
                ensure_dir(os.path.dirname(os.path.abspath(path)))
                self._open()
            except OSError:
                self.enabled = False

    # -- 文件句柄 ---------------------------------------------------------

    def _open(self):
        self._handle = open(self.path, "a", encoding="utf-8", newline="\n")
        try:
            self._size = os.path.getsize(self.path)
        except OSError:
            self._size = 0

    def _close(self):
        if self._handle is not None:
            try:
                self._handle.close()
            finally:
                self._handle = None

    def _rotate(self):
        self._close()
        for index in range(self.backup_count - 1, 0, -1):
            source = "{0}.{1}".format(self.path, index)
            target = "{0}.{1}".format(self.path, index + 1)
            if os.path.exists(source):
                try:
                    os.replace(source, target)
                except OSError:
                    pass
        if os.path.exists(self.path):
            try:
                os.replace(self.path, "{0}.1".format(self.path))
            except OSError:
                pass
        self._open()

    # -- 写 ---------------------------------------------------------------

    def write(self, record):
        """写一条审计记录（dict）。写失败不抛异常，绝不影响业务。"""
        if not self.enabled or not self.path:
            return
        payload = dict(record)
        payload.setdefault("ts", now_iso())
        command = payload.get("command")
        if isinstance(command, str) and len(command) > self.truncate_command:
            payload["command"] = command[: self.truncate_command] + "…(截断)"
        try:
            line = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            line = json.dumps({"ts": payload.get("ts"), "action": "audit_serialize_failed"}, ensure_ascii=False)
        data = (line + "\n").encode("utf-8")
        with self._lock:
            if not self.enabled:
                return
            try:
                if self._handle is None:
                    self._open()
                if self._size + len(data) > self.max_bytes:
                    self._rotate()
                self._handle.write(data.decode("utf-8"))
                self._handle.flush()
                self._size += len(data)
            except OSError:
                # 磁盘满/权限变化时降级为关闭审计，避免拖垮服务
                self.enabled = False
                self._close()

    def tail(self, lines=100):
        """读取最近若干行原始 JSON 文本。"""
        return read_text_tail(self.path, max_lines=lines, max_bytes=512 * 1024)

    def stats(self):
        """返回文件大小与最近写入时间，供 ``/info`` 展示。"""
        info = {"enabled": self.enabled, "path": self.path, "size": 0, "mtime": None}
        try:
            stat = os.stat(self.path)
            info["size"] = stat.st_size
            info["mtime"] = now_iso(stat.st_mtime)
        except OSError:
            pass
        return info

    def close(self):
        with self._lock:
            self._close()

    # -- 便捷方法 ---------------------------------------------------------

    def request(self, **fields):
        """请求级审计。"""
        record = {
            "kind": "request",
            "rid": fields.get("rid"),
            "client": fields.get("client"),
            "method": fields.get("method"),
            "path": fields.get("path"),
            "status": fields.get("status"),
            "duration_ms": fields.get("duration_ms"),
            "bytes_out": fields.get("bytes_out"),
            "action": fields.get("action"),
            "command": fields.get("command"),
            "exit_code": fields.get("exit_code"),
            "stopped_reason": fields.get("stopped_reason"),
            "error": fields.get("error"),
            "user_agent": fields.get("user_agent"),
        }
        self.write({key: value for key, value in record.items() if value is not None})

    def event(self, action, **fields):
        """非请求级事件（启动、停止、令牌轮换等）。"""
        record = {"kind": "event", "action": action}
        record.update(fields)
        self.write(record)
