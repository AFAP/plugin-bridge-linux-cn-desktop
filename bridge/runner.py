# -*- coding: utf-8 -*-
"""一次性命令执行引擎。

要点：

* POSIX 下用 ``start_new_session=True`` 给每条命令建独立进程组，
  超时/断连时整组杀掉，避免 ``sh -c 'a | b'`` 留下孤儿进程；
* 输出边读边缓冲，超过上限后**继续读完但只保留前 N 字节**，
  这样进程能正常退出、退出码仍然可信，内存也不会爆；
* 输出解码优先 UTF-8，明显乱码时自动尝试 GB18030（国产系统里仍有 GBK 编码的老程序）；
* 支持回调（给 SSE 用）与 ``stop_event``（客户端断开时中止）。
"""

import os
import signal
import subprocess
import threading
import time

from .errors import bad_request, forbidden
from .util import clamp

MAX_COMMAND_BYTES = 65536
_DEFAULT_MAX_OUTPUT = 2 * 1024 * 1024
_READ_CHUNK = 65536


# ---------------------------------------------------------------------------
# shell 解析
# ---------------------------------------------------------------------------


class ShellSpec(object):
    """一条命令要用的 shell。"""

    def __init__(self, name, argv_prefix, label, raw_shell=False):
        self.name = name
        self.argv_prefix = list(argv_prefix)
        self.label = label
        # Windows 下 ``cmd /c`` 对嵌套引号的处理与 CreateProcess 不同，
        # 直接把整条命令交给 ``shell=True`` 更贴近用户预期（仅本机开发用）。
        self.raw_shell = bool(raw_shell)

    def argv(self, command):
        return list(self.argv_prefix) + [command]

    def to_dict(self):
        return {"name": self.name, "argv": self.argv_prefix, "label": self.label}


_SHELL_CANDIDATES = (
    ("bash", ("/bin/bash", "/usr/bin/bash")),
    ("zsh", ("/bin/zsh", "/usr/bin/zsh")),
    ("dash", ("/bin/dash", "/usr/bin/dash")),
    ("sh", ("/bin/sh", "/usr/bin/sh")),
)


def _find_posix_shell(preferred):
    if preferred and preferred != "auto":
        for name, paths in _SHELL_CANDIDATES:
            if name == preferred:
                for path in paths:
                    if os.path.exists(path):
                        return name, path
        # 用户指定的 shell 不存在时退回 sh，并在 label 里体现
        for path in ("/bin/sh", "/usr/bin/sh"):
            if os.path.exists(path):
                return "sh", path
        return "sh", "sh"
    for name, paths in _SHELL_CANDIDATES:
        for path in paths:
            if os.path.exists(path):
                return name, path
    return "sh", "sh"


def resolve_shell(preferred=None, login=False):
    """返回 :class:`ShellSpec`。

    Windows 上仅用于本机开发/自测（走 ``cmd.exe /c``），目标机不会用到。
    """
    if os.name == "nt":
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return ShellSpec("cmd", [comspec, "/d", "/c"], "cmd /c", raw_shell=True)
    name, path = _find_posix_shell(preferred)
    if login and name in ("bash", "zsh", "dash", "sh"):
        return ShellSpec(name, [path, "-l", "-c"], "{0} -lc".format(name))
    return ShellSpec(name, [path, "-c"], "{0} -c".format(name))


# ---------------------------------------------------------------------------
# 环境与工作目录
# ---------------------------------------------------------------------------


def resolve_cwd(cwd):
    """把 ``~`` / 环境变量展开成绝对路径；默认用户主目录。"""
    target = (cwd or "").strip() if isinstance(cwd, str) else ""
    if not target:
        target = "~"
    expanded = os.path.expanduser(os.path.expandvars(target))
    if not os.path.isabs(expanded):
        expanded = os.path.abspath(expanded)
    real = os.path.realpath(expanded)
    if not os.path.isdir(real):
        raise bad_request(
            "工作目录不存在或不是目录：{0}".format(target),
            code="cwd_not_found",
            hint="传绝对路径，或省略 cwd 使用用户主目录",
        )
    return real


def build_env(overrides=None, extra=None):
    """构造子进程环境变量：继承当前环境 + 固定标记 + 调用方覆盖。"""
    env = {}
    for key, value in os.environ.items():
        if isinstance(key, str) and isinstance(value, str):
            env[key] = value
    env["CN_BRIDGE"] = "1"
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # exec 是机器读的场景：关掉颜色和分页，输出更稳定
    env["TERM"] = "dumb"
    env.setdefault("PAGER", "cat")
    env.setdefault("SYSTEMD_PAGER", "cat")
    env.setdefault("GIT_PAGER", "cat")
    for source in (extra or {}, overrides or {}):
        for key, value in source.items():
            if not isinstance(key, str) or not key:
                continue
            if "\x00" in key or (isinstance(value, str) and "\x00" in value):
                raise bad_request("环境变量不合法：包含 NUL 字符", code="invalid_env")
            env[key] = "" if value is None else str(value)
    return env


