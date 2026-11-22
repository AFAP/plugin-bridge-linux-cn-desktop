# -*- coding: utf-8 -*-
"""持久 PTY 会话：给 AI 一个「真正的终端」。

一次性 ``/exec`` 适合跑非交互命令；但国产系统上很多活儿必须交互：

* ``sudo`` 要输密码；
* 安装器/配置向导会问 y/n；
* ``top``、``vim``、``systemctl edit`` 这类 TUI 程序。

做法和 tmux 类似：服务端 ``fork`` 一个挂在伪终端上的 shell，把输出写进
环形缓冲区，客户端用**绝对游标**读取，因此断线重连不会丢数据、也不会重复。

非 POSIX 平台（仅本机开发用）不支持 PTY，创建会话会返回明确的错误。
"""

import errno
import os
import select
import struct
import subprocess
import threading
import time
import uuid

from .errors import ApiError, bad_request, not_found, unavailable
from .runner import build_env, resolve_cwd, resolve_shell
from .util import clamp, now_iso, strip_ansi

try:  # POSIX 专有
    import fcntl
    import pty
    import termios

    _PTY_AVAILABLE = True
except ImportError:  # pragma: no cover - Windows 开发环境
    fcntl = None
    pty = None
    termios = None
    _PTY_AVAILABLE = False


DEFAULT_COLS = 120
DEFAULT_ROWS = 32
MAX_READ_BYTES = 1048576


def pty_supported():
    """当前平台是否支持 PTY 会话。"""
    return _PTY_AVAILABLE


# ---------------------------------------------------------------------------
# 输出环形缓冲
# ---------------------------------------------------------------------------


class OutputBuffer(object):
    """线程安全的字节环形缓冲，使用「绝对游标」定位。

    ``total`` 是累计写入的字节数，也是游标的上界；缓冲区只保留最近
    ``max_bytes`` 字节，更早的部分通过 ``dropped`` 告诉调用方。
    """

    def __init__(self, max_bytes=1024 * 1024):
        self.max_bytes = max(4096, int(max_bytes))
        self._buf = bytearray()
        self._start = 0  # 缓冲区首个字节的绝对偏移
        self._total = 0
        self._closed = False
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)

    # -- 读属性 -----------------------------------------------------------

    @property
    def total(self):
        with self._lock:
            return self._total

    @property
    def start(self):
        with self._lock:
            return self._start

    @property
    def closed(self):
        with self._lock:
            return self._closed

    def __len__(self):
        return self.total

    # -- 写 ---------------------------------------------------------------

    def append(self, data):
        if not data:
            return
        with self._condition:
            self._buf.extend(data)
            self._total += len(data)
            overflow = len(self._buf) - self.max_bytes
            if overflow > 0:
                del self._buf[:overflow]
                self._start += overflow
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    # -- 读 ---------------------------------------------------------------

    def read(self, cursor=None, max_bytes=65536, timeout=0.0):
        """读取数据。

        返回 ``(data, next_cursor, dropped, has_more)``：

        * ``cursor`` 为 ``None`` 时表示「只看从现在开始的新输出」；
        * ``dropped`` 表示请求的游标已被缓冲区淘汰的字节数；
        * ``has_more`` 表示缓冲区里还有没取完的内容。
        """
        limit = clamp(int(max_bytes or 65536), 1, MAX_READ_BYTES)
        deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
        with self._condition:
            if cursor is None:
                cursor = self._total
            cursor = max(0, int(cursor))
            while True:
                if self._total > cursor or self._closed:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(min(remaining, 0.5))
            dropped = 0
            if cursor < self._start:
                dropped = self._start - cursor
                cursor = self._start
            if cursor > self._total:
                cursor = self._total
            end = min(self._total, cursor + limit)
            data = bytes(self._buf[cursor - self._start:end - self._start])
            return data, end, dropped, end < self._total


# ---------------------------------------------------------------------------
# PTY 会话
# ---------------------------------------------------------------------------


def _set_winsize(fd, rows, cols):
    if not _PTY_AVAILABLE:
        return
    try:
        packed = struct.pack("HHHH", int(rows), int(cols), 0, 0)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, packed)
    except (OSError, ValueError, struct.error):
        pass


