# 桥接器 API 参考（写给 AI 和脚本）

目标机上运行的桥接器把「命令执行、交互终端、文件、环境探测」暴露成 HTTP 接口。
下文 `<BASE>` 指实际地址，例如 `http://192.168.1.20:8767`。

- **没有鉴权**：不需要任何请求头。服务默认不限制来源 IP（可用 `allowed_clients` 收紧），
  并且只有在目标机上手动开着窗口时才可用；每次调用都会打印在目标机的窗口里。
- 响应统一是 JSON：成功 `{"ok": true, ...}`；失败 `{"ok": false, "error": {"code","message","hint"}}`。
- 每个响应都带 `X-Request-Id`，和审计日志里的 `rid` 对应。
- 所有路径都可以加 `/api/v1` 前缀（例如 `/api/v1/exec`），等价于不带前缀。

## 0. 健康检查

```http
GET <BASE>/health
```

```json
{
  "ok": true, "status": "ok", "service": "cn-desktop-bridge",
  "name": "lab-pc", "version": "1.1.0", "hostname": "lab-pc",
  "platform": "linux", "uptime_s": 321.5, "started_at": "2026-11-22T17:00:00+08:00"
}
```

## 1. 服务信息

```http
GET <BASE>/info
```

返回名称、版本、主机名、当前用户、是否 root、监听地址、能力开关（`features`）、
各项限制（`limits`）、文件根目录（`fs_roots`）、审计状态、配置路径。

`features.sessions` 为 `false` 说明平台不支持 PTY（例如把服务跑在 Windows 上）。

## 2. 执行单条命令

```http
POST <BASE>/exec
Content-Type: application/json

{ "command": "df -h", "timeout": 30 }
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `command` | string | 必填。交给 `bash -c`（无 bash 时 `sh -c`），支持管道/重定向 |
| `timeout` | int | 秒，默认 30，上限取服务端配置 `max_timeout`（默认 600） |
| `cwd` | string | 工作目录，默认用户主目录；不存在返回 400 `cwd_not_found` |
| `login` | bool | `true` 时用 `bash -lc`，会加载 `/etc/profile`（PATH 更接近桌面环境） |
| `shell` | string | `auto`/`bash`/`sh`，默认跟随服务端配置 |
| `env` | object | 追加/覆盖环境变量 |
| `stdin` | string | 喂给命令的标准输入；不传时 stdin 是 `/dev/null` |
| `max_output_bytes` | int | 本次输出上限，默认取服务端配置（2MB） |
| `encoding` | string | `auto`（默认，先 UTF-8，失败再试 GB18030）或指定编码 |

响应：

```json
{
  "ok": true,
  "command": "df -h",
  "exit_code": 0,
  "stdout": "...",
  "stderr": "",
  "duration_ms": 42,
  "timed_out": false,
  "truncated": false,
  "stopped_reason": "completed",
  "stdout_bytes": 512,
  "stderr_bytes": 0,
  "encoding": "utf-8",
  "cwd": "/home/user",
  "shell": "bash -c",
  "signal": null
}
```

**退出码语义（重要）**

| `exit_code` | `stopped_reason` | 含义 |
|---|---|---|
| `0` | `completed` | 成功（输出为空也正常） |
| 非 0 | `completed` | 命令本身失败，结合 `stderr` 分析 |
| `-1` | `timeout` | 超时被杀，`timed_out: true` |
| `-1` | `client_closed` | 客户端断开，服务端主动杀掉 |
| 128+N | `completed` | 被信号 N 杀掉时按 shell 约定折算（如 137 = SIGKILL） |

`truncated: true` 表示输出超过上限被截断——**结论里必须说明"输出已截断"**。

## 3. 流式执行（SSE）

```http
GET  <BASE>/stream?command=ping%20-c%204%20127.0.0.1&timeout=60
POST <BASE>/stream        （JSON 体同上，适合命令很长的情况）
```

事件序列：`start` → 若干 `stdout`/`stderr` → `exit` → `end`；出错时为 `error`（随后仍是 `end`）。

```text
event: start
data: {"command": "ping ...", "timeout": 60, "request_id": "a1b2c3"}

event: stdout
data: {"data": "64 bytes from 127.0.0.1 ...\n"}

event: exit
data: {"exit_code": 0, "duration_ms": 3012, "timed_out": false, "truncated": false}

event: end
data: {}
```

服务端每 15 秒发一次 `: keepalive` 注释行；客户端断开时服务端立即杀掉子进程。

## 4. 批量执行

```http
POST <BASE>/batch

