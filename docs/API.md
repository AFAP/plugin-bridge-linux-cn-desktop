# 接口文档（完整版）

目标机上运行的「国产桌面 AI 桥接器」对外是一组 HTTP 接口。
本文档面向两类读者：写代码接进来的开发者，以及要操作机器的 AI 助手。

- 传输：HTTP/1.1，JSON，SSE（流式执行）
- 默认地址：`http://<目标机IP>:8767`
- 鉴权：**无**。默认不限制来源 IP（可用 `allowed_clients` 收紧），且只在目标机窗口开着时可用；每次调用都会打印在目标机窗口里
- 路径前缀：所有路径都接受可选的 `/api/v1`（`/api/v1/exec` 等价于 `/exec`）

---

## 目录

1. [约定](#1-约定)
2. [来源限制与限流](#2-来源限制与限流)
3. [接口总览](#3-接口总览)
4. [基础接口](#4-基础接口)
5. [命令执行](#5-命令执行)
6. [流式执行（SSE）](#6-流式执行sse)
7. [批量执行](#7-批量执行)
8. [持久会话（PTY）](#8-持久会话pty)
9. [环境探测](#9-环境探测)
10. [系统命令速查](#10-系统命令速查)
11. [文件接口](#11-文件接口)
12. [错误处理](#12-错误处理)
13. [接入示例](#13-接入示例)
14. [版本与兼容性](#14-版本与兼容性)

---

## 1. 约定

### 1.1 响应结构

成功：

```json
{ "ok": true, "...": "各接口自己的字段" }
```

失败：

```json
{
  "ok": false,
  "error": {
    "code": "path_not_allowed",
    "message": "路径不在允许的根目录内：/etc/shadow",
    "hint": "允许的根目录：~、/tmp、/var/tmp"
  },
  "request_id": "3f2a1c9d8e7b"
}
```

- `code` 是稳定的机器可读标识，见[第 12 节](#12-错误处理)；`message`/`hint` 可能变化，不要用作判断依据。
- 每个响应（包括 SSE）都带 `X-Request-Id` 响应头，与审计日志里的 `rid` 对应，排错时提供它最有价值。

### 1.2 时间与编码

- 时间：ISO8601 带时区（`2026-11-22T17:00:00+08:00`）；`duration_ms`/`uptime_s` 是数字。
- 编码：请求必须是 UTF-8；响应正文是 UTF-8。
  命令输出默认先按 UTF-8 解码，明显乱码时自动回退 GB18030，实际编码在 `encoding` 字段里。

### 1.3 端口

| 端口 | 协议 | 用途 |
|---|---|---|
| 8767 | TCP | HTTP 接口 + 仪表盘 |
| 8767 | UDP | 局域网广播发现（可用 `--no-discovery` 关闭） |

HTTP 与 UDP 同号不冲突，现场只需要记一个数字。

---

## 2. 来源限制与限流

### 2.1 没有鉴权

这个服务被设计成**人手动打开、用完就关**的调试窗口：

- 不需要任何请求头，默认任何能连上端口的机器都可以调用；
- 服务没有后台模式，关掉目标机上的窗口就停止；
- 每次调用都会打印在目标机窗口里（时间、来源 IP、接口、命令正文、执行结果），
  目标机前的人全程可见。

安全边界因此主要是：**显式启动的窗口**、**用完就关**。默认不限制来源 IP，请只在可信网络使用；
不要把端口暴露到公网，也不要把它当成常驻服务使用。

### 2.2 来源限制

默认 `allowed_clients` 为 `["*"]`，即不限制来源 IP。需要收紧时：

- 设置为 IP/CIDR 列表（如 `["192.168.1.0/24"]`）：只允许列表内地址（本机地址始终放行）；
- 设置为空列表 `[]`：只允许内网/本机地址（10/8、172.16/12、192.168/16、127/8、169.254/16、IPv6 ULA）；
  此时 `allow_public: true` 会允许内网之外的来源。

以下情况返回 403 `ip_not_allowed`：

- 配置了 `allowed_clients` 白名单，而来源不在里面；
- `allowed_clients` 为空、没有开启 `allow_public`，且来源是公网地址。

### 2.3 限流

- 每 IP 每分钟 `rate_limit_per_minute`（默认 600）次请求，超出返回 429 `rate_limited`。

---

## 3. 接口总览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 浏览器仪表盘 |
| GET | `/health` | 健康检查与服务身份 |
| GET | `/help` | 接口清单（机器可读） |
| GET | `/info` | 服务信息、能力开关、限制 |
| POST | `/exec` | 执行一条命令并等待结果 |
| GET | `/stream` | SSE 流式执行（query） |
| POST | `/stream` | SSE 流式执行（JSON） |
| POST | `/batch` | 顺序执行最多 20 条命令 |
| GET | `/sessions` | 列出 PTY 会话 |
| POST | `/sessions` | 新建 PTY 会话 |
| GET | `/sessions/{id}` | 会话详情 |
| POST | `/sessions/{id}/write` | 写入输入 |
| GET | `/sessions/{id}/read` | 按游标读取输出（可长轮询） |
| POST | `/sessions/{id}/interrupt` | 发送 Ctrl+C |
| POST | `/sessions/{id}/resize` | 调整终端大小 |
| DELETE | `/sessions/{id}` | 关闭会话 |
| GET | `/probe` | 环境探测 |
| GET | `/cheatsheet` | 按本机实际情况给出命令 |
| GET | `/fs/list` | 列目录 |
| GET | `/fs/stat` | 路径属性 |
| GET | `/fs/get` | 下载文件 |
| PUT | `/fs/put` | 上传文件 |
| POST | `/fs/mkdir` | 创建目录 |
| POST | `/fs/rm` | 删除 |
| GET | `/audit/tail` | 最近审计记录 |
| GET | `/favicon.ico` | 图标 |

---

## 4. 基础接口

### 4.1 `GET /health`

不需要任何请求头，用于探测服务是否在线。

```json
{
  "ok": true,
  "status": "ok",
  "service": "cn-desktop-bridge",
  "name": "lab-pc",
  "version": "1.1.0",
  "hostname": "lab-pc",
  "platform": "linux",
  "uptime_s": 321.5,
  "started_at": "2026-11-22T17:00:00+08:00",
  "time": "2026-11-22T17:05:21+08:00"
}
```

### 4.2 `GET /info`

```json
{
  "ok": true,
  "service": "cn-desktop-bridge",
  "name": "lab-pc",
  "version": "1.1.0",
  "hostname": "lab-pc",
  "platform": "linux",
  "python": "3.7.3",
  "pid": 12345,
  "user": "user",
  "is_root": false,
  "os_family": "debian",
  "listen": "0.0.0.0:8767",
  "urls": ["http://192.168.1.20:8767"],
  "started_at": "2026-11-22T17:00:00+08:00",
  "uptime_s": 321.5,
  "features": {
    "exec": true, "stream": true, "sessions": true,
    "fs": true, "probe": true, "dashboard": true, "discovery": true
  },
  "limits": {
    "default_timeout": 30, "max_timeout": 600,
    "max_output_bytes": 2097152, "max_concurrent_commands": 4,
    "session_max": 8, "session_idle_timeout": 1800,
    "fs_max_upload_bytes": 67108864, "max_request_bytes": 2097152
  },
  "fs_roots": ["~", "/tmp", "/var/tmp"],
  "sessions": 0,
  "audit": {"enabled": true, "path": "/home/user/.config/cn-desktop-bridge/logs/audit.jsonl", "size": 1024, "mtime": "…"},
  "config_path": "/home/user/.config/cn-desktop-bridge/config.json"
}
```

`features.sessions` 为 `false` 有两种可能：配置关了，或平台没有 PTY。

### 4.3 `GET /help`

返回每个接口的方法、路径、一句话说明和参数列表。适合让程序自举。

### 4.4 `GET /audit/tail?lines=50`

返回最近若干行审计 JSONL 原文（`lines` 1–1000，默认 50）。每条包含时间、来源 IP、
方法、路径、状态码、耗时、命令、退出码，**不含输出正文**。

---

## 5. 命令执行

### `POST /exec`

请求字段：

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `command` | string | — | 交给 `bash -c`（无 bash 时 `sh -c`）；支持管道、重定向、`&&` |
| `timeout` | int | `default_timeout`(30) | 秒；上限 `max_timeout`(600) |
| `cwd` | string | 用户主目录 | 支持 `~` 与环境变量；不存在返回 400 `cwd_not_found` |
| `login` | bool | 配置 `login_shell`(false) | `true` 用 `bash -lc`，加载 `/etc/profile` |
| `shell` | string | 配置 `shell`(auto) | `auto`/`bash`/`sh` |
| `env` | object | — | 追加或覆盖环境变量（值会转成字符串） |
| `stdin` | string | 无 | 写入子进程 stdin 后关闭；不传时 stdin 是 `/dev/null` |
| `max_output_bytes` | int | `max_output_bytes`(2MB) | 本次单流上限 |
| `encoding` | string | `auto` | 指定解码方式，如 `gb18030` |

响应字段：

| 字段 | 说明 |
|---|---|
| `exit_code` | 命令退出码；`-1` 表示未正常结束（见下）；被信号杀死时按 shell 约定折算成 `128+N` |
| `stdout` / `stderr` | 解码后的文本（可能被截断） |
| `duration_ms` | 墙钟耗时 |
| `timed_out` | 是否因超时被杀 |
| `truncated` | 输出是否超过上限被截断 |
| `stopped_reason` | `completed` / `timeout` / `client_closed` / `unknown` |
| `stdout_bytes` / `stderr_bytes` | 原始字节数（未截断时的真实大小） |
| `encoding` | 实际解码用的编码 |
| `cwd` / `shell` | 实际工作目录与 shell 描述 |
| `signal` | 被信号杀死时的信号名（如 `SIGKILL`） |

示例：

```bash
curl -s -H "Content-Type: application/json" \
  -d '{"command":"systemctl --failed --no-pager","timeout":15}' \
  $BASE/exec
```

```json
{
  "ok": true,
  "command": "systemctl --failed --no-pager",
  "exit_code": 0,
  "stdout": "0 loaded units listed.\n",
  "stderr": "",
  "duration_ms": 62,
  "timed_out": false,
  "truncated": false,
  "stopped_reason": "completed",
  "stdout_bytes": 25,
  "stderr_bytes": 0,
  "encoding": "utf-8",
  "cwd": "/home/user",
  "shell": "bash -c",
  "signal": null
}
```

**超时与截断的语义**：超时时先 `SIGTERM` 整个进程组，2 秒后 `SIGKILL`；
输出超过上限不会中断进程（继续读完但只保留前 N 字节），因此退出码仍然可信，
`truncated` 提示"内容不全"。

---

## 6. 流式执行（SSE）

```http
GET  <BASE>/stream?command=ping%20-c%204%20127.0.0.1&timeout=60
POST <BASE>/stream        {"command": "...", "timeout": 60, "cwd": "...", "login": false}
```

响应头：`Content-Type: text/event-stream; charset=utf-8`、`Connection: close`、`X-Accel-Buffering: no`。

事件：

| event | data | 说明 |
|---|---|---|
| `start` | `{"command","timeout","cwd","shell","request_id"}` | 开始 |
| `stdout` | `{"data":"片段"}` | 标准输出增量 |
| `stderr` | `{"data":"片段"}` | 标准错误增量 |
| `exit` | `{"exit_code","duration_ms","timed_out","truncated","stopped_reason","stdout_bytes","stderr_bytes"}` | 结束 |
| `end` | `{}` | 流结束（无论成功失败都会发） |
| `error` | `{"code","message","hint"}` | 执行前/执行中的错误，之后仍有 `end` |

示例：

```bash
curl -sN \
  "$BASE/stream?command=apt%20update&timeout=300"
```

```text
event: start
data: {"command": "apt update", "timeout": 300, "cwd": null, "shell": "bash", "request_id": "a1b2c3"}

event: stdout
data: {"data": "\u5df2\u547d\u4e2d:1 http://…"}

event: exit
data: {"exit_code": 0, "duration_ms": 8123, "timed_out": false, "truncated": false, "stopped_reason": "completed", "stdout_bytes": 2048, "stderr_bytes": 0}

event: end
data: {}
```

服务端每 15 秒发一次 `: keepalive` 注释行防止中间设备断连。
客户端断开后，服务端会立即 `SIGTERM` 子进程组（`stopped_reason: client_closed`）。

---

## 7. 批量执行

### `POST /batch`

```json
{
  "commands": [
    { "name": "os",   "command": "cat /etc/os-release" },
    { "name": "disk", "command": "df -h", "timeout": 10 },
    "uptime"
  ],
  "timeout": 30
}
```

- 最多 20 条，**顺序执行**；字符串元素等价于 `{"command": "..."}`。
- 顶层 `timeout` 作为默认值，单条可覆盖。
- 响应：

```json
{
  "ok": true,
  "count": 3,
  "results": [
    {"ok": true, "name": "os", "exit_code": 0, "stdout": "...", "stderr": "", "…": "…"},
    {"ok": false, "name": "broken", "error": {"code": "invalid_command", "message": "命令为空"}}
  ]
}
```

单条失败不影响后续；`results[i].ok` 表示该条是否执行成功（不是退出码）。

---

## 8. 持久会话（PTY）

用途：`sudo` 要密码、安装器要 `y/n`、`top`/`vim` 这类交互程序，以及「连续敲多条命令，
保持 cd/变量状态」。

实现：服务端 `fork` 一个挂在伪终端上的 shell，输出写进环形缓冲（默认保留最近 1MB），
客户端用**绝对游标**读取，所以断线重连不丢、不重。

### 8.1 `POST /sessions`

```json
{ "shell": "bash", "cwd": "~", "cols": 120, "rows": 32, "name": "装驱动", "env": {"LANG": "zh_CN.UTF-8"} }
```

```json
{
  "ok": true, "id": "3f2a1c9d8e7b", "name": "装驱动",
  "pid": 23456, "shell": "bash", "cwd": "/home/user",
  "cols": 120, "rows": 32, "alive": true,
  "created_at": "…", "cursor": 0, "idle_seconds": 0
}
```

限制：会话数上限 `session_max`（默认 8），超出返回 409 `session_limit_reached`；
平台无 PTY 返回 503 `pty_unsupported`。

### 8.2 `GET /sessions` / `GET /sessions/{id}`

```json
{ "ok": true, "supported": true, "count": 1, "sessions": [ {"id": "…", "pid": 23456, "alive": true, "cursor": 812, "idle_seconds": 12} ] }
```

### 8.3 `POST /sessions/{id}/write`

```json
{ "data": "ls -l\n", "enter": false }
```

`data` 会原样写进终端；`enter: true` 时自动补一个 `\n`。
返回 `{"ok": true, "id": "…", "bytes": 5, "cursor": 812}`。

> 写入的是终端输入，不做命令过滤（`command_denylist` 只作用于 `/exec`、`/stream`、`/batch`）。

### 8.4 `GET /sessions/{id}/read`

| 参数 | 默认 | 说明 |
|---|---|---|
| `cursor` | 省略=只读新输出 | 整数游标；`0` 表示从头（缓冲区最早的数据） |
| `wait` | `0` | 长轮询秒数（0–60）：没新输出时最多等这么久 |
| `max` | `65536` | 本次最多返回字节数（1–1048576） |
| `strip` | `1` | 是否去掉 ANSI 控制符（TUI 场景传 `0`） |

```json
{
  "ok": true,
  "id": "3f2a1c9d8e7b",
  "data": "user@lab-pc:~$ ls -l\r\ntotal 8\r\n…",
  "cursor": 1024,
  "dropped_bytes": 0,
  "has_more": false,
  "alive": true,
  "eof": false,
  "waited_ms": 12
}
```

- `dropped_bytes > 0`：请求的游标太旧，那部分已被缓冲淘汰（说明读得太慢或会话输出太多）。
- `has_more: true`：还有没取完的，继续用返回的 `cursor` 读。
- `eof: true`：会话已结束且数据读完。

### 8.5 其它会话操作

| 操作 | 请求 | 返回 |
|---|---|---|
| 中断（Ctrl+C） | `POST /sessions/{id}/interrupt` | `{"ok": true, "interrupted": true}` |
| 改窗口 | `POST /sessions/{id}/resize` `{"cols":100,"rows":40}` | `{"ok": true, "cols":100, "rows":40}` |
| 关闭 | `DELETE /sessions/{id}` | `{"ok": true, "id": "…", "closed": true}` |

空闲超过 `session_idle_timeout`（默认 1800 秒）会被后台线程回收；
服务退出时会关闭所有会话。

---

## 9. 环境探测

### `GET /probe?level=basic|full&raw=0|1`

一次调用只跑**一个**只读 shell 脚本（分段标记 + 服务端解析），通常 1–3 秒。

`level=basic`（默认）覆盖发行版、硬件、桌面、网络、权限、工具、运行时、安全状态；
`level=full` 额外采集包数量、`lsblk`、`dmesg` 尾巴、定时器列表。
`raw=1` 时响应里多一个 `raw`，是各段的原始文本（排查解析问题时用）。

响应结构（节选，字段全集见下）：

```json
{
  "ok": true,
  "collected_at": "2026-11-22T17:05:21+08:00",
  "level": "basic",
  "duration_ms": 1234,
  "system": {
    "hostname": "lab-pc",
    "kernel": "4.19.90-2201.4.0.0139.up1.uel20.x86_64",
    "kernel_version": "#1 SMP …",
    "arch": "x86_64",
    "bits": 64,
    "os": {
      "id": "uos",
      "name": "UnionTech OS Desktop 20 Pro",
      "pretty_name": "UnionTech OS Desktop 20 Pro",
      "version": "20",
      "version_id": "20",
      "codename": "fuyu",
      "id_like": null,
      "release_id": "20",
      "build": "1060",
      "family": "debian",
      "family_label": "Debian 系（apt/dpkg）",
      "vendor": "uos",
      "vendor_label": "统信 UOS",
      "package_manager": "apt",
      "files": {"/etc/os-release": true, "/etc/os-version": true, "/etc/kylin-build": false, "/etc/.kyinfo": false, "/etc/UnionTech-release": true},
      "raw": {"os_release": {"…": "…"}, "os_version": {"…": "…"}, "kylin": {"…": "…"}, "uniontech_release": "…"}
    },
    "init": "systemd",
    "system_state": "running",
    "virt": "kvm",
    "product_name": "LENOVO 20HES0PW00",
    "sys_vendor": "LENOVO",
    "uptime_seconds": 123456,
    "boot_time": 1689876543,
    "operating_system": "UnionTech OS Desktop 20 Pro",
    "chassis": "laptop"
  },
  "hardware": {
    "cpu": {"arch": "x86_64", "model": "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", "cores": 8, "threads_per_core": 2, "cores_per_socket": 4, "sockets": 1, "vendor": "GenuineIntel", "mhz_max": 3400.0, "mhz_min": 400.0, "op_modes": "32-bit, 64-bit"},
    "memory": {"total_bytes": 16692785152, "available_bytes": 8975810560, "total_human": "15.5 GB", "available_human": "8.4 GB", "usage_percent": 46.2},
    "disks": [{"filesystem": "/dev/nvme0n1p2", "fstype": "ext4", "size": "100G", "used": "42G", "avail": "54G", "use_percent": "44%", "mount": "/"}]
  },
  "desktop": {
    "de": "DDE", "de_label": "DDE（深度/统信桌面）",
    "xdg_current_desktop": "DDE", "session_type": "x11", "desktop_session": "deepin",
    "display": ":0", "wayland_display": null, "remote": false
  },
  "network": {
    "hostname": "lab-pc",
    "interfaces": [{"name": "enp3s0", "state": "UP", "addresses": ["192.168.1.20/24", "fe80::…/64"]}],
    "default_gateway": "192.168.1.1",
    "default_device": "enp3s0",
    "dns": ["192.168.1.1", "114.114.114.114"]
  },
  "privileges": {"user": "user", "uid": 1000, "gid": 1000, "groups": ["user", "sudo", "users"], "is_root": false, "sudo_present": true, "sudo_nopasswd": true, "home": "/home/user"},
  "packages": {"family": "debian", "family_label": "Debian 系（apt/dpkg）", "vendor": "uos", "vendor_label": "统信 UOS", "package_manager": "apt", "installed_count": 3120},
  "runtime": {"python3": "3.7.3", "node": "18.19.0", "java": "1.8.0_342", "gcc": "8.3.0", "git": "2.20.1"},
  "tools": {"apt": true, "dnf": false, "systemctl": true, "ss": true, "ufw": true, "dde-control-center": true, "…": true},
  "security": {"selinux": "disabled", "apparmor": null, "firewall": "ufw:inactive"},
  "locale": {"lang": "zh_CN.UTF-8", "lc_all": null, "language": "zh_CN:zh"},
  "notes": ["这是 deb 系系统：安装软件用 apt/dpkg，不要照抄 yum 命令。", "统信 UOS：版本号看 /etc/os-version 的 MinorVersion，或执行 uosinfo。", "…"],
  "bridge": {"version": "1.1.0", "user": "user", "is_root": false, "listen": "0.0.0.0:8767"}
}
```

`notes` 是按探测结果生成的操作提示（厂商差异、架构、sudo、磁盘/内存告警等），
建议在给用户的结论里引用其中的关键几条。

---

## 10. 系统命令速查

### `GET /cheatsheet?task=<任务id>`

按**这台机器真实存在的工具**过滤命令；每条命令带 `available` 与 `missing`。

```json
{
  "ok": true,
  "family": "debian",
  "family_label": "Debian 系（apt/dpkg）",
  "vendor": "uos",
  "vendor_label": "统信 UOS",
  "desktop": "DDE",
  "desktop_label": "DDE（深度/统信桌面）",
  "tasks": [
    {
      "id": "install",
      "title": "安装软件",
      "keywords": ["安装", "install", "apt", "yum", "软件包"],
      "placeholders": ["pkg"],
      "commands": [
        {"cmd": "sudo apt update", "note": "先更新索引", "requires_root": true, "tools": ["apt"], "available": true, "missing": []},
        {"cmd": "sudo apt install -y <pkg>", "note": null, "requires_root": true, "tools": ["apt"], "available": true, "missing": []},
        {"cmd": "sudo dnf install -y <pkg>", "note": null, "requires_root": true, "tools": ["dnf"], "available": false, "missing": ["dnf"]}
      ]
    }
  ],
  "notes": ["…"],
  "detected_from": {"os_release": {"…": "…"}, "tools_count": 42, "session": {"XDG_CURRENT_DESKTOP": "DDE"}}
}
```

任务 id 全集：

`system-version`、`arch-cpu`、`memory`、`disk`、`network`、`ports`、`process`、`service`、
`logs`、`install`、`uninstall`、`search-package`、`which-package`、`repo`、`desktop`、
`control-center`、`screenshot`、`display`、`hostname`、`time`、`firewall`、`selinux`、
`ssh`、`hardware`、`gpu`、`user`、`boot`、`container`、`python`、`locale`、`proxy`、
`printer`、`input-method`、`net-test`。

不带 `task` 参数返回全部任务。结果缓存 30 秒，`?refresh=1` 强制重新采集。

---

## 11. 文件接口

所有路径都会 `realpath` 后校验是否在 `fs_roots` 内（默认 `~`、`/tmp`、`/var/tmp`），
越界返回 403 `path_not_allowed`。

### 11.1 `GET /fs/list?path=~&hidden=1&limit=2000`

```json
{
  "ok": true,
  "path": "/home/user",
  "parent": "/home",
  "count": 2,
  "entries": [
    {"name": "下载", "path": "/home/user/下载", "type": "dir", "size": 4096, "mtime": "…", "mode": "0o755"},
    {"name": ".bashrc", "path": "/home/user/.bashrc", "type": "file", "size": 3771, "mtime": "…", "mode": "0o644"}
  ]
}
```

`type`：`dir` / `file` / `symlink` / `fifo` / `socket` / `char` / `block` / `unknown`。
目录在前、同类按名字排序。软链接带 `target`。

### 11.2 `GET /fs/stat?path=~/a.txt`

```json
{"ok": true, "path": "/home/user/a.txt", "name": "a.txt", "type": "file", "size": 12,
 "mode": "0o644", "uid": 1000, "gid": 1000, "mtime": "…", "atime": "…",
 "readable": true, "writable": true, "executable": false}
```

### 11.3 `GET /fs/get?path=~/a.log`

直接返回文件字节：`Content-Type` 按扩展名猜，`Content-Length` 为真实大小，
`Content-Disposition: attachment; filename*=UTF-8''…`。

```bash
curl -o a.log "$BASE/fs/get?path=/var/log/syslog"
```

### 11.4 `PUT /fs/put?path=~/a.deb&mode=644&mkdir=1&append=0`

请求体就是文件内容，**必须带 `Content-Length`**（`curl -T` 会自动带）。

| 参数 | 说明 |
|---|---|
| `path` | 必填，目标路径 |
| `mode` | 八进制权限，默认 `644` |
| `mkdir` | `1` 时自动创建父目录 |
| `append` | `1` 时追加写（默认覆盖） |

```bash
curl -T ./tool.deb "$BASE/fs/put?path=~/下载/tool.deb&mkdir=1"
```

返回 `{"ok": true, "path": "...", "bytes": 123, "append": false, "source_bytes": 123, "received_bytes": 123}`。

写入先落同目录临时文件再 `os.replace`，中途失败不会留下半截文件；
超过 `fs_max_upload_bytes` 返回 413，磁盘空间不足返回 503 `insufficient_storage`。

### 11.5 `POST /fs/mkdir` / `POST /fs/rm`

```json
{"path": "~/project/logs", "parents": true, "mode": "755"}
{"path": "~/project/tmp", "recursive": true}
```

删除根目录本身会被拒绝（403 `refuse_remove_root`）。

---

## 12. 错误处理

| HTTP | code | 典型原因 |
|---|---|---|
| 400 | `bad_request` | 通用参数错误 |
| 400 | `missing_command` / `empty_command` | 命令为空 |
| 400 | `invalid_json` | 请求体不是 JSON 对象 |
| 400 | `cwd_not_found` | 工作目录不存在 |
| 400 | `command_too_long` | 命令超过 64KB |
| 400 | `invalid_env` | 环境变量含 NUL |
| 400 | `invalid_path` / `invalid_mode` | 路径/权限参数非法 |
| 403 | `ip_not_allowed` | 来源不在允许范围 |
| 403 | `command_denied` | 命中 `command_denylist` |
| 403 | `path_not_allowed` | 文件路径越界 |
| 403 | `refuse_remove_root` | 试图删除根目录 |
| 403 | `cors_denied` | 未配置的来源发起 OPTIONS |
| 404 | `endpoint_not_found` | 路径不存在（`GET /help` 看全部接口） |
| 404 | `path_not_found` / `session_not_found` / `task_not_found` | 对象不存在 |
| 405 | `method_not_allowed` | 方法不对 |
| 409 | `session_limit_reached` | 会话数达上限 |
| 411 | `length_required` | 上传缺少 `Content-Length` |
| 413 | `request_too_large` / `upload_too_large` | 超过大小限制 |
| 429 | `rate_limited` | 请求过密 |
| 429 | `too_busy` | 并发命令已满 |
| 500 | `bind_failed` / `internal_error` | 服务端问题 |
| 503 | `exec_disabled` / `fs_disabled` / `sessions_disabled` / `probe_disabled` / `dashboard_disabled` | 功能被关 |
| 503 | `pty_unsupported` / `unsupported_platform` | 平台不支持（如探测跑在非 Linux 上） |
| 503 | `insufficient_storage` | 目标分区空间不足 |
| 504 | `timeout` / `session_write_timeout` | 服务端操作超时 |

建议的客户端处理：

- `429` → 读 `Retry-After`（或错误里的秒数）后等待；
- `503 pty_unsupported` → 改用 `/exec`，不要反复创建会话；
- `exit_code == -1` → 看 `stopped_reason`，超时就加大超时或改流式。

---

## 13. 接入示例

### 13.1 Python（纯标准库）

```python
import json
import urllib.request

BASE = "http://192.168.1.20:8767"


def call(path, payload=None, timeout=60):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


print(call("/health"))
info = call("/probe")
print(info["system"]["os"]["family"], info["system"]["arch"])
print(call("/exec", {"command": "df -h", "timeout": 15})["stdout"])
```

### 13.2 Node.js（18+，内置 fetch）

```javascript
const BASE = "http://192.168.1.20:8767";
const HEADERS = { "Content-Type": "application/json" };

const health = await (await fetch(`${BASE}/health`)).json();
const probe = await (await fetch(`${BASE}/probe`, { headers: HEADERS })).json();
const result = await (
  await fetch(`${BASE}/exec`, { method: "POST", headers: HEADERS, body: JSON.stringify({ command: "uname -a" }) })
).json();
console.log(probe.system.os.pretty_name, result.stdout);
```

### 13.3 SSE（任意语言）

```bash
curl -sN "$BASE/stream?command=ping%20-c%204%20127.0.0.1"
```

按空行（`\n\n`）切分事件；`event:` 行给类型，`data:` 行给 JSON。

### 13.4 交互会话（伪代码）

```text
id = POST /sessions {"shell":"bash"}
POST /sessions/{id}/write {"data":"sudo apt update\n"}
loop:
    r = GET /sessions/{id}/read?cursor=<cursor>&wait=3
    print r.data
    if "password for" in r.data: POST /sessions/{id}/write {"data":"<密码>\n"}
    if not r.alive: break
DELETE /sessions/{id}
```

---

## 14. 版本与兼容性

- 当前接口版本 `v1`，路径可选前缀 `/api/v1`；不兼容变更会换前缀。
- 新增字段不视为不兼容（客户端应忽略未知字段）。
- `GET /help` 与 `GET /health` 里的 `version` 可用于判断服务端版本。
- 客户端脚本 `skill/cn-desktop-bridge/scripts/bridge.py` 的退出码：
  `0` 成功、`1` 远端命令失败、`2` 网络/HTTP 错误、`3` 本地配置问题。