class PtySession(object):
    """一个挂载了 shell 的伪终端。"""

    def __init__(self, session_id, shell_spec, cwd, env, cols, rows, buffer_bytes, name=""):
        self.id = session_id
        self.shell = shell_spec
        self.cwd = cwd
        self.env = env
        self.cols = clamp(int(cols or DEFAULT_COLS), 20, 400)
        self.rows = clamp(int(rows or DEFAULT_ROWS), 5, 200)
        self.name = name or ""
        self.created_at = now_iso()
        self.created_ts = time.time()
        self.last_activity = time.monotonic()
        self.buffer = OutputBuffer(buffer_bytes)
        self._master = None
        self._proc = None
        self._reader = None
        self._closing = False
        self._lock = threading.Lock()

    # -- 生命周期 ---------------------------------------------------------

    def start(self):
        if not _PTY_AVAILABLE:
            raise unavailable(
                "当前平台不支持 PTY 会话",
                code="pty_unsupported",
                hint="会话功能只在 Linux（UOS/麒麟等）上可用；本机 Windows 仅用于开发自测",
            )
        master, slave = pty.openpty()
        _set_winsize(slave, self.rows, self.cols)
        # 交互会话：``bash -i``（登录 shell 再加 ``-l``）。必须带 ``-i``，
        # 否则 readline、作业控制、补全都不会生效。
        argv = [self.shell.argv_prefix[0]]
        if "-l" in self.shell.argv_prefix:
            argv.append("-l")
        argv.append("-i")

        def _child_setup():  # pragma: no cover - 子进程内执行
            os.setsid()
            try:
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            except OSError:
                pass

        try:
            self._proc = subprocess.Popen(
                argv,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=self.cwd,
                env=self.env,
                preexec_fn=_child_setup,
                close_fds=True,
            )
        except OSError as exc:
            os.close(master)
            try:
                os.close(slave)
            except OSError:
                pass
            raise unavailable("无法启动交互 shell：{0}".format(exc), code="session_spawn_failed")
        finally:
            try:
                os.close(slave)
            except OSError:
                pass

        self._master = master
        try:
            flags = fcntl.fcntl(master, fcntl.F_GETFL)
            fcntl.fcntl(master, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        except OSError:
            pass
        self._reader = threading.Thread(target=self._read_loop, name="pty-" + self.id)
        self._reader.daemon = True
        self._reader.start()
        return self

    def _read_loop(self):
        master = self._master
        while True:
            try:
                ready, _, _ = select.select([master], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not ready:
                if self._proc is not None and self._proc.poll() is not None:
                    # 进程已退出，再读一次把尾巴读完
                    if not self._drain(master):
                        break
                    continue
                continue
            try:
                chunk = os.read(master, 65536)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    continue
                # EIO 表示对端已关闭，属正常收尾
                break
            if not chunk:
                break
            self.buffer.append(chunk)
            self.last_activity = time.monotonic()
        self.buffer.close()

    def _drain(self, master):
        """把内核缓冲里剩余的数据读干净；返回是否读到了东西。"""
        got = False
        while True:
            try:
                chunk = os.read(master, 65536)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    break
                return got
            if not chunk:
                break
            got = True
            self.buffer.append(chunk)
        return got

    # -- 状态 -------------------------------------------------------------

    @property
    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self):
        return self._proc.pid if self._proc is not None else None

    def info(self):
        return {
            "id": self.id,
            "name": self.name,
            "pid": self.pid,
            "shell": self.shell.label,
            "cwd": self.cwd,
            "cols": self.cols,
            "rows": self.rows,
            "alive": self.alive,
            "created_at": self.created_at,
            "cursor": self.buffer.total,
            "idle_seconds": int(max(0, time.monotonic() - self.last_activity)),
        }

    # -- 操作 -------------------------------------------------------------

    def write(self, data):
        if isinstance(data, str):
            payload = data.encode("utf-8")
        else:
            payload = bytes(data or b"")
        if not payload:
            raise bad_request("data 不能为空", code="empty_data")
        with self._lock:
            if self._master is None:
                raise unavailable("会话已关闭", code="session_closed")
            written = 0
            deadline = time.monotonic() + 5.0
            while written < len(payload):
                if time.monotonic() > deadline:
                    raise ApiError(504, "session_write_timeout", "会话写入超时")
                try:
                    size = os.write(self._master, payload[written:])
                    written += size
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        try:
                            select.select([], [self._master], [], 0.2)
                        except (OSError, ValueError):
                            break
                        continue
                    if exc.errno == errno.EIO:
                        raise unavailable("会话已结束（对端关闭）", code="session_closed")
                    raise ApiError(500, "session_write_failed", "会话写入失败：{0}".format(exc))
        self.last_activity = time.monotonic()
        return written

    def interrupt(self):
        """向终端注入 Ctrl+C。"""
        return self.write(b"\x03")

    def resize(self, cols, rows):
        self.cols = clamp(int(cols or self.cols), 20, 400)
        self.rows = clamp(int(rows or self.rows), 5, 200)
        if self._master is not None:
            _set_winsize(self._master, self.rows, self.cols)
        self.last_activity = time.monotonic()
        return {"cols": self.cols, "rows": self.rows}

    def read(self, cursor=None, max_bytes=65536, wait=0.0, strip=True):
        """读取输出，返回 ``dict``（直接可 JSON 化）。"""
        wait = clamp(float(wait or 0.0), 0.0, 60.0)
        started = time.monotonic()
        data, next_cursor, dropped, has_more = self.buffer.read(cursor, max_bytes, wait)
        text = data.decode("utf-8", errors="replace")
        if strip:
            text = strip_ansi(text)
        self.last_activity = time.monotonic()
        return {
            "id": self.id,
            "data": text,
            "cursor": next_cursor,
            "dropped_bytes": dropped,
            "has_more": has_more,
            "alive": self.alive,
            "eof": self.buffer.closed and next_cursor >= self.buffer.total,
            "waited_ms": int((time.monotonic() - started) * 1000),
        }

    def close(self, grace=1.5):
        """结束会话：先 SIGTERM 给整组，再 SIGKILL，最后关闭主端。"""
        with self._lock:
            if self._closing:
                return
            self._closing = True
        proc = self._proc
        master = self._master
        if proc is not None and proc.poll() is None and os.name == "posix":
            try:
                os.killpg(os.getpgid(proc.pid), 15)
            except OSError:
                try:
                    proc.terminate()
                except OSError:
                    pass
            deadline = time.time() + grace
            while time.time() < deadline and proc.poll() is None:
                time.sleep(0.05)
            if proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), 9)
                except OSError:
                    try:
                        proc.kill()
                    except OSError:
                        pass
        if proc is not None:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        if master is not None:
            try:
                os.close(master)
            except OSError:
                pass
            self._master = None
        self.buffer.close()