{ "commands": [
    { "name": "os", "command": "cat /etc/os-release" },
    { "name": "disk", "command": "df -h", "timeout": 10 }
] }
```

- 一次最多 20 条，**顺序执行**。
- 返回 `results` 数组，每项结构与 `/exec` 相同，外加 `name`；
  单条失败（例如命令为空）时该项是 `{"ok": false, "error": {...}}`，不影响后面的命令。

## 5. 持久交互会话（PTY）

`/exec` 的 stdin 是空的，遇到 `sudo` 密码、`y/n` 确认、TUI 程序就不行了。
会话接口给你一个真正的终端，**用绝对游标读取输出**，断线重连不丢不重。

| 操作 | 请求 | 说明 |
|---|---|---|
| 新建 | `POST /sessions` `{"shell":"bash","cwd":"~","cols":120,"rows":32,"name":"装驱动"}` | 返回 `id`/`pid`/`cursor` |
| 列表 | `GET /sessions` | `sessions[]`，含 `alive`、`idle_seconds` |
| 详情 | `GET /sessions/{id}` | 同上单项 |
| 写入 | `POST /sessions/{id}/write` `{"data":"ls -l\n"}` | `enter: true` 会自动补 `\n` |
| 读取 | `GET /sessions/{id}/read?cursor=0&wait=5&max=65536&strip=1` | 见下 |
| Ctrl+C | `POST /sessions/{id}/interrupt` | 等价于往终端写 `\x03` |
| 改窗口 | `POST /sessions/{id}/resize` `{"cols":100,"rows":40}` | TUI 程序需要 |
| 关闭 | `DELETE /sessions/{id}` | 结束时**务必**关闭，否则占着空闲额度 |

`read` 的语义：

- `cursor` 省略 → 只返回**从现在开始**的新输出（tail 模式）；
  `cursor=0` → 从缓冲区最早的数据开始（缓冲区默认保留最近 1MB）。
- `wait`（0–60 秒）→ 长轮询，没新数据时最多等这么久再返回。
- `strip=1`（默认）→ 去掉颜色/光标控制符，AI 读起来干净；TUI 场景传 `strip=0`。
- 响应字段：`data`（文本）、`cursor`（下次带回来的游标）、`dropped_bytes`（被缓冲区淘汰的字节数）、
  `has_more`（缓冲区里还有没取完的）、`alive`、`eof`。

会话空闲超过 `session_idle_timeout`（默认 1800 秒）会被自动回收，会话数量上限默认 8。

> 写入的内容会原样送进终端（可能包含密码）；目标机窗口里只显示"写入 N 字节"，不回显内容。

## 6. 环境探测

```http
GET <BASE>/probe?level=basic&raw=0
```

`level=full` 会额外跑包数量统计、`lsblk`、`dmesg` 尾巴、定时器列表；`raw=1` 附带各段原始文本。

主要结构（节选）：

```json
{
  "ok": true,
  "system": {
    "hostname": "lab-pc", "kernel": "4.19.90", "arch": "x86_64", "bits": 64,
    "virt": "kvm", "uptime_seconds": 123456, "init": "systemd",
    "os": {
      "id": "uos", "name": "UnionTech OS Desktop 20 Pro",
      "pretty_name": "UnionTech OS Desktop 20 Pro", "version": "20",
      "build": "1060", "release_id": "20", "codename": "fuyu",
      "family": "debian", "family_label": "Debian 系（apt/dpkg）",
      "vendor": "uos", "vendor_label": "统信 UOS", "package_manager": "apt",
      "files": {"/etc/os-version": true, "/etc/kylin-build": false}
    }
  },
  "hardware": {
    "cpu": {"arch": "x86_64", "model": "Intel(R) Core(TM) i5-8250U", "cores": 8},
    "memory": {"total_bytes": 16692785152, "usage_percent": 46.2, "total_human": "15.5 GB"},
    "disks": [{"mount": "/", "fstype": "ext4", "size": "100G", "used": "42G", "use_percent": "44%"}]
  },
  "desktop": {"de": "DDE", "de_label": "DDE（深度/统信桌面）", "session_type": "x11", "remote": false},
  "network": {"interfaces": [...], "default_gateway": "192.168.1.1", "dns": ["192.168.1.1"]},
  "privileges": {"user": "user", "uid": 1000, "groups": ["sudo"], "is_root": false, "sudo_nopasswd": true},
  "runtime": {"python3": "3.7.3", "node": "18.19.0"},
  "tools": {"apt": true, "dnf": false, "systemctl": true},
  "security": {"selinux": "disabled", "apparmor": null, "firewall": "ufw:inactive"},
  "notes": ["这是 deb 系系统：安装软件用 apt/dpkg，不要照抄 yum 命令。", "..."]
}
```

平台限制：探测只能在 Linux 上跑（目标机就是 Linux）；在别的平台调用会返回 503 `unsupported_platform`。

## 7. 系统命令速查

```http
GET <BASE>/cheatsheet?task=install
```

返回结构：

```json
{
  "ok": true,
  "family": "debian", "family_label": "Debian 系（apt/dpkg）",
  "vendor": "uos", "vendor_label": "统信 UOS",
  "desktop": "DDE", "desktop_label": "DDE（深度/统信桌面）",
  "tasks": [
    {
      "id": "install", "title": "安装软件", "keywords": ["安装", "install", "apt"],
      "placeholders": ["pkg"],
      "commands": [
        {"cmd": "sudo apt install -y <pkg>", "note": null, "requires_root": true,
         "tools": ["apt"], "available": true, "missing": []}
      ]
    }
  ],
  "notes": ["..."]
}
```

`available: false` 表示这台机器缺少对应工具（`missing` 里列出），**不要执行那条**。
`task` 可取：`system-version`、`arch-cpu`、`memory`、`disk`、`network`、`ports`、`process`、
`service`、`logs`、`install`、`uninstall`、`search-package`、`which-package`、`repo`、`desktop`、
`control-center`、`screenshot`、`display`、`hostname`、`time`、`firewall`、`selinux`、`ssh`、
`hardware`、`gpu`、`user`、`boot`、`container`、`python`、`locale`、`proxy`、`printer`、
`input-method`、`net-test`。

## 8. 文件

| 操作 | 请求 | 说明 |
|---|---|---|
| 列目录 | `GET /fs/list?path=~&hidden=1&limit=2000` | `entries[]`：`name`/`type`/`size`/`mode`/`mtime`/`target` |
| 属性 | `GET /fs/stat?path=~/a.txt` | 类型、大小、权限、读写执行、子项数 |
| 下载 | `GET /fs/get?path=~/a.iso` | 原始字节，`Content-Disposition` 带文件名 |
| 上传 | `PUT /fs/put?path=~/a.deb&mode=644&mkdir=1` | **请求体即文件内容，必须带 `Content-Length`** |
| 建目录 | `POST /fs/mkdir` `{"path":"~/x","parents":true}` | `mode` 可用八进制字符串 |
| 删除 | `POST /fs/rm` `{"path":"~/x","recursive":true}` | 删根目录本身会被拒绝 |

- 所有路径必须落在服务端 `fs_roots` 内（默认 `~`、`/tmp`、`/var/tmp`），越界返回 403 `path_not_allowed`。
- 上传上限默认 64MB，超限返回 413；先写临时文件再原子替换，不会留下半截文件。

## 9. 其它

- `GET /help` —— 机器可读的接口清单（含每个接口的参数说明）。
- `GET /audit/tail?lines=50` —— 最近的审计记录（JSONL 原文，含命令与退出码，不含输出正文）。
- `GET /` —— 浏览器仪表盘（不依赖外网资源，打开即用，不需要令牌）。
- `GET /favicon.ico` —— 图标。

## 10. 错误码

| HTTP | `error.code` | 含义 |
|---|---|---|
| 400 | `bad_request` / `missing_command` / `invalid_json` / `cwd_not_found` / `command_too_long` / `invalid_env` | 请求参数问题 |
| 403 | `ip_not_allowed` / `command_denied` / `path_not_allowed` / `cors_denied` / `refuse_remove_root` | 被策略拒绝 |
| 404 | `endpoint_not_found` / `path_not_found` / `session_not_found` / `task_not_found` | 对象不存在 |
| 405 | `method_not_allowed` | 方法不对 |
| 409 | `session_limit_reached` | 会话数达上限 |
| 411 | `length_required` | 上传没带 `Content-Length` |
| 413 | `request_too_large` / `upload_too_large` | 超过大小限制 |
| 429 | `rate_limited` / `too_busy` | 限流 / 并发满 |
| 503 | `exec_disabled` / `fs_disabled` / `sessions_disabled` / `probe_disabled` / `pty_unsupported` / `unsupported_platform` | 能力被关闭或平台不支持 |
| 504 | `timeout` / `session_write_timeout` | 服务端操作超时 |

## 11. curl 速查

```bash
BASE=http://192.168.1.20:8767

curl -s $BASE/health
curl -s $BASE/probe | head -c 2000
curl -s -H "Content-Type: application/json" -d '{"command":"uname -a"}' $BASE/exec
curl -sN "$BASE/stream?command=dmesg%20%7C%20tail%20-n%205"
curl -s -T local.deb "$BASE/fs/put?path=~/下载/local.deb&mkdir=1"
curl -s -o out.log "$BASE/fs/get?path=/var/log/syslog"
```
