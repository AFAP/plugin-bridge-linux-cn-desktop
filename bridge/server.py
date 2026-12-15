# -*- coding: utf-8 -*-
"""HTTP 服务：路由、鉴权、限流、SSE、审计。

设计约束：

* 线程 + ``BaseHTTPRequestHandler``，不引入任何 Web 框架（目标机可能连 pip 都没有）；
* 统一响应格式：成功 ``{"ok": true, ...}``，失败 ``{"ok": false, "error": {...}}``；
* 所有响应带 ``X-Request-Id``，便于对照审计日志；
* SSE 用 ``Connection: close`` + 逐事件 flush，客户端断开时立刻杀掉子进程。
"""

import codecs
import http.server
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
import uuid
from urllib.parse import parse_qs, unquote, urlsplit

from version import __version__

from . import console, knowledge
from .audit import AuditLog
from .discovery import DiscoveryResponder, build_reply
from .errors import ApiError, bad_request, forbidden, not_found, payload_too_large, too_many_requests, unavailable
from .fsapi import FileSystemApi
from .probe import EnvironmentProbe
from .runner import run_command
from .security import CommandGuard, IpPolicy, RateLimiter, client_ip
from .sessions import SessionManager, pty_supported
from .util import as_bool, as_int, human_bytes, now_iso
from .web import Dashboard, Favicon

# 每个端点的手册信息（``/help`` 直接返回它，方便 AI 自举）
# 注意：本服务不做鉴权，所有接口对能连上端口的来源开放（可用 allowed_clients 收紧）。
ROUTES = [
    ("GET", "/", "dashboard", "浏览器仪表盘", ""),
    ("GET", "/health", "health", "健康检查与服务身份", ""),
    ("GET", "/help", "help", "本接口清单（机器可读）", ""),
    ("GET", "/info", "info", "服务信息、能力开关与限制", ""),
    ("POST", "/exec", "exec", "执行一条命令并等待结果",
     "command(必填), timeout, cwd, shell, login, env, stdin, max_output_bytes, encoding"),
    ("GET", "/stream", "stream", "SSE 流式执行命令", "command, timeout, cwd, login"),
    ("POST", "/stream", "stream", "SSE 流式执行命令（JSON 体）", "command, timeout, cwd, login"),
    ("POST", "/batch", "batch", "顺序执行多条命令（最多 20 条）", "commands[{name,command,timeout,cwd}]"),
    ("GET", "/sessions", "sessions_list", "列出 PTY 会话", ""),
    ("POST", "/sessions", "sessions_create", "创建持久交互会话", "shell, cwd, cols, rows, name"),
    ("GET", "/sessions/{id}", "sessions_get", "会话详情", ""),
    ("POST", "/sessions/{id}/write", "sessions_write", "向会话写入输入", "data（字符串，\\n 表示回车）"),
    ("GET", "/sessions/{id}/read", "sessions_read", "按游标读会话输出（可长轮询）",
     "cursor, wait, max, strip"),
    ("POST", "/sessions/{id}/interrupt", "sessions_interrupt", "发送 Ctrl+C", ""),
    ("POST", "/sessions/{id}/resize", "sessions_resize", "调整终端行列数（TUI 需要）", "cols, rows"),
    ("DELETE", "/sessions/{id}", "sessions_close", "关闭会话", ""),
    ("GET", "/probe", "probe", "探测系统环境（发行版/硬件/桌面/工具链）", "level=basic|full, raw=0|1"),
    ("GET", "/cheatsheet", "cheatsheet", "按本机实际情况给出可执行的命令清单", "task=<任务id>"),
    ("GET", "/fs/list", "fs_list", "列目录", "path, hidden, limit"),
    ("GET", "/fs/stat", "fs_stat", "查看路径属性", "path"),
    ("GET", "/fs/get", "fs_get", "下载文件（原始字节）", "path"),
    ("PUT", "/fs/put", "fs_put", "上传文件（请求体即文件内容）", "path, mode, mkdir, append"),
    ("POST", "/fs/mkdir", "fs_mkdir", "创建目录", "path, parents, mode"),
    ("POST", "/fs/rm", "fs_rm", "删除文件/目录", "path, recursive"),
    ("GET", "/audit/tail", "audit_tail", "查看最近审计记录", "lines"),
    ("GET", "/favicon.ico", "favicon", "站点图标", ""),
]


