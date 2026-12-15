# -*- coding: utf-8 -*-
"""配置：默认值、读写、校验。

配置优先级（后者覆盖前者）：

    内置默认值  <  配置文件  <  环境变量  <  命令行参数

配置文件默认位置：``~/.config/cn-desktop-bridge/config.json``（遵循 ``XDG_CONFIG_HOME``），
权限固定为 ``0600``。

**本服务不做鉴权**：它是显性窗口程序，谁能在窗口里看到地址，谁就能用。
默认不限制来源 IP（``allowed_clients=["*"]``）；需要收紧时可改成网段白名单。
安全边界主要依赖「显式启动窗口 + 用完就关窗口」。
"""

import json
import os
import re

from .util import as_bool, as_int, atomic_write_json, ensure_dir, now_iso

CONFIG_VERSION = 2

DEFAULT_CONFIG = {
    # --- 身份与监听 ---
    "name": "",  # 空 = 使用主机名
    "bind_host": "0.0.0.0",
    "port": 8767,
    "allowed_clients": ["*"],  # ["*"] = 不限制来源（默认）；[] = 仅内网；其余 = IP/CIDR 白名单
    "allow_public": False,  # 仅当 allowed_clients 为空时：允许内网之外的来源
    # --- 命令执行 ---
    "exec_enabled": True,
    "shell": "auto",  # auto | bash | sh
    "login_shell": False,
    "default_timeout": 30,
    "max_timeout": 600,
    "max_output_bytes": 2097152,
    "max_concurrent_commands": 4,
    "command_denylist": [],  # 正则列表；为空表示不拦截
    # --- 会话（PTY） ---
    "sessions_enabled": True,
    "session_max": 8,
    "session_idle_timeout": 1800,
    "session_buffer_bytes": 1048576,
    # --- 文件 ---
    "fs_enabled": True,
    "fs_roots": ["~", "/tmp", "/var/tmp"],
    "fs_max_upload_bytes": 67108864,
    # --- 探测 ---
    "probe_enabled": True,
    "probe_timeout": 20,
    # --- 服务周边 ---
    "dashboard_enabled": True,
    "discovery_enabled": True,
    "discovery_port": 8767,
    "audit_enabled": True,
    "audit_max_bytes": 10485760,
    "audit_backup_count": 3,
    "rate_limit_per_minute": 600,
    "trust_forwarded_for": False,
    "cors_origins": [],
    "max_request_bytes": 2097152,
    # --- 日志/控制台（窗口就是给人看的，默认全开） ---
    "log_level": "INFO",
    "console_requests": True,  # 窗口里打印每一个收到的请求
    "console_commands": True,  # 窗口里打印命令正文与执行结果
    "console_output_preview_lines": 6,
    "console_output_preview_chars": 1200,
}

_ENV_MAP = {
    "CN_BRIDGE_NAME": "name",
    "CN_BRIDGE_BIND": "bind_host",
    "CN_BRIDGE_PORT": "port",
    "CN_BRIDGE_LOG_LEVEL": "log_level",
    "CN_BRIDGE_SHELL": "shell",
    "CN_BRIDGE_DEFAULT_TIMEOUT": "default_timeout",
    "CN_BRIDGE_MAX_OUTPUT_BYTES": "max_output_bytes",
    "CN_BRIDGE_FS_ROOTS": "fs_roots",
    "CN_BRIDGE_DASHBOARD": "dashboard_enabled",
    "CN_BRIDGE_DISCOVERY": "discovery_enabled",
    "CN_BRIDGE_AUDIT": "audit_enabled",
    "CN_BRIDGE_CONSOLE_REQUESTS": "console_requests",
}

_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------


def default_config_dir():
    """配置目录：``$XDG_CONFIG_HOME/cn-desktop-bridge`` 或 ``~/.config/...``。"""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "cn-desktop-bridge")


def default_config_path():
    return os.path.join(default_config_dir(), "config.json")


# ---------------------------------------------------------------------------
# 配置对象
# ---------------------------------------------------------------------------


def _read_stored(path):
    """读配置文件；文件不存在返回 None，内容坏掉抛 ValueError（不能静默用默认值）。"""
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        return None
    except OSError:
        return None
    except ValueError as exc:
        raise ValueError("配置文件不是合法 JSON（{0}）：{1}".format(path, exc))