# ---------------------------------------------------------------------------
# 会话管理
# ---------------------------------------------------------------------------


class SessionManager(object):
    """会话注册表 + 空闲回收。"""

    def __init__(self, config, logger, clock=time.monotonic):
        self.config = config
        self.logger = logger
        self.clock = clock
        self._sessions = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._reaper = None

    # -- 生命周期 ---------------------------------------------------------

    def start(self):
        if self._reaper is None and self.config.session_idle_timeout:
            self._reaper = threading.Thread(target=self._reap_loop, name="session-reaper")
            self._reaper.daemon = True
            self._reaper.start()

    def stop(self):
        self._stop.set()
        self.close_all()

    def _reap_loop(self):
        interval = max(15.0, min(60.0, float(self.config.session_idle_timeout) / 4.0))
        while not self._stop.wait(interval):
            try:
                self.reap()
            except Exception:  # noqa: BLE001 - 回收失败不能影响服务
                self.logger.exception("会话回收异常")

    def reap(self):
        """关闭空闲超时的会话，返回被关闭的会话 id 列表。"""
        limit = float(self.config.session_idle_timeout or 0)
        if limit <= 0:
            return []
        now = self.clock()
        closed = []
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            idle = now - session.last_activity
            if idle > limit:
                self.logger.info("回收空闲会话 %s（空闲 %.0f 秒）", session.id, idle)
                closed.append(session.id)
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    self.logger.exception("关闭会话 %s 失败", session.id)
                with self._lock:
                    self._sessions.pop(session.id, None)
        return closed

    # -- CRUD -------------------------------------------------------------

    def create(self, shell=None, cwd=None, env=None, cols=DEFAULT_COLS, rows=DEFAULT_ROWS, name=""):
        if not _PTY_AVAILABLE:
            raise unavailable(
                "当前平台不支持 PTY 会话",
                code="pty_unsupported",
                hint="会话功能只在 Linux（UOS/麒麟等）上可用；本机 Windows 仅用于开发自测",
            )
        if not self.config.sessions_enabled:
            raise forbidden_sessions()
        with self._lock:
            limit = int(self.config.session_max or 0)
            if limit and len(self._sessions) >= limit:
                raise ApiError(
                    409,
                    "session_limit_reached",
                    "会话数量已达上限（{0}）".format(limit),
                    hint="先关闭不用的会话，或调大配置 session_max",
                )
        spec = resolve_shell(self.config.shell if shell in (None, "", "auto") else shell,
                             login=bool(self.config.login_shell))
        workdir = resolve_cwd(cwd)
        child_env = build_env(env)
        child_env["TERM"] = "xterm-256color"
        session_id = uuid.uuid4().hex[:12]
        session = PtySession(
            session_id,
            spec,
            workdir,
            child_env,
            cols,
            rows,
            self.config.session_buffer_bytes,
            name=name or "",
        )
        session.start()
        with self._lock:
            self._sessions[session_id] = session
        self.logger.info("创建会话 %s（pid=%s，%s）", session_id, session.pid, spec.label)
        return session

    def get(self, session_id):
        with self._lock:
            session = self._sessions.get(str(session_id or "").strip())
        if session is None:
            raise not_found(
                "会话不存在：{0}".format(session_id),
                code="session_not_found",
                hint="会话可能在空闲超时后被回收，用 GET /sessions 查看现有会话",
            )
        return session

    def list(self):
        with self._lock:
            sessions = list(self._sessions.values())
        return [session.info() for session in sessions]

    def close(self, session_id):
        session = self.get(session_id)
        session.close()
        with self._lock:
            self._sessions.pop(session.id, None)
        self.logger.info("关闭会话 %s", session.id)
        return {"id": session.id, "closed": True}

    def close_all(self):
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                self.logger.exception("关闭会话 %s 失败", session.id)
        return len(sessions)


def forbidden_sessions():
    return unavailable(
        "会话功能已在配置中关闭",
        code="sessions_disabled",
        hint="把配置里的 sessions_enabled 改为 true 后重启服务",
    )