class Context(object):
    """一次请求的上下文。"""

    def __init__(self, handler, method, request_id, started):
        self.handler = handler
        self.method = method
        self.request_id = request_id
        self.started = started
        self.path = "/"
        self.query = {}
        self.params = {}
        self.client = ""
        self.action = None
        self.status = 200
        self.responded = False
        self.bytes_out = 0
        self.command = None
        self.exit_code = None
        self.stopped_reason = None
        self.error = None
        self.summary = None  # 窗口流水：「这个请求想干什么」
        self.detail = None   # 窗口流水：「结果如何」
        self.preview = None  # 窗口流水：输出预览
        self._body = None
        self._json_loaded = False

    def describe(self, summary=None, detail=None, preview=None):
        """给窗口流水补充说明；handler 里随手调用。"""
        if summary is not None:
            self.summary = summary
        if detail is not None:
            self.detail = detail
        if preview is not None:
            self.preview = preview

    # -- 请求解析 ---------------------------------------------------------

    def parse_target(self):
        parts = urlsplit(self.handler.path or "/")
        path = unquote(parts.path or "/")
        if path.startswith("/api/v1"):
            path = path[len("/api/v1"):] or "/"
        if not path.startswith("/"):
            path = "/" + path
        self.path = path
        self.query = parse_qs(parts.query, keep_blank_values=True)

    def q(self, name, default=None):
        values = self.query.get(name)
        if not values:
            return default
        return values[0]

    def q_int(self, name, default=None, low=None, high=None):
        return as_int(self.q(name), default, low, high)

    def q_bool(self, name, default=False):
        return as_bool(self.q(name), default)

    def _content_length(self):
        header = self.handler.headers.get("Content-Length")
        if header is None or header == "":
            return None
        try:
            length = int(header)
        except (TypeError, ValueError):
            raise bad_request("Content-Length 不是合法整数", code="invalid_content_length")
        if length < 0:
            raise bad_request("Content-Length 不能为负数", code="invalid_content_length")
        return length

    def body_bytes(self, limit):
        length = self._content_length()
        if length is None:
            return b""
        if length > limit:
            # 不读取请求体就直接拒绝，必须关连接，否则残余字节会污染下一个请求
            self.handler.close_connection = True
            raise payload_too_large(
                "请求体过大（{0}），上限 {1}".format(human_bytes(length), human_bytes(limit)),
                code="request_too_large",
            )
        data = self.handler.rfile.read(length)
        if len(data) != length:
            raise bad_request("请求体不完整（连接提前中断）", code="incomplete_body")
        return data

    def json(self, limit=None):
        if self._json_loaded:
            return self._body
        maximum = limit or self.handler.app.config.max_request_bytes
        data = self.body_bytes(maximum)
        if not data.strip():
            self._body = {}
        else:
            try:
                payload = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise bad_request(
                    "请求体不是合法 JSON",
                    code="invalid_json",
                    hint="请带 Content-Type: application/json，且使用 UTF-8 编码",
                )
            if not isinstance(payload, dict):
                raise bad_request("请求体必须是 JSON 对象", code="invalid_json")
            self._body = payload
        self._json_loaded = True
        return self._body

    def body_stream(self, max_bytes):
        """返回 ``(read(n), length)``，供上传接口流式读取。"""
        length = self._content_length()
        if length is None:
            raise ApiError(411, "length_required", "上传必须带 Content-Length",
                           hint="curl -T 会自动带上；分片上传请自行计算大小")
        if length > max_bytes:
            self.handler.close_connection = True
            raise payload_too_large(
                "上传内容过大（{0}），上限 {1}".format(human_bytes(length), human_bytes(max_bytes)),
                code="upload_too_large",
            )

        remaining = [length]

        def read(size):
            # 必须按剩余长度截断：rfile.read(n) 会一直等到 n 字节或 EOF，
            # 直接把 262144 传下去会让小文件上传永远等不满而卡死。
            count = min(int(size), remaining[0])
            if count <= 0:
                return b""
            data = self.handler.rfile.read(count)
            remaining[0] -= len(data)
            return data

        def consumed():
            return length - remaining[0]

        return read, length, consumed


# ---------------------------------------------------------------------------
# SSE
# ---------------------------------------------------------------------------


class SSEStream(object):
    """把执行输出推成 Server-Sent Events。"""

    def __init__(self, handler, request_id):
        self.handler = handler
        self.request_id = request_id
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._keepalive = None
        self.opened = False

    def open(self):
        handler = self.handler
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache, no-store")
        handler.send_header("Connection", "close")
        handler.send_header("X-Accel-Buffering", "no")
        handler.send_header("X-Request-Id", self.request_id)
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.end_headers()
        handler.close_connection = True
        self.opened = True
        return self

    def event(self, name, payload):
        if self._closed:
            return False
        data = json.dumps(payload if payload is not None else {}, ensure_ascii=False)
        chunk = "event: {0}\ndata: {1}\n\n".format(name, data).encode("utf-8")
        with self._lock:
            if self._closed:
                return False
            try:
                self.handler.wfile.write(chunk)
                self.handler.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
                self._closed = True
                self.stop_event.set()
                return False

    def comment(self, text="keepalive"):
        if self._closed:
            return False
        with self._lock:
            if self._closed:
                return False
            try:
                self.handler.wfile.write((": {0}\n\n".format(text)).encode("utf-8"))
                self.handler.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
                self._closed = True
                self.stop_event.set()
                return False

    def start_keepalive(self, interval=15.0):
        def _loop():
            while not self.stop_event.wait(interval):
                if not self.comment():
                    break

        self._keepalive = threading.Thread(target=_loop, name="sse-keepalive")
        self._keepalive.daemon = True
        self._keepalive.start()

    def finish(self):
        self.stop_event.set()


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64
    address_family = socket.AF_INET

    def server_bind(self):
        # 跳过 HTTPServer 里的 getfqdn()：内网机器反解 DNS 可能卡好几秒
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port

    def handle_error(self, request, client_address):
        # 客户端断开等常见噪音不打印整段堆栈
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        http.server.HTTPServer.handle_error(self, request, client_address)


class _ThreadingHTTPServerIPv6(_ThreadingHTTPServer):
    address_family = socket.AF_INET6


class _RequestHandler(http.server.BaseHTTPRequestHandler):
    """只做协议层的事，业务全部交给 :class:`BridgeApp`。"""

    server_version = "cn-desktop-bridge/" + __version__
    sys_version = ""
    protocol_version = "HTTP/1.1"
    app = None

    # -- 日志交给统一 logger ----------------------------------------------

    def log_request(self, code="-", size="-"):
        return

    def log_error(self, format, *args):  # noqa: A002 - 覆盖标准库签名
        if self.app is not None:
            self.app.logger.debug("HTTP 错误 %s - %s", self.address_string(), format % args)

    def log_message(self, format, *args):  # noqa: A002
        if self.app is not None:
            self.app.logger.debug("%s - %s", self.address_string(), format % args)

    # -- 方法分发 ---------------------------------------------------------

    def do_GET(self):
        self.app.dispatch(self, "GET")

    def do_HEAD(self):
        self.app.dispatch(self, "HEAD")

    def do_POST(self):
        self.app.dispatch(self, "POST")

    def do_PUT(self):
        self.app.dispatch(self, "PUT")

    def do_DELETE(self):
        self.app.dispatch(self, "DELETE")

    def do_OPTIONS(self):
        self.app.dispatch(self, "OPTIONS")