def _coerce(current, value):
    """按默认值的类型做一次宽容转换；失败保留原值。"""
    if isinstance(current, bool):
        return as_bool(value, current)
    if isinstance(current, int):
        number = as_int(value, None)
        return current if number is None else number
    if isinstance(current, list):
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        if value is None or value == "":
            return []
        if isinstance(value, str) and "," in value:
            return [item.strip() for item in value.split(",") if item.strip()]
        return [str(value)]
    if isinstance(current, str):
        return "" if value is None else str(value)
    return value


class Config(object):
    """配置对象：``config.port`` 直接取值，``config.set('port', 9000)`` 改值。"""

    def __init__(self, data, path):
        self.data = dict(data)
        self.path = path
        self._warned = []

    # -- 基本访问 ---------------------------------------------------------

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        data = self.__dict__.get("data") or {}
        if name in data:
            return data[name]
        raise AttributeError(name)

    def __getitem__(self, name):
        return self.data[name]

    def __contains__(self, name):
        return name in self.data

    def get(self, name, default=None):
        return self.data.get(name, default)

    def set(self, name, value):
        current = self.data.get(name, DEFAULT_CONFIG.get(name))
        self.data[name] = _coerce(current, value) if name in DEFAULT_CONFIG else value
        return self.data[name]

    def update(self, values):
        for key, value in (values or {}).items():
            if value is None:
                continue
            self.set(key, value)

    # -- 派生路径 ---------------------------------------------------------

    @property
    def config_dir(self):
        return os.path.dirname(os.path.abspath(self.path)) if self.path else default_config_dir()

    @property
    def log_dir(self):
        return os.path.join(self.config_dir, "logs")

    @property
    def log_path(self):
        return os.path.join(self.log_dir, "bridge.log")

    @property
    def pid_path(self):
        return os.path.join(self.config_dir, "bridge.pid")

    @property
    def runtime_path(self):
        return os.path.join(self.config_dir, "runtime.json")

    @property
    def audit_path(self):
        return os.path.join(self.log_dir, "audit.jsonl")

    @property
    def display_name(self):
        name = (self.data.get("name") or "").strip()
        if name:
            return name
        try:
            import socket

            return socket.gethostname() or "cn-desktop-bridge"
        except OSError:
            return "cn-desktop-bridge"

    # -- 读写 -------------------------------------------------------------

    @classmethod
    def load(cls, path=None, overrides=None, env=None):
        """读取配置（不存在则用默认值）。"""
        env = os.environ if env is None else env
        path = path or env.get("CN_BRIDGE_CONFIG") or default_config_path()
        data = dict(DEFAULT_CONFIG)
        data["config_version"] = CONFIG_VERSION

        stored = _read_stored(path)
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in DEFAULT_CONFIG:
                    data[key] = _coerce(DEFAULT_CONFIG[key], value)
                elif key != "config_version":
                    data[key] = value  # 保留未知字段，方便未来迁移
        elif stored is not None:
            raise ValueError("配置文件格式不正确：{0}".format(path))

        config = cls(data, path)
        config._apply_env(env)
        config.update(overrides or {})
        config.validate()
        return config

    def _apply_env(self, env):
        for env_name, key in _ENV_MAP.items():
            value = env.get(env_name)
            if value is None or value == "":
                continue
            self.set(key, value)

    def validate(self):
        """把越界值夹回安全范围，并记录需要提醒的项。"""
        self.data["port"] = as_int(self.data.get("port"), 8767, 1, 65535)
        self.data["discovery_port"] = as_int(self.data.get("discovery_port"), 8767, 1, 65535)
        self.data["default_timeout"] = as_int(self.data.get("default_timeout"), 30, 1, 3600)
        self.data["max_timeout"] = as_int(self.data.get("max_timeout"), 600, 1, 3600)
        if self.data["max_timeout"] < self.data["default_timeout"]:
            self.data["max_timeout"] = self.data["default_timeout"]
        self.data["max_output_bytes"] = as_int(self.data.get("max_output_bytes"), 2097152, 65536, 67108864)
        self.data["max_concurrent_commands"] = as_int(
            self.data.get("max_concurrent_commands"), 4, 1, 32
        )
        self.data["max_request_bytes"] = as_int(self.data.get("max_request_bytes"), 2097152, 4096, 67108864)
        self.data["session_max"] = as_int(self.data.get("session_max"), 8, 0, 32)
        self.data["session_idle_timeout"] = as_int(
            self.data.get("session_idle_timeout"), 1800, 30, 86400
        )
        self.data["session_buffer_bytes"] = as_int(
            self.data.get("session_buffer_bytes"), 1048576, 65536, 16777216
        )
        self.data["fs_max_upload_bytes"] = as_int(
            self.data.get("fs_max_upload_bytes"), 67108864, 1024, 1073741824
        )
        self.data["audit_max_bytes"] = as_int(self.data.get("audit_max_bytes"), 10485760, 65536, 1073741824)
        self.data["audit_backup_count"] = as_int(self.data.get("audit_backup_count"), 3, 1, 20)
        self.data["rate_limit_per_minute"] = as_int(
            self.data.get("rate_limit_per_minute"), 600, 0, 100000
        )
        self.data["probe_timeout"] = as_int(self.data.get("probe_timeout"), 20, 1, 120)
        self.data["console_output_preview_lines"] = as_int(
            self.data.get("console_output_preview_lines"), 6, 0, 100
        )
        self.data["console_output_preview_chars"] = as_int(
            self.data.get("console_output_preview_chars"), 1200, 0, 20000
        )

        level = str(self.data.get("log_level") or "INFO").upper()
        self.data["log_level"] = level if level in _LOG_LEVELS else "INFO"

        shell = str(self.data.get("shell") or "auto").lower()
        if shell not in ("auto", "bash", "sh", "zsh", "dash"):
            shell = "auto"
        self.data["shell"] = shell

        roots = self.data.get("fs_roots")
        if isinstance(roots, str):
            roots = [item.strip() for item in roots.split(",") if item.strip()]
        self.data["fs_roots"] = [str(item) for item in (roots or [])]

        patterns = self.data.get("command_denylist")
        if isinstance(patterns, str):
            patterns = [item.strip() for item in patterns.splitlines() if item.strip()]
        valid = []
        for pattern in patterns or []:
            try:
                re.compile(str(pattern))
            except re.error:
                self._warned.append("忽略无法编译的命令拦截规则：{0}".format(pattern))
                continue
            valid.append(str(pattern))
        self.data["command_denylist"] = valid

        for key in ("allowed_clients", "cors_origins"):
            value = self.data.get(key)
            if isinstance(value, str):
                self.data[key] = [item.strip() for item in value.split(",") if item.strip()]
            elif not isinstance(value, list):
                self.data[key] = []
            else:
                self.data[key] = [str(item) for item in value]

        self.data["bind_host"] = str(self.data.get("bind_host") or "0.0.0.0").strip()
        self.data["name"] = str(self.data.get("name") or "").strip()
        return self

    @property
    def warnings(self):
        return list(self._warned)

    def save(self):
        """原子写配置文件（0600）。"""
        payload = dict(self.data)
        payload["config_version"] = CONFIG_VERSION
        atomic_write_json(self.path, payload, mode=0o600)
        return self.path

    def to_dict(self):
        return dict(self.data)

    def summary(self):
        """给 ``/info`` 与 ``--print-config`` 用的精简视图。"""
        return {
            "name": self.display_name,
            "bind_host": self.data.get("bind_host"),
            "port": self.data.get("port"),
            "exec_enabled": bool(self.data.get("exec_enabled")),
            "sessions_enabled": bool(self.data.get("sessions_enabled")),
            "fs_enabled": bool(self.data.get("fs_enabled")),
            "fs_roots": list(self.data.get("fs_roots") or []),
            "probe_enabled": bool(self.data.get("probe_enabled")),
            "dashboard_enabled": bool(self.data.get("dashboard_enabled")),
            "discovery_enabled": bool(self.data.get("discovery_enabled")),
            "limits": {
                "default_timeout": self.data.get("default_timeout"),
                "max_timeout": self.data.get("max_timeout"),
                "max_output_bytes": self.data.get("max_output_bytes"),
                "max_concurrent_commands": self.data.get("max_concurrent_commands"),
                "session_max": self.data.get("session_max"),
                "session_idle_timeout": self.data.get("session_idle_timeout"),
                "fs_max_upload_bytes": self.data.get("fs_max_upload_bytes"),
                "max_request_bytes": self.data.get("max_request_bytes"),
            },
            "config_path": self.path,
            "loaded_at": now_iso(),
        }

    def init_dirs(self):
        """创建配置目录（0700）与日志目录。"""
        ensure_dir(self.config_dir, 0o700)
        ensure_dir(self.log_dir, 0o700)
        return self.config_dir