# ---------------------------------------------------------------------------
# 解码
# ---------------------------------------------------------------------------


def decode_output(data, encoding="auto"):
    """解码命令输出，返回 ``(文本, 实际编码)``。

    默认先按 UTF-8 解；若替换字符比例偏高（GBK 老程序），再试 GB18030。
    """
    if not data:
        return "", "utf-8"
    if encoding and encoding.lower() not in ("auto", "utf-8", "utf8"):
        try:
            return data.decode(encoding, errors="replace"), encoding
        except LookupError:
            pass
    text = data.decode("utf-8", errors="replace")
    bad = text.count("\ufffd")
    if bad and bad * 200 >= len(text) and b"\x00" not in data:
        try:
            alternative = data.decode("gb18030", errors="replace")
        except (UnicodeDecodeError, LookupError):
            return text, "utf-8"
        if alternative.count("\ufffd") < bad:
            return alternative, "gb18030"
    return text, "utf-8"


# ---------------------------------------------------------------------------
# 进程回收
# ---------------------------------------------------------------------------


def _terminate_tree(proc, grace=2.0):
    """杀掉进程及其派生进程。"""
    if proc.poll() is not None:
        return
    if os.name == "posix":
        pgid = None
        try:
            pgid = os.getpgid(proc.pid)
        except OSError:
            pgid = None
        try:
            if pgid is not None:
                os.killpg(pgid, signal.SIGTERM)
            else:
                proc.terminate()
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
                if pgid is not None:
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                pass
    else:  # pragma: no cover - 仅 Windows 本机自测路径
        try:
            code = subprocess.call(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            code = 1
        if code != 0:
            try:
                proc.kill()
            except OSError:
                pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _signal_name(returncode):
    if os.name != "posix" or returncode is None or returncode >= 0:
        return None
    try:
        return signal.Signals(-returncode).name
    except (ValueError, AttributeError):
        return "SIG{0}".format(-returncode)


# ---------------------------------------------------------------------------
# 执行结果
# ---------------------------------------------------------------------------


class ExecResult(object):
    """一次命令执行的结果。"""

    __slots__ = (
        "command",
        "exit_code",
        "stdout",
        "stderr",
        "duration_ms",
        "timed_out",
        "truncated",
        "stopped_reason",
        "stdout_bytes",
        "stderr_bytes",
        "encoding",
        "cwd",
        "shell",
        "signal",
    )

    def __init__(self, **kwargs):
        for name in self.__slots__:
            setattr(self, name, kwargs.get(name))

    def to_dict(self):
        return {
            "command": self.command,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": self.duration_ms,
            "timed_out": bool(self.timed_out),
            "truncated": bool(self.truncated),
            "stopped_reason": self.stopped_reason,
            "stdout_bytes": self.stdout_bytes,
            "stderr_bytes": self.stderr_bytes,
            "encoding": self.encoding,
            "cwd": self.cwd,
            "shell": self.shell,
            "signal": self.signal,
        }

    def __repr__(self):
        return "ExecResult(exit_code={0!r}, bytes={1}/{2})".format(
            self.exit_code, self.stdout_bytes, self.stderr_bytes
        )


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


class _StreamPump(object):
    """把管道里的字节读出来：限量的存缓冲，超出的丢弃但继续读。"""

    def __init__(self, stream, budget, encoding, emit=None, label="stdout"):
        self.stream = stream
        self.budget = budget
        self.encoding = encoding
        self.emit = emit
        self.label = label
        self.parts = []
        self.total = 0
        self.kept = 0
        self.truncated = False
        self.thread = threading.Thread(target=self._run, name="pump-" + label)
        self.thread.daemon = True

    def start(self):
        self.thread.start()
        return self

    def join(self, timeout=5.0):
        self.thread.join(timeout)

    def _run(self):
        try:
            fd = self.stream.fileno()
        except (AttributeError, OSError, ValueError):
            return
        while True:
            try:
                chunk = os.read(fd, _READ_CHUNK)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            self.total += len(chunk)
            if self.kept < self.budget:
                room = self.budget - self.kept
                take = chunk if len(chunk) <= room else chunk[:room]
                self.parts.append(take)
                self.kept += len(take)
                if len(take) < len(chunk):
                    self.truncated = True
            else:
                self.truncated = True
            if self.emit is not None:
                try:
                    self.emit(chunk)
                except Exception:  # noqa: BLE001 - 回调（网络写）失败不影响进程回收
                    self.emit = None

    def text(self):
        return decode_output(b"".join(self.parts), self.encoding)


def _write_stdin(stream, data):
    try:
        stream.write(data)
        stream.flush()
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def run_command(
    command,
    timeout=30,
    cwd=None,
    shell=None,
    login=False,
    env=None,
    stdin_data=None,
    max_output_bytes=None,
    encoding="auto",
    on_stdout=None,
    on_stderr=None,
    stop_event=None,
    guard=None,
):
    """执行一条命令并等待结束，返回 :class:`ExecResult`。

    ``command`` 会交给 ``shell -c``，因此支持管道、重定向等 shell 语法。
    """
    if command is None or not str(command).strip():
        raise bad_request("command 不能为空", code="empty_command")
    command = str(command)
    if len(command.encode("utf-8", errors="replace")) > MAX_COMMAND_BYTES:
        raise bad_request(
            "命令过长（上限 {0} 字节）".format(MAX_COMMAND_BYTES),
            code="command_too_long",
            hint="长命令请写进脚本文件再用 /fs/put 上传执行",
        )
    if guard is not None:
        hit = guard.check(command)
        if hit is not None:
            raise forbidden(
                "命令被服务端拦截规则拒绝",
                code="command_denied",
                hint="命中规则：{0}；如确需执行请修改配置 command_denylist".format(hit),
            )

    spec = resolve_shell(shell, login)
    workdir = resolve_cwd(cwd)
    child_env = build_env(env)
    budget = int(max_output_bytes or _DEFAULT_MAX_OUTPUT)
    budget = max(4096, budget)
    timeout = clamp(float(timeout if timeout is not None else 30), 0.5, 3600.0)

    argv = spec.argv(command)
    popen_kwargs = {
        "cwd": workdir,
        "env": child_env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
        "close_fds": os.name == "posix",
    }
    if spec.raw_shell:  # pragma: no cover - Windows 开发环境
        popen_kwargs["shell"] = True
        popen_target = command
    else:
        popen_target = argv
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
        popen_kwargs["restore_signals"] = True
    elif hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):  # pragma: no cover
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    started = time.monotonic()
    try:
        proc = subprocess.Popen(popen_target, **popen_kwargs)
    except FileNotFoundError:
        raise bad_request(
            "找不到可用的 shell：{0}".format(spec.label),
            code="shell_not_found",
            hint="检查 /bin/bash、/bin/sh 是否存在，或在配置里把 shell 设为 auto",
        )
    except OSError as exc:
        raise bad_request("无法启动命令：{0}".format(exc), code="spawn_failed")

    if stdin_data is not None:
        if isinstance(stdin_data, str):
            payload = stdin_data.encode("utf-8")
        else:
            payload = bytes(stdin_data)
        writer = threading.Thread(target=_write_stdin, args=(proc.stdin, payload), name="stdin-writer")
        writer.daemon = True
        writer.start()

    stdout_pump = _StreamPump(proc.stdout, budget, encoding, on_stdout, "stdout").start()
    stderr_pump = _StreamPump(proc.stderr, budget, encoding, on_stderr, "stderr").start()

    stopped_reason = "completed"
    deadline = started + timeout
    try:
        while True:
            if proc.poll() is not None:
                break
            if stop_event is not None and stop_event.is_set():
                stopped_reason = "client_closed"
                _terminate_tree(proc)
                break
            if time.monotonic() >= deadline:
                stopped_reason = "timeout"
                _terminate_tree(proc)
                break
            time.sleep(0.05)
    except BaseException:
        _terminate_tree(proc)
        raise

    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:  # pragma: no cover - 极端情况
        _terminate_tree(proc)

    # 进程被杀掉后，如果它派生的孙子进程还占着管道（受限权限下可能杀不掉），
    # 读线程会一直阻塞；这里最多等 2 秒，宁可丢尾巴输出也不要卡住请求。
    stdout_pump.join(2.0)
    stderr_pump.join(2.0)
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    duration_ms = int(round((time.monotonic() - started) * 1000))

    stdout_text, stdout_encoding = stdout_pump.text()
    stderr_text, stderr_encoding = stderr_pump.text()
    used_encoding = stdout_encoding if stdout_pump.total else stderr_encoding

    returncode = proc.returncode
    if stopped_reason in ("timeout", "client_closed"):
        exit_code = -1
    elif returncode is None:
        exit_code = -1
        stopped_reason = "unknown"
    elif returncode < 0 and os.name == "posix":
        exit_code = 128 + abs(returncode)
    else:
        exit_code = returncode

    return ExecResult(
        command=command,
        exit_code=exit_code,
        stdout=stdout_text,
        stderr=stderr_text,
        duration_ms=duration_ms,
        timed_out=(stopped_reason == "timeout"),
        truncated=bool(stdout_pump.truncated or stderr_pump.truncated),
        stopped_reason=stopped_reason,
        stdout_bytes=stdout_pump.total,
        stderr_bytes=stderr_pump.total,
        encoding=used_encoding,
        cwd=workdir,
        shell=spec.label,
        signal=_signal_name(returncode),
    )


def which(name):
    """在 PATH 里找可执行文件（不依赖 shutil.which 在 3.6 之外的差异）。"""
    if not name:
        return None
    if os.path.isabs(name):
        return name if os.path.exists(name) else None
    for directory in (os.environ.get("PATH") or "").split(os.pathsep):
        if not directory:
            continue
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None