class BridgeApp(object):
    """把配置、执行器、会话、文件、探测拼成一个可服务的应用。"""

    def __init__(self, config, logger=None):
        self.config = config
        self.logger = logger or console.get_logger("server")
        self.version = __version__
        self.name = config.display_name
        self.hostname = socket.gethostname()
        self.started_at = time.time()
        self.listen_host = None
        self.listen_port = None
        self.httpd = None
        self._http_thread = None
        self._stopping = False

        self.audit = AuditLog(
            config.audit_path,
            enabled=config.audit_enabled,
            max_bytes=config.audit_max_bytes,
            backup_count=config.audit_backup_count,
        )
        self.fs = FileSystemApi(
            config.fs_roots,
            max_upload_bytes=config.fs_max_upload_bytes,
            enabled=config.fs_enabled,
            logger=self.logger,
        )
        self.sessions = SessionManager(config, self.logger)
        self.probe = EnvironmentProbe(config, self.logger)
        self.dashboard = Dashboard(self.name, self.version, self.hostname)
        self.guard = CommandGuard(config.command_denylist)
        self.rate = RateLimiter(config.rate_limit_per_minute, 60)
        self.ip_policy = IpPolicy(config.allowed_clients, config.allow_public)
        self.semaphore = threading.BoundedSemaphore(max(1, int(config.max_concurrent_commands)))
        self.discovery = DiscoveryResponder(
            config.discovery_port,
            self._discovery_payload,
            self.logger,
            enabled=config.discovery_enabled,
        )
        self._facts_lock = threading.Lock()
        self._facts_at = 0.0
        self._facts = None
        console.set_quiet(not bool(config.console_requests))

        self.routes = []
        for method, pattern, name, desc, params in ROUTES:
            self.routes.append(
                {
                    "method": method,
                    "pattern": re.compile("^" + re.escape(pattern).replace(r"\{id\}", r"(?P<sid>[A-Za-z0-9_-]+)") + "$"),
                    "name": name,
                    "path": pattern,
                    "description": desc,
                    "params": params,
                }
            )
        if self.ip_policy.invalid:
            self.logger.warning("allowed_clients 中有无法解析的项，已忽略：%s", "、".join(self.ip_policy.invalid))

    # -- 生命周期 ---------------------------------------------------------

    def start_listener(self, host=None, port=None):
        host = self.config.bind_host if host is None else host
        port = int(self.config.port if port is None else port)
        server_cls = _ThreadingHTTPServerIPv6 if ":" in str(host) else _ThreadingHTTPServer

        class Handler(_RequestHandler):
            pass

        Handler.app = self
        try:
            httpd = server_cls((host, port), Handler)
        except OSError as exc:
            raise ApiError(
                500,
                "bind_failed",
                "无法监听 {0}:{1}（{2}）".format(host, port, exc),
                hint="端口被占用时换一个 --port，或用 ss -lntp 查占用进程",
            )
        self.httpd = httpd
        bound = httpd.server_address
        self.listen_host = bound[0]
        self.listen_port = bound[1]
        return self.listen_host, self.listen_port

    def start(self):
        if self.httpd is None:
            self.start_listener()
        self.sessions.start()
        try:
            self.discovery.start()
        except Exception:  # noqa: BLE001 - 发现服务失败不影响主服务
            self.logger.exception("局域网发现启动失败")
        self._http_thread = threading.Thread(target=self.httpd.serve_forever, name="http", kwargs={"poll_interval": 0.3})
        self._http_thread.daemon = True
        self._http_thread.start()
        self.audit.event(
            "start",
            name=self.name,
            listen="{0}:{1}".format(self.listen_host, self.listen_port),
            version=self.version,
            pid=os.getpid(),
        )
        return self

    def stop(self):
        if self._stopping:
            return
        self._stopping = True
        try:
            self.audit.event("stop", pid=os.getpid())
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.httpd is not None:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:  # noqa: BLE001
            self.logger.exception("关闭 HTTP 服务失败")
        try:
            self.discovery.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sessions.stop()
        except Exception:  # noqa: BLE001
            pass
        self.audit.close()

    # -- 分发 -------------------------------------------------------------

    def dispatch(self, handler, method):
        started = time.monotonic()
        request_id = uuid.uuid4().hex[:12]
        ctx = Context(handler, method, request_id, started)
        try:
            ctx.parse_target()
            ctx.client = client_ip(
                handler.client_address[0] if handler.client_address else "",
                handler.headers,
                self.config.trust_forwarded_for,
            )
            route = self._match(method, ctx.path)
            if route is None and method != "OPTIONS":
                other = self._match_any(ctx.path)
                if other is not None:
                    raise ApiError(
                        405,
                        "method_not_allowed",
                        "该路径不支持 {0} 方法".format(method),
                        hint="可用方法：{0}".format("、".join(sorted({item["method"] for item in other}))),
                    )
                raise not_found(
                    "接口不存在：{0}".format(ctx.path),
                    code="endpoint_not_found",
                    hint="GET /help 查看全部接口",
                )
            ctx.action = route["name"] if route is not None else "preflight"
            ctx.params = (route.get("params") or {}) if route is not None else {}

            self._check_network(ctx)
            if method == "OPTIONS":
                self._send_preflight(ctx)
                return

            result = getattr(self, "h_" + route["name"])(ctx)
            if result is not None and not ctx.responded:
                if isinstance(result, dict):
                    result.setdefault("ok", True)
                self.send_json(ctx, 200, result)
        except ApiError as exc:
            ctx.error = exc.code
            if not ctx.responded:
                try:
                    self._send_api_error(ctx, exc)
                except (BrokenPipeError, ConnectionResetError):
                    ctx.status = exc.status
            else:
                ctx.status = exc.status
        except (BrokenPipeError, ConnectionResetError):
            ctx.error = "client_disconnected"
            ctx.status = 499
            if ctx.command:
                ctx.stopped_reason = "client_closed"
        except Exception as exc:  # noqa: BLE001 - 兜底，避免线程静默死掉
            self.logger.exception("处理请求失败：%s %s", method, ctx.path)
            ctx.error = "internal_error"
            if not ctx.responded:
                self._send_api_error(ctx, ApiError(500, "internal_error", "服务端内部错误：{0}".format(exc)))
            else:
                ctx.status = 500
        finally:
            self._record(ctx, started)

    def _match(self, method, path):
        # HEAD 复用 GET 的路由，只是不回响应体
        lookup = "GET" if method == "HEAD" else method
        for route in self.routes:
            if route["method"] != lookup:
                continue
            match = route["pattern"].match(path)
            if match:
                route = dict(route)
                route["params"] = match.groupdict()
                return route
        return None

    def _match_any(self, path):
        found = []
        for route in self.routes:
            if route["pattern"].match(path):
                found.append(route)
        return found or None

    # -- 访问控制 ---------------------------------------------------------

    def _check_network(self, ctx):
        allowed, reason = self.ip_policy.check(ctx.client)
        if not allowed:
            raise forbidden(
                "来源地址不允许访问：{0}（{1}）".format(ctx.client, reason),
                code="ip_not_allowed",
                hint="在配置 allowed_clients 中加入该地址，或改成 [\"*\"] 取消来源限制",
            )
        allowed, retry_after, _ = self.rate.check(ctx.client)
        if not allowed:
            raise too_many_requests(
                "请求过于频繁，请 {0} 秒后重试".format(retry_after),
                code="rate_limited",
                hint="调整配置 rate_limit_per_minute",
            )

    # -- 响应 -------------------------------------------------------------

    def _base_headers(self, ctx):
        headers = {
            "X-Request-Id": ctx.request_id,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        origins = self.config.cors_origins
        if origins:
            origin = ctx.handler.headers.get("Origin")
            if origin and ("*" in origins or origin in origins):
                headers["Access-Control-Allow-Origin"] = origin
                headers["Vary"] = "Origin"
                headers["Access-Control-Allow-Headers"] = "Content-Type"
                headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        return headers

    def send_json(self, ctx, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        merged = {"Content-Type": "application/json; charset=utf-8"}
        merged.update(headers or {})
        self._send_bytes(ctx, status, body, merged)

    def _send_bytes(self, ctx, status, body, headers):
        handler = ctx.handler
        ctx.status = status
        ctx.bytes_out = len(body)
        final = self._base_headers(ctx)
        final.update(headers or {})
        try:
            handler.send_response(status)
            for key, value in final.items():
                handler.send_header(key, value)
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            if ctx.method != "HEAD" and body:
                handler.wfile.write(body)
                handler.wfile.flush()
            ctx.responded = True
        except (BrokenPipeError, ConnectionResetError):
            ctx.responded = True
            raise

    def _send_api_error(self, ctx, exc):
        payload = {"ok": False, "error": exc.to_dict(), "request_id": ctx.request_id}
        headers = {}
        if exc.status == 401:
            headers["WWW-Authenticate"] = 'Bearer realm="cn-desktop-bridge"'
        if exc.status == 429:
            headers["Retry-After"] = "30"
        self.send_json(ctx, exc.status, payload, headers)

    def _send_preflight(self, ctx):
        headers = self._base_headers(ctx)
        origins = self.config.cors_origins
        origin = ctx.handler.headers.get("Origin")
        if not origins or not origin or ("*" not in origins and origin not in origins):
            raise forbidden("未配置 CORS 来源", code="cors_denied")
        ctx.bytes_out = 0
        ctx.status = 204
        try:
            ctx.handler.send_response(204)
            for key, value in headers.items():
                ctx.handler.send_header(key, value)
            ctx.handler.send_header("Content-Length", "0")
            ctx.handler.end_headers()
            ctx.responded = True
        except (BrokenPipeError, ConnectionResetError):
            ctx.responded = True
            raise

    # -- 审计 -------------------------------------------------------------

    def _record(self, ctx, started):
        duration_ms = int((time.monotonic() - started) * 1000)
        status = ctx.status or 200
        if ctx.action in ("exec", "stream", "batch") and ctx.command is not None:
            self.audit.request(
                rid=ctx.request_id,
                client=ctx.client,
                method=ctx.method,
                path=ctx.path,
                status=status,
                duration_ms=duration_ms,
                bytes_out=ctx.bytes_out,
                action=ctx.action,
                command=ctx.command,
                exit_code=ctx.exit_code,
                stopped_reason=ctx.stopped_reason,
                error=ctx.error,
                user_agent=(ctx.handler.headers.get("User-Agent") or "")[:200],
            )
        else:
            self.audit.request(
                rid=ctx.request_id,
                client=ctx.client,
                method=ctx.method,
                path=ctx.path,
                status=status,
                duration_ms=duration_ms,
                bytes_out=ctx.bytes_out,
                action=ctx.action,
                error=ctx.error,
                user_agent=(ctx.handler.headers.get("User-Agent") or "")[:200],
            )
        level = self.logger.debug if status < 400 else self.logger.info
        level(
            "%s %s %s -> %s (%d ms, %s)",
            ctx.client,
            ctx.method,
            ctx.path,
            status,
            duration_ms,
            human_bytes(ctx.bytes_out),
        )
        # 窗口流水：每个请求一行，命令类请求带命令正文与输出预览
        show_details = bool(self.config.console_commands)
        summary = None
        preview = None
        if show_details and ctx.command:
            summary = "命令: " + str(ctx.command)
        elif show_details and ctx.summary:
            summary = ctx.summary
        if show_details:
            preview = ctx.preview
        detail = ctx.detail
        if detail is None and ctx.error:
            detail = "错误: {0}".format(ctx.error)
        if detail is None and ctx.bytes_out and ctx.path not in ("/health", "/info", "/help", "/", "/favicon.ico"):
            detail = "{0} 字节".format(ctx.bytes_out)
        console.access(
            ctx.client,
            ctx.method,
            ctx.path,
            status,
            duration_ms,
            summary=summary,
            detail=detail,
            preview=preview,
            preview_lines=self.config.console_output_preview_lines,
            preview_chars=self.config.console_output_preview_chars,
            error=status >= 400,
        )

    # -- 公共信息 ---------------------------------------------------------

    def _discovery_payload(self):
        return build_reply(
            self.name,
            self.version,
            self.listen_port or self.config.port,
            self.hostname,
            self._os_family_quick(),
        )

    def _os_family_quick(self):
        try:
            facts = self._get_facts(allow_failure=True)
            if facts:
                described = knowledge.describe(facts["os_release"], facts["tools"], facts["session"])
                return described["family"]
        except Exception:  # noqa: BLE001
            pass
        return None

    def _get_facts(self, refresh=False, allow_failure=False):
        """轻量系统事实（带 30 秒缓存），供 /cheatsheet 与发现应答使用。"""
        now = time.monotonic()
        with self._facts_lock:
            if self._facts is not None and not refresh and now - self._facts_at < 30:
                return self._facts
        try:
            facts = self.probe.collect_facts(timeout=8)
        except Exception:  # noqa: BLE001
            if allow_failure:
                return None
            raise
        with self._facts_lock:
            self._facts = facts
            self._facts_at = time.monotonic()
        return facts

    @property
    def uptime_seconds(self):
        return round(time.time() - self.started_at, 1)

    def _lan_urls(self):
        from .util import format_host_port, usable_lan_ipv4_list

        port = self.listen_port or self.config.port
        urls = []
        for address in usable_lan_ipv4_list():
            urls.append("http://{0}".format(format_host_port(address, port)))
        return urls

    # -- 端点：基础 -------------------------------------------------------

    def h_health(self, ctx):
        return {
            "ok": True,
            "status": "ok",
            "service": "cn-desktop-bridge",
            "name": self.name,
            "version": self.version,
            "hostname": self.hostname,
            "platform": "linux" if os.name == "posix" else os.name,
            "uptime_s": self.uptime_seconds,
            "started_at": now_iso(self.started_at),
            "time": now_iso(),
        }

    def h_dashboard(self, ctx):
        if not self.config.dashboard_enabled:
            raise not_found("仪表盘已关闭", code="dashboard_disabled")
        body = self.dashboard.render().encode("utf-8")
        self._send_bytes(
            ctx,
            200,
            body,
            {
                "Content-Type": "text/html; charset=utf-8",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'",
            },
        )
        return None

    def h_favicon(self, ctx):
        self._send_bytes(ctx, 200, Favicon.BODY, {"Content-Type": Favicon.CONTENT_TYPE, "Cache-Control": "public, max-age=86400"})
        return None

    def h_help(self, ctx):
        endpoints = []
        for route in self.routes:
            endpoints.append(
                {
                    "method": route["method"],
                    "path": route["path"],
                    "description": route["description"],
                    "params": route["params"],
                }
            )
        return {
            "ok": True,
            "service": "cn-desktop-bridge",
            "version": self.version,
            "auth": "无（默认不限制来源，可用 allowed_clients 收紧）",
            "response_format": "成功 {\"ok\": true, ...}；失败 {\"ok\": false, \"error\": {code, message, hint}}",
            "endpoints": endpoints,
        }

    def h_info(self, ctx):
        return {
            "ok": True,
            "service": "cn-desktop-bridge",
            "name": self.name,
            "version": self.version,
            "hostname": self.hostname,
            "platform": "linux" if os.name == "posix" else os.name,
            "python": "{0}.{1}.{2}".format(*sys.version_info[:3]),
            "pid": os.getpid(),
            "user": self._current_user(),
            "is_root": self._is_root(),
            "os_family": self._os_family_quick(),
            "listen": "{0}:{1}".format(self.listen_host or self.config.bind_host, self.listen_port or self.config.port),
            "urls": self._lan_urls(),
            "started_at": now_iso(self.started_at),
            "uptime_s": self.uptime_seconds,
            "features": {
                "exec": bool(self.config.exec_enabled),
                "stream": bool(self.config.exec_enabled),
                "sessions": bool(self.config.sessions_enabled) and pty_supported(),
                "fs": bool(self.config.fs_enabled),
                "probe": bool(self.config.probe_enabled),
                "dashboard": bool(self.config.dashboard_enabled),
                "discovery": bool(self.config.discovery_enabled and self.config.discovery_port),
            },
            "limits": self.config.summary()["limits"],
            "fs_roots": self.fs.roots_display(),
            "sessions": len(self.sessions.list()),
            "audit": self.audit.stats(),
            "config_path": self.config.path,
        }

    # -- 端点：执行 -------------------------------------------------------

    def h_exec(self, ctx):
        if not self.config.exec_enabled:
            raise unavailable("命令执行已关闭", code="exec_disabled", hint="配置 exec_enabled=true 后重启")
        body = ctx.json()
        command = body.get("command")
        if not isinstance(command, str) or not command.strip():
            raise bad_request("command 必须是非空字符串", code="missing_command")
        timeout = as_int(body.get("timeout"), self.config.default_timeout, 1, self.config.max_timeout)
        ctx.command = command
        ctx.summary = "超时 {0}s · 工作目录 {1}".format(timeout, body.get("cwd") or "~")
        if not self.semaphore.acquire(timeout=3):
            raise too_many_requests(
                "并发命令已达上限（{0}）".format(self.config.max_concurrent_commands),
                code="too_busy",
                hint="稍后重试，或调大 max_concurrent_commands",
            )
        try:
            result = run_command(
                command,
                timeout=timeout,
                cwd=body.get("cwd"),
                shell=body.get("shell") or self.config.shell,
                login=as_bool(body.get("login"), self.config.login_shell),
                env=body.get("env") if isinstance(body.get("env"), dict) else None,
                stdin_data=body.get("stdin"),
                max_output_bytes=as_int(body.get("max_output_bytes"), self.config.max_output_bytes, 4096, 67108864),
                encoding=body.get("encoding") or "auto",
                guard=self.guard,
            )
        finally:
            self.semaphore.release()
        payload = result.to_dict()
        ctx.exit_code = payload["exit_code"]
        ctx.stopped_reason = payload["stopped_reason"]
        ctx.detail = _result_summary(payload)
        ctx.preview = _result_preview(payload)
        payload["ok"] = True
        return payload

    def h_stream(self, ctx):
        if not self.config.exec_enabled:
            raise unavailable("命令执行已关闭", code="exec_disabled")
        body = {}
        if ctx.method == "POST":
            body = ctx.json()
        command = body.get("command") or ctx.q("command") or ctx.q("cmd")
        if not isinstance(command, str) or not command.strip():
            raise bad_request("command 必须是非空字符串", code="missing_command")
        timeout = as_int(body.get("timeout") or ctx.q("timeout"), self.config.default_timeout, 1, self.config.max_timeout)
        ctx.command = command
        ctx.summary = "流式 · 超时 {0}s".format(timeout)
        stream = SSEStream(ctx.handler, ctx.request_id).open()
        stream.start_keepalive()
        ctx.responded = True
        ctx.status = 200
        decoder_out = codecs.getincrementaldecoder("utf-8")("replace")
        decoder_err = codecs.getincrementaldecoder("utf-8")("replace")
        stream.event(
            "start",
            {
                "command": command,
                "timeout": timeout,
                "cwd": body.get("cwd") or ctx.q("cwd"),
                "shell": body.get("shell") or self.config.shell,
                "request_id": ctx.request_id,
            },
        )

        def on_out(chunk):
            text = decoder_out.decode(chunk)
            if text:
                stream.event("stdout", {"data": text})

        def on_err(chunk):
            text = decoder_err.decode(chunk)
            if text:
                stream.event("stderr", {"data": text})

        if not self.semaphore.acquire(timeout=3):
            stream.event("error", {"code": "too_busy", "message": "并发命令已达上限"})
            stream.event("end", {})
            stream.finish()
            return None
        try:
            try:
                result = run_command(
                    command,
                    timeout=timeout,
                    cwd=body.get("cwd") or ctx.q("cwd"),
                    shell=body.get("shell") or self.config.shell,
                    login=as_bool(body.get("login"), self.config.login_shell),
                    env=body.get("env") if isinstance(body.get("env"), dict) else None,
                    stdin_data=body.get("stdin"),
                    max_output_bytes=as_int(body.get("max_output_bytes"), self.config.max_output_bytes, 4096, 67108864),
                    encoding=body.get("encoding") or "auto",
                    on_stdout=on_out,
                    on_stderr=on_err,
                    stop_event=stream.stop_event,
                    guard=self.guard,
                )
            except ApiError as exc:
                stream.event("error", exc.to_dict())
                stream.event("end", {})
                stream.finish()
                ctx.exit_code = -1
                ctx.error = exc.code
                return None
            except Exception as exc:  # noqa: BLE001 - 已开流，只能把错误写进事件里
                self.logger.exception("流式执行异常")
                stream.event("error", {"code": "internal_error", "message": str(exc)})
                stream.event("end", {})
                stream.finish()
                ctx.exit_code = -1
                ctx.error = "internal_error"
                return None
            tail_out = decoder_out.decode(b"", final=True)
            tail_err = decoder_err.decode(b"", final=True)
            if tail_out:
                stream.event("stdout", {"data": tail_out})
            if tail_err:
                stream.event("stderr", {"data": tail_err})
            payload = result.to_dict()
            ctx.exit_code = payload["exit_code"]
            ctx.stopped_reason = payload["stopped_reason"]
            stream.event(
                "exit",
                {
                    "exit_code": payload["exit_code"],
                    "duration_ms": payload["duration_ms"],
                    "timed_out": payload["timed_out"],
                    "truncated": payload["truncated"],
                    "stopped_reason": payload["stopped_reason"],
                    "stdout_bytes": payload["stdout_bytes"],
                    "stderr_bytes": payload["stderr_bytes"],
                },
            )
            stream.event("end", {})
            stream.finish()
            ctx.detail = _result_summary(payload)
            ctx.preview = _result_preview(payload)
            return None
        finally:
            self.semaphore.release()

    def h_batch(self, ctx):
        if not self.config.exec_enabled:
            raise unavailable("命令执行已关闭", code="exec_disabled")
        body = ctx.json()
        items = body.get("commands")
        if not isinstance(items, list) or not items:
            raise bad_request("commands 必须是非空数组", code="missing_commands")
        if len(items) > 20:
            raise bad_request("一次最多 20 条命令", code="too_many_commands", hint="拆成多次 /batch 调用")
        results = []
        default_timeout = as_int(body.get("timeout"), self.config.default_timeout, 1, self.config.max_timeout)
        for index, item in enumerate(items):
            if isinstance(item, dict):
                command = item.get("command")
                name = item.get("name") or "cmd{0}".format(index + 1)
                item_timeout = as_int(item.get("timeout"), default_timeout, 1, self.config.max_timeout)
                cwd = item.get("cwd")
            else:
                command, name, item_timeout, cwd = item, "cmd{0}".format(index + 1), default_timeout, None
            if not isinstance(command, str) or not command.strip():
                results.append({"name": name, "ok": False, "error": {"code": "invalid_command", "message": "命令为空"}})
                continue
            if not self.semaphore.acquire(timeout=5):
                results.append({"name": name, "ok": False, "error": {"code": "too_busy", "message": "并发命令已达上限"}})
                continue
            try:
                result = run_command(
                    command,
                    timeout=item_timeout,
                    cwd=cwd,
                    shell=self.config.shell,
                    login=self.config.login_shell,
                    max_output_bytes=self.config.max_output_bytes,
                    guard=self.guard,
                )
                payload = result.to_dict()
                payload.update({"ok": True, "name": name})
                results.append(payload)
            except ApiError as exc:
                results.append({"name": name, "ok": False, "error": exc.to_dict()})
            finally:
                self.semaphore.release()
        succeeded = sum(1 for item in results if item.get("ok"))
        ctx.command = None
        ctx.summary = "批量: {0} 条命令".format(len(results))
        ctx.detail = "成功 {0} 条 / 失败 {1} 条".format(succeeded, len(results) - succeeded)
        lines = []
        for item in results:
            if item.get("ok"):
                lines.append("{0} -> exit={1}".format(item.get("name"), item.get("exit_code")))
            else:
                lines.append("{0} -> 失败: {1}".format(item.get("name"), (item.get("error") or {}).get("message")))
        ctx.preview = "\n".join(lines)
        return {"ok": True, "count": len(results), "results": results}

    # -- 端点：会话 -------------------------------------------------------

    def h_sessions_list(self, ctx):
        sessions = self.sessions.list()
        ctx.summary = "列出会话"
        ctx.detail = "共 {0} 个（平台支持 PTY: {1}）".format(len(sessions), "是" if pty_supported() else "否")
        return {"ok": True, "supported": pty_supported(), "count": len(sessions), "sessions": sessions}

    def h_sessions_create(self, ctx):
        body = ctx.json()
        session = self.sessions.create(
            shell=body.get("shell"),
            cwd=body.get("cwd") or ctx.q("cwd"),
            env=body.get("env") if isinstance(body.get("env"), dict) else None,
            cols=as_int(body.get("cols"), 120, 20, 400),
            rows=as_int(body.get("rows"), 32, 5, 200),
            name=str(body.get("name") or ""),
        )
        info = session.info()
        info["ok"] = True
        info["hint"] = "先 write 一条命令（结尾加 \\n），再 read?cursor=0 读输出；sudo 提示密码时用 write 送入密码"
        ctx.summary = "新建交互会话"
        ctx.detail = "id={0} · pid={1} · {2}".format(info.get("id"), info.get("pid"), info.get("shell"))
        return info

    def h_sessions_get(self, ctx):
        session = self.sessions.get(ctx.params.get("sid"))
        info = session.info()
        info["ok"] = True
        ctx.summary = "会话详情"
        ctx.detail = "id={0} · {1} · 游标 {2}".format(info.get("id"), "在线" if info.get("alive") else "已退出", info.get("cursor"))
        return info

    def h_sessions_write(self, ctx):
        session = self.sessions.get(ctx.params.get("sid"))
        body = ctx.json()
        data = body.get("data")
        if data is None:
            raise bad_request("data 不能为空", code="missing_data", hint="例如 {\"data\": \"ls -l\\n\"}")
        if isinstance(data, str) and as_bool(body.get("enter"), False):
            data += "\n"
        written = session.write(data)
        # 输入内容可能包含密码，窗口里只显示长度不显示正文
        ctx.summary = "向会话 {0} 写入输入".format(session.id)
        ctx.detail = "{0} 字节（内容不显示）".format(written)
        return {"ok": True, "id": session.id, "bytes": written, "cursor": session.buffer.total}

    def h_sessions_read(self, ctx):
        session = self.sessions.get(ctx.params.get("sid"))
        cursor = ctx.q("cursor")
        cursor_value = None if cursor in (None, "", "now") else as_int(cursor, 0, 0)
        result = session.read(
            cursor=cursor_value,
            max_bytes=as_int(ctx.q("max"), 65536, 1, 1048576),
            wait=as_int(ctx.q("wait"), 0, 0, 60),
            strip=self._strip_default(ctx),
        )
        result["ok"] = True
        text = result.get("data") or ""
        ctx.summary = "读取会话 {0}".format(session.id)
        ctx.detail = "{0} 字节 · 游标 {1} · {2}".format(
            len(text.encode("utf-8")), result.get("cursor"), "在线" if result.get("alive") else "已退出"
        )
        ctx.preview = text if len(text) <= 4000 else None
        return result

    def h_sessions_interrupt(self, ctx):
        session = self.sessions.get(ctx.params.get("sid"))
        session.interrupt()
        ctx.summary = "中断会话 {0}（Ctrl+C）".format(session.id)
        return {"ok": True, "id": session.id, "interrupted": True}

    def h_sessions_resize(self, ctx):
        session = self.sessions.get(ctx.params.get("sid"))
        body = ctx.json()
        result = session.resize(as_int(body.get("cols"), session.cols, 20, 400), as_int(body.get("rows"), session.rows, 5, 200))
        result.update({"ok": True, "id": session.id})
        ctx.summary = "调整会话 {0} 窗口".format(session.id)
        ctx.detail = "{0}x{1}".format(result.get("cols"), result.get("rows"))
        return result

    def h_sessions_close(self, ctx):
        result = self.sessions.close(ctx.params.get("sid"))
        result["ok"] = True
        ctx.summary = "关闭会话 {0}".format(result.get("id"))
        return result

    # -- 端点：探测/知识 --------------------------------------------------

    def h_probe(self, ctx):
        if not self.config.probe_enabled:
            raise unavailable("环境探测已关闭", code="probe_disabled")
        level = ctx.q("level", "basic")
        raw = ctx.q_bool("raw", False) or ctx.q("raw") in ("1", "true", "yes")
        result = self.probe.collect(level=level, raw=raw)
        result["ok"] = True
        result["bridge"] = {
            "version": self.version,
            "user": self._current_user(),
            "is_root": self._is_root(),
            "listen": "{0}:{1}".format(self.listen_host or self.config.bind_host, self.listen_port or self.config.port),
        }
        system = result.get("system") or {}
        os_info = system.get("os") or {}
        ctx.summary = "环境探测（{0}）".format(level)
        ctx.detail = "{0} · {1} · {2}/{3}".format(
            os_info.get("pretty_name") or os_info.get("name") or "未知系统",
            system.get("arch") or "?",
            os_info.get("family") or "?",
            os_info.get("package_manager") or "?",
        )
        notes = result.get("notes") or []
        if notes:
            ctx.preview = "\n".join(notes[:4])
        return result

    def h_cheatsheet(self, ctx):
        facts = self._get_facts(refresh=ctx.q_bool("refresh", False))
        described = knowledge.describe(facts["os_release"], facts["tools"], facts["session"])
        sheet = knowledge.build_cheatsheet(
            described["family"],
            described["vendor"],
            described["desktop"],
            facts["tools"],
            facts["files"],
            task_id=ctx.q("task"),
        )
        sheet["notes"] = knowledge.build_notes(described, facts["os_release"], None, None)
        sheet["ok"] = True
        sheet["detected_from"] = {
            "os_release": facts["os_release"],
            "tools_count": len(facts["tools"]),
            "session": facts["session"],
        }
        if ctx.q("task") and not sheet["tasks"]:
            raise not_found("没有这个任务：{0}".format(ctx.q("task")), code="task_not_found")
        ctx.summary = "命令速查" + ("（{0}）".format(ctx.q("task")) if ctx.q("task") else "")
        ctx.detail = "{0} 个任务 · {1} / {2} / {3}".format(
            len(sheet["tasks"]), sheet.get("family_label"), sheet.get("vendor_label"), sheet.get("desktop_label")
        )
        return sheet

    # -- 端点：文件 -------------------------------------------------------

    def h_fs_list(self, ctx):
        result = self.fs.list_dir(
            ctx.q("path", "~"),
            show_hidden=ctx.q_bool("hidden", True),
            limit=as_int(ctx.q("limit"), 2000, 1, 10000),
        )
        ctx.summary = "列目录: {0}".format(result.get("path"))
        ctx.detail = "{0} 个条目".format(result.get("count"))
        return result

    def h_fs_stat(self, ctx):
        result = self.fs.stat(ctx.q("path", "~"))
        ctx.summary = "查看路径: {0}".format(result.get("path"))
        ctx.detail = "{0} · {1} 字节 · 权限 {2}".format(result.get("type"), result.get("size"), result.get("mode"))
        return result

    def h_fs_get(self, ctx):
        handle, size, real, mime = self.fs.open_read(ctx.q("path", "~"))
        ctx.summary = "下载: {0}".format(real)
        ctx.detail = "{0} 字节".format(size)
        try:
            ctx.status = 200
            handler = ctx.handler
            handler.send_response(200)
            headers = self._base_headers(ctx)
            headers.update(
                {
                    "Content-Type": mime,
                    "Content-Length": str(size),
                    "Content-Disposition": _content_disposition(real),
                }
            )
            for key, value in headers.items():
                handler.send_header(key, value)
            handler.end_headers()
            ctx.responded = True
            sent = 0
            if ctx.method != "HEAD":
                while True:
                    chunk = handle.read(256 * 1024)
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
                    sent += len(chunk)
                handler.wfile.flush()
            ctx.bytes_out = sent
        except (BrokenPipeError, ConnectionResetError):
            ctx.error = "client_disconnected"
        finally:
            handle.close()
        return None

    def h_fs_put(self, ctx):
        path = ctx.q("path") or ctx.q("name")
        if not path:
            raise bad_request("缺少 path 参数", code="missing_path", hint="PUT /fs/put?path=~/a.deb + 请求体")
        mode_text = ctx.q("mode")
        try:
            mode = int(str(mode_text), 8) if mode_text else 0o644
        except ValueError:
            raise bad_request("mode 必须是八进制，例如 644", code="invalid_mode")
        read, length, consumed = ctx.body_stream(self.fs.max_upload_bytes)
        result = self.fs.save_stream(
            path,
            read,
            length,
            mode=mode,
            make_dirs=ctx.q_bool("mkdir", False),
            append=ctx.q_bool("append", False),
        )
        result.update({"ok": True, "source_bytes": length, "received_bytes": consumed()})
        ctx.summary = "上传: {0}".format(result["path"])
        ctx.detail = "{0} 字节 · 权限 {1}".format(result["bytes"], oct(mode))
        return result

    def h_fs_mkdir(self, ctx):
        body = ctx.json()
        path = body.get("path") or ctx.q("path")
        if not path:
            raise bad_request("缺少 path", code="missing_path")
        mode = body.get("mode")
        try:
            mode_value = int(str(mode), 8) if mode is not None else 0o755
        except ValueError:
            raise bad_request("mode 必须是八进制", code="invalid_mode")
        result = self.fs.mkdir(path, parents=as_bool(body.get("parents"), True), mode=mode_value)
        result["ok"] = True
        ctx.summary = "创建目录: {0}".format(result.get("path"))
        return result

    def h_fs_rm(self, ctx):
        body = ctx.json()
        path = body.get("path") or ctx.q("path")
        if not path:
            raise bad_request("缺少 path", code="missing_path")
        result = self.fs.remove(path, recursive=as_bool(body.get("recursive"), False))
        result["ok"] = True
        ctx.summary = "删除{0}: {1}".format("（递归）" if body.get("recursive") else "", result.get("path"))
        return result

    def h_audit_tail(self, ctx):
        lines = as_int(ctx.q("lines"), 50, 1, 1000)
        records = self.audit.tail(lines)
        ctx.summary = "查看审计日志"
        ctx.detail = "返回 {0} 行".format(len(records))
        return {"ok": True, "lines": records}

    # -- 小工具 -----------------------------------------------------------

    def _strip_default(self, ctx):
        value = ctx.q("strip")
        if value is None:
            return True
        return as_bool(value, True)

    @staticmethod
    def _current_user():
        try:
            import getpass

            return getpass.getuser()
        except Exception:  # noqa: BLE001
            return os.environ.get("USER") or "unknown"

    @staticmethod
    def _is_root():
        try:
            return os.geteuid() == 0
        except AttributeError:  # pragma: no cover - Windows
            return False


def _result_summary(payload):
    """窗口里那行「结果如何」。"""
    exit_code = payload.get("exit_code")
    stopped = payload.get("stopped_reason") or "completed"
    detail = "退出码 {0} · {1}ms · {2}".format(exit_code, payload.get("duration_ms", 0), stopped)
    if payload.get("timed_out"):
        detail += " · 已超时"
    if payload.get("truncated"):
        detail += " · 输出已截断"
    detail += " · stdout {0}B / stderr {1}B".format(payload.get("stdout_bytes", 0), payload.get("stderr_bytes", 0))
    return detail


def _result_preview(payload):
    """窗口里的输出预览：stdout 在前，stderr 在后。"""
    parts = []
    stdout = (payload.get("stdout") or "").strip("\n")
    stderr = (payload.get("stderr") or "").strip("\n")
    if stdout:
        parts.append(stdout)
    if stderr:
        parts.append("[stderr]\n" + stderr)
    if not parts:
        return "（无输出）"
    return "\n".join(parts)


def _content_disposition(path):
    """RFC 5987 编码的文件名，中文/空格都不会让 curl 存成乱码。"""
    import urllib.parse

    name = os.path.basename(path.rstrip(os.sep)) or "download"
    ascii_name = "".join(char if 32 <= ord(char) < 127 and char not in '"\\' else "_" for char in name)
    if not ascii_name or ascii_name.strip("_") == "":
        ascii_name = "download"
    quoted = urllib.parse.quote(name, safe="")
    return "attachment; filename=\"{0}\"; filename*=UTF-8''{1}".format(ascii_name, quoted)
