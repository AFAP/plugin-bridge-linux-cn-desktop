# 国产桌面 AI 桥接器 · CN Desktop Bridge

<div align="center">
  <a href="README.md">中文</a> · <b>English</b>
</div>

> **A visible debugging window for China-made Linux desktops.**
> UOS, Kylin, NeoKylin and openKylin machines usually have no SSH, unknown hardware,
> and distro-specific commands. Double-click one foreground service on the target machine
> and an AI on the same LAN can probe the environment, run commands, open a terminal and
> move files — with **every call printed live in that window**.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/AFAP/plugin-bridge-linux-cn-desktop)](https://github.com/AFAP/plugin-bridge-linux-cn-desktop/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/AFAP/plugin-bridge-linux-cn-desktop/ci.yml?label=CI)](https://github.com/AFAP/plugin-bridge-linux-cn-desktop/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.6%2B-3776AB?logo=python)](https://www.python.org/)

**Two ways to use it, one API:**

| You are | How to use it |
|---|---|
| 🎯 **DeepSeek Harness user** | Install the skill, then say "look at that UOS machine on the LAN" |
| 🌐 **Any AI / script** | The bridge is a **LAN REST API** (HTTP / SSE); `curl` works too |

---

## 1. What problem it solves

Adapting software to Chinese domestic (信创) desktops looks like this:

- the target UOS / Kylin machine has **no SSH**, only a desktop;
- nobody knows its exact version, or whether the CPU is x86_64, aarch64 or loongarch64;
- installing a package fails because it is `apt` on one machine and `dnf` on another;
- and letting an AI run commands there feels risky when you cannot see what it does.

This project runs a **foreground, window-based HTTP service** on the target machine:
the window scrolls every request, the command text and the result. Close the window and
the service is gone — no daemon, no autostart, no forgotten listening port.

```
┌────────────────────┐        HTTP / SSE        ┌──────────────────────────────┐
│ Your machine (AI)  │ ───────────────────────▶ │ Target (UOS / Kylin)         │
│ DeepSeek Harness   │   192.168.1.20:8767      │ foreground window service    │
│ curl / scripts     │ ◀─────────────────────── │ shell / PTY / files / probe  │
└────────────────────┘  JSON, no auth, open sources  └──────────────┬───────────────┘
                                                                │ live log
                                                         ┌──────▼──────┐
                                                         │  the window │
                                                         └─────────────┘
```

> 💡 The other side of the same idea as the [Qizhi bastion bridge](https://github.com/AFAP/plugin-bastion-bridge-qizhi):
> there a bastion-issued SSH session becomes an API; here an API is opened directly on a
> domestic desktop that has **no SSH at all**, with every call laid out in the window.

## 2. Features

- 🪟 **Visible window, no background mode** — every request, command and result is printed
  live; closing the window stops the service. **No authentication and no source restriction
  by default**: use it only on trusted networks, not as a permanent service.
- ✅ **Zero dependency, single-folder deployment** — only Python 3.6+ (UOS 20 and Kylin V10
  ship 3.7). No pip, no internet, no root.
- ✅ **Double-click to start** — `install.sh` creates a desktop icon; the window shows the
  address and starts scrolling requests.
- ✅ **Environment probe** — `GET /probe` returns distro/vendor/build, CPU, memory, disks,
  desktop (DDE/UKUI), X11/Wayland, sudo status, runtimes, available tools and notes.
- ✅ **Distro-aware cheatsheet** — `GET /cheatsheet` returns commands filtered by the tools
  that actually exist on that machine (apt vs dnf, vendor files, DDE vs UKUI).
- ✅ **Three execution modes** — `/exec`, streaming `/stream` (SSE), persistent PTY `/sessions`
  (for `sudo` passwords, `y/n` prompts and TUI programs).
- ✅ **File transfer** — `/fs/*` list/upload/download/mkdir/rm, jailed to `~`, `/tmp`, `/var/tmp`.
- ✅ **LAN discovery** — UDP 8767 broadcast, so the client can find the machine by itself.
- ✅ **Offline dashboard** — open `http://<target-ip>:8767/`, no token, no CDN.
- ✅ **Audit trail** — besides the window, a JSONL audit log records command, exit code and source IP.

## 3. Preview

**Target machine: the window scrolls requests live**

```text
── CN Desktop Bridge v1.1.1 ──────────────────────────────────────
  Name        lab-pc
  Listen      http://0.0.0.0:8767  (reachable on the LAN)
  LAN address http://192.168.1.20:8767
  Sources     unrestricted (any IP; no auth, use only on trusted networks)
  Auth        none
  Config      /home/user/.config/cn-desktop-bridge/config.json
  Log         /home/user/.config/cn-desktop-bridge/logs/bridge.log
  Audit       /home/user/.config/cn-desktop-bridge/logs/audit.jsonl
  Every request, command and result is printed live in this window
  Close the window or press Ctrl+C to stop (no background mode)
────────────────────────────────────────────────────────────────

  Waiting for requests… (each one is printed here)

10:21:07 #0001 ← 192.168.1.35   POST   /exec                    200    63ms
        │ › 命令: uname -a
        │   退出码 0 · 63ms · completed · stdout 89B / stderr 0B
        │   Linux lab-pc 4.19.90-... x86_64 GNU/Linux
10:21:09 #0002 ← 192.168.1.35   GET    /probe                   200  1203ms
        │ › 环境探测（basic）
        │   统信 UOS 20 · x86_64 · debian/apt
10:21:12 #0003 ← 192.168.1.35   PUT    /fs/put                  200   210ms
        │ › 上传: /home/user/下载/tool.deb
        │   10485760 字节 · 权限 0o644
```

**Host machine: the built-in dashboard (`http://<target-ip>:8767/`, no token)**

![Dashboard](screenshot/仪表盘.png)

> The screenshot comes from a development machine; on UOS / Kylin it shows the real
> distribution, desktop environment and probe data.

## 4. Repository layout

```text
plugin-bridge-linux-cn-desktop/
├── bridge_server.py            # target-side entry (foreground window; status/config/flags)
├── bridge/                     # target-side package (stdlib only, Python 3.6+)
│   ├── server.py               #   HTTP routes, rate limit, SSE, audit, window log
│   ├── runner.py               #   one-shot commands (timeout/process-group/output cap/encoding)
│   ├── sessions.py             #   persistent PTY sessions (ring buffer + absolute cursor)
│   ├── probe.py                #   environment probe script and parsers
│   ├── knowledge.py            #   distro knowledge base (apt/rpm + vendor differences)
│   ├── fsapi.py                #   file access inside allowed roots
│   ├── security.py             #   source IP policy, rate limit, command denylist
│   ├── console.py              #   window log and startup banner (the product UI)
│   ├── discovery.py            #   LAN UDP discovery
│   ├── audit.py / config.py    #   audit log / configuration
│   └── dashboard.html          #   offline dashboard
├── launcher/                   # target side: start script, desktop icon, install/uninstall
│   ├── start.sh                #   foreground start (what the icon runs)
│   ├── install.sh / uninstall.sh
│   ├── cn-desktop-bridge.desktop.in / icon.svg
│   └── 使用说明.txt             #   first readme copied to the target
├── skill/cn-desktop-bridge/    # host side: DeepSeek Harness skill
│   ├── SKILL.md                #   the AI playbook
│   ├── scripts/bridge.py       #   CLI client (called by the AI)
│   └── references/             #   API reference / troubleshooting / distro cheatsheet
├── docs/
│   ├── API.md                  #   full API reference
│   ├── 部署指南.md              #   deployment guide
│   └── 国产系统速查.md          #   UOS / Kylin / NeoKylin command map
├── scripts/install.ps1         # one-command skill installer (host side)
├── tools/pack.py               # build the target bundle (dist/*.tar.gz)
└── tests/                      # unit + integration tests (stdlib unittest)
```

## 5. Quick start

**One line on the target (with GitHub access — clone and install the desktop icon):**

```bash
git clone https://github.com/AFAP/plugin-bridge-linux-cn-desktop.git && cd plugin-bridge-linux-cn-desktop && sh install.sh
```

Then double-click the "国产桌面 AI 桥接器" icon. **On the host**, install the AI skill:

```powershell
git clone https://github.com/AFAP/plugin-bridge-linux-cn-desktop.git; powershell -ExecutionPolicy Bypass -File plugin-bridge-linux-cn-desktop\scripts\install.ps1
```

### 5.1 Target machine (offline / intranet, recommended)

```bash
# 1) Copy the bundle over (USB stick, share, intranet download)
tar -xzf cn-desktop-bridge-1.1.1.tar.gz
cd cn-desktop-bridge-1.1.1

# 2) Install the desktop icon (current user only, no root)
sh install.sh

# 3) Double-click the icon; or start from a terminal
sh start.sh
```

### 5.2 Host machine (where the AI runs)

```powershell
# Install the DeepSeek Harness skill (optional; the CLI works on its own)
powershell -ExecutionPolicy Bypass -File scripts\install.ps1

# Register the target (same name overwrites)
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" `
       targets add uos1 http://192.168.1.20:8767

# Self-check: two ✓ lines and you are good
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" selfcheck

# Fingerprint the machine
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" probe

# Run commands / ask which package commands fit
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" exec "df -h"
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" cheatsheet --task install
```

Don't know the target IP? Scan the LAN:

```powershell
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" discover
```

## 6. Usage and deployment

### 6.1 Start and stop

| Case | Command |
|---|---|
| Double-click / foreground | desktop icon, or `sh start.sh` |
| Stop | `Ctrl+C` in the window, or close the window |
| Status | `python3 bridge_server.py --status` (on the target) |
| Change port | `sh start.sh --port 8768` |
| Loopback only | `sh start.sh --host 127.0.0.1` |
| No request log | `sh start.sh --quiet` |

Closing the window stops the service; **there is no background mode**. Keep the window or
terminal open for long debugging sessions.

### 6.2 Verify

```bash
ss -lntp | grep 8767                       # should show 0.0.0.0:8767
curl -s http://127.0.0.1:8767/health
curl -s -H "Content-Type: application/json" -d '{"command":"uname -a"}' http://127.0.0.1:8767/exec
```

The window must show the matching request line and command output immediately.
From another machine, `curl http://<target-ip>:8767/health` proves LAN reachability
(if it fails, check the firewall first).

### 6.3 Firewall

```bash
# UOS / Debian family (ufw usually not installed by default)
sudo ufw allow 8767/tcp
# Kylin / RPM family
sudo firewall-cmd --add-port=8767/tcp --permanent && sudo firewall-cmd --reload
```

### 6.4 Upgrade and uninstall

```bash
# Upgrade: stop the window → unpack the new version → reinstall the icon
sh install.sh
# Uninstall (keep config and logs)
sh uninstall.sh
# Uninstall and purge config
sh uninstall.sh --purge
```

Full steps (offline deployment, systemd notes, field checklist) in [docs/部署指南.md](docs/部署指南.md).

## 7. API quick reference

Full reference (fields, examples, error codes): [docs/API.md](docs/API.md). **No auth headers are needed.**

| Action | Request |
|---|---|
| Health | `GET /health` |
| Service info and limits | `GET /info` |
| Environment probe | `GET /probe?level=basic&raw=0` |
| Command cheatsheet | `GET /cheatsheet?task=install` |
| Run a command | `POST /exec` `{"command":"df -h","timeout":30}` |
| Stream output | `GET /stream?command=dmesg%20%7C%20tail` |
| Batch | `POST /batch` `{"commands":[{"name":"a","command":"uname -a"}]}` |
| New PTY session | `POST /sessions` `{"shell":"bash","cols":120,"rows":32}` |
| Write / read session | `POST /sessions/{id}/write` `{"data":"ls\n"}` / `GET /sessions/{id}/read?cursor=0&wait=5` |
| List / download / upload | `GET /fs/list?path=~` / `GET /fs/get?path=~/a.log` / `PUT /fs/put?path=~/a.deb` |
| Endpoint list | `GET /help` |

```bash
BASE=http://192.168.1.20:8767

curl -s $BASE/health
curl -s $BASE/probe | head -c 1500
curl -s -H "Content-Type: application/json" \
     -d '{"command":"cat /etc/os-release"}' $BASE/exec
```

Response (excerpt):

```json
{
  "ok": true,
  "exit_code": 0,
  "stdout": "NAME=\"UnionTech OS Desktop 20 Pro\"\n...",
  "stderr": "",
  "duration_ms": 18,
  "timed_out": false,
  "truncated": false,
  "stopped_reason": "completed"
}
```

## 8. Configuration

Config file: `~/.config/cn-desktop-bridge/config.json` (created on first start).

| Key | Default | Meaning |
|---|---|---|
| `bind_host` | `0.0.0.0` | Listen address; use `127.0.0.1` for local-only |
| `port` | `8767` | HTTP port (UDP discovery uses the same number) |
| `allowed_clients` | `["*"]` | Unrestricted by default; `[]` = private/loopback only; or list CIDRs |
| `allow_public` | `false` | Only when `allowed_clients` is empty: allow non-private sources |
| `exec_enabled` / `sessions_enabled` / `fs_enabled` / `probe_enabled` | `true` | Feature switches |
| `default_timeout` / `max_timeout` | `30` / `600` | Command timeout in seconds |
| `max_output_bytes` | `2097152` | Per-stream output cap, truncated beyond |
| `max_concurrent_commands` | `4` | Concurrent command cap |
| `session_max` / `session_idle_timeout` | `8` / `1800` | PTY session count and idle reaping |
| `session_buffer_bytes` | `1048576` | Output buffer per session |
| `fs_roots` | `["~","/tmp","/var/tmp"]` | Filesystem jail roots |
| `fs_max_upload_bytes` | `67108864` | Max upload size (64MB) |
| `rate_limit_per_minute` | `600` | Requests per IP per minute |
| `command_denylist` | `[]` | Optional regex denylist |
| `audit_enabled` | `true` | JSONL audit log (`logs/audit.jsonl`) |
| `discovery_enabled` / `discovery_port` | `true` / `8767` | LAN UDP discovery |
| `dashboard_enabled` | `true` | Browser dashboard |
| `console_requests` | `true` | Print every request in the window |
| `console_commands` | `true` | Print command text and output preview |
| `console_output_preview_lines` / `console_output_preview_chars` | `6` / `1200` | Output preview size |
| `log_level` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

Priority: defaults < config file < environment variables (`CN_BRIDGE_PORT`, …) < CLI flags.

Common commands:

```bash
python3 bridge_server.py --status        # is it running? (on the target)
python3 bridge_server.py --print-config  # print configuration
python3 bridge_server.py --port 8768     # change port
python3 bridge_server.py --quiet         # disable the request log
```

## 9. Logs and troubleshooting

Log directory: `~/.config/cn-desktop-bridge/logs/`

| File | Content |
|---|---|
| `bridge.log` | Runtime log (rotating, 5×5MB) |
| `audit.jsonl` | Audit records: time, source IP, command, exit code, duration (no output body) |

| Symptom | What to check |
|---|---|
| Host cannot connect | Is the target window still open? `ss -lntp \| grep 8767` on `0.0.0.0`? Firewall? Same subnet? |
| No requests in the window | Window open? Client pointing at the right IP/port? `--quiet` enabled? |
| 403 `ip_not_allowed` | The target has an `allowed_clients` allowlist that excludes this source; adjust it or the network |
| 429 `rate_limited` | Too many requests (default 600/min); slow down |
| Double-click does nothing | `chmod +x *.sh`; mark the launcher trusted; run `sh start.sh` in a terminal |
| `Python 3.6+ required` | `sudo apt install -y python3` / `sudo dnf install -y python3` |
| Command `exit=127` | Command missing: check `cheatsheet` or `command -v` |
| Garbled Chinese | The client tries UTF-8 then GB18030; inspect `encoding` in `--json` |

Full guide: [skill/cn-desktop-bridge/references/troubleshooting.md](skill/cn-desktop-bridge/references/troubleshooting.md).

## 10. Security and compliance (read this)

**The service has no authentication and, by default, no source restriction.** It is designed
as a debugging window that a human opens and closes:

- **Any source that can reach the port may connect by default**; tighten with `allowed_clients`;
- **No background, no autostart**: window open = service up, window closed = service gone;
- Per-IP rate limiting; **file access is jailed** to the configured roots;
- Audit log records commands and exit codes, **never command output**;
- Optionally block risky commands with `command_denylist`; `--allow-clients` restricts at launch.

Still be careful:

- **Anyone on the same network can call it** (that is what "no auth, unrestricted sources"
  means); use it on trusted networks only;
- **Never** expose the port to the internet; do not leave it running unattended on shared machines;
- Confirm destructive commands (`rm -rf`, `mkfs`, partition changes, stopping critical
  services) with a human before running them;
- Threat model and details: [SECURITY.md](SECURITY.md).

## 11. FAQ

**Q: Why no authentication?**
A: It is a temporary tool for domestic-desktop adaptation debugging: a human opens the
window and closes it when done. A token would turn "give the address to the AI" into a
two-step operation. The boundary is "opened and closed by hand"; sources are unrestricted by
default (`allowed_clients` can restrict them), and the window prints every call so you can
see what the AI did. If you need auth or a long-running service, use SSH plus an ops
platform, or put an authenticating reverse proxy in front of the port.

**Q: Why no background mode?**
A: Background mode makes "a listening port I forgot about" the normal case — exactly what a
debugging tool should avoid. Close the window and it stops; no daemon logs, predictable behavior.

**Q: Why Python instead of one static binary?**
A: Domestic desktops ship Python 3 (UOS 20 and Kylin V10 both have 3.7), so a copied folder
just runs, and the code can be read and patched on site. Cross-compiling for
x86_64/aarch64/loongarch64/mips64 costs more to maintain. If you need a binary, bundle
`bridge/` with PyInstaller/Nuitka — the API stays the same.

**Q: Is root required?**
A: No. The service runs as the logged-in user; privileged work goes through a PTY session
with `sudo`, exactly like a human at the terminal.

**Q: How do I manage multiple targets?**
A: `bridge.py targets add` registers any number of machines; switch with `--target`.

## 12. Development and build

```bash
# Full test suite (stdlib unittest, cross-platform; PTY tests run on Linux only)
python -m unittest discover -s tests -t . -v

# API and window-log tests only
python -m unittest tests.test_http tests.test_console -v

# Build the target bundle
python tools/pack.py
```

Module layers: entry `bridge_server.py` → config `bridge/config.py` → HTTP `bridge/server.py`
→ execution `bridge/runner.py` / sessions `bridge/sessions.py` / files `bridge/fsapi.py`
→ probe and knowledge `bridge/probe.py` + `bridge/knowledge.py`; all window output goes
through `bridge/console.py`.

Release flow: push a tag (e.g. `v1.1.1`) → GitHub Actions (`.github/workflows/release.yml`)
runs tests and shellcheck → builds `cn-desktop-bridge-<version>.tar.gz` plus SHA-256 →
publishes a Release; `workflow_dispatch` allows a manual run.

## 13. Related documents

- [docs/API.md](docs/API.md) — full API reference
- [docs/部署指南.md](docs/部署指南.md) — deployment, firewall, upgrade
- [docs/国产系统速查.md](docs/国产系统速查.md) — UOS / Kylin / NeoKylin command map
- [skill/cn-desktop-bridge/SKILL.md](skill/cn-desktop-bridge/SKILL.md) — AI playbook
- [SECURITY.md](SECURITY.md) — security boundary and risks
- [CHANGELOG.md](CHANGELOG.md) — version history

## 14. License

[MIT](LICENSE) © plugin-bridge-linux-cn-desktop contributors

> Disclaimer: this tool is for authorized operations, adaptation and testing only. You must
> have permission to operate the target machines; misuse is your own responsibility.
