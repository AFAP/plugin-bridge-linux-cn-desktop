# 国产桌面 AI 桥接器 · CN Desktop Bridge

<div align="center">
  <b>中文</b> · <a href="README.en.md">English</a>
</div>

> **给信创桌面开一个"看得见"的调试窗口。**
> 统信 UOS、银河麒麟、中标麒麟这些机器没有 SSH、环境各异、命令还不一样——
> 在目标机上双击启动一个前台窗口服务，局域网里的 AI 就能探测环境、执行命令、开终端、传文件，
> 而**你在窗口里能看到它做的每一件事**。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/AFAP/plugin-bridge-linux-cn-desktop)](https://github.com/AFAP/plugin-bridge-linux-cn-desktop/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/AFAP/plugin-bridge-linux-cn-desktop/ci.yml?label=CI)](https://github.com/AFAP/plugin-bridge-linux-cn-desktop/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.6%2B-3776AB?logo=python)](https://www.python.org/)

**两种用法，同一套接口：**

| 你的角色 | 怎么用 |
|---|---|
| 🎯 **DeepSeek Harness 用户** | 安装技能包，在对话里说"帮我看看局域网那台 UOS"，AI 按技能说明调用 |
| 🌐 **任何 AI / 脚本** | 桥接器本质是**局域网 REST API**（HTTP / SSE），curl 也能调 |

---

## 1. 它解决了什么问题

做信创适配的人都有这段经历：

- 现场那台 UOS / 麒麟**没有 SSH**，只有一个桌面；
- 不知道它到底是什么版本、什么 CPU 架构（兆芯？飞腾？龙芯？）；
- 想装个东西，不确定该 `apt` 还是 `yum`，命令敲下去 `command not found`；
- 想让 AI 帮忙，又**怕它在机器上乱敲命令**，看不到它在干什么。

所以这个工具的做法是：**在目标机上开一个前台窗口服务**，窗口里实时滚动
"谁、什么时候、调用了什么、结果如何"；AI 通过局域网调接口，你全程看得见。
关闭窗口 = 服务停止，没有后台进程、没有开机自启、不会留下监听端口。

```
┌──────────────────┐        HTTP / SSE        ┌──────────────────────────────┐
│  本机（跑 AI）    │ ───────────────────────▶ │  目标机（UOS / 麒麟）          │
│  DeepSeek Harness│   192.168.1.20:8767      │  双击启动的前台窗口            │
│  / curl / 脚本    │ ◀─────────────────────── │  shell / PTY / 文件 / 探测     │
└──────────────────┘  JSON（无鉴权，默认不限来源） └──────────────┬───────────────┘
                                                              │ 实时打印
                                                        ┌─────▼─────────────┐
                                                        │ 你看着的那个窗口   │
                                                        └───────────────────┘
```

> 💡 和「堡垒机桥接器」系列（[plugin-bastion-bridge-qizhi](https://github.com/AFAP/plugin-bastion-bridge-qizhi)）
> 是同一思路的另一面：那边把堡垒机下发的 SSH 会话变成 API，
> 这边在**没有 SSH** 的信创桌面上直接开出 API，并且把调用过程摊在窗口里。

## 2. 功能特性

- 🪟 **显性窗口，没有后台**：前台启动，窗口里实时打印每个请求、命令正文、退出码、
  耗时和输出预览；关窗口即停止。**不做鉴权，默认不限制来源 IP**——请只在可信网络使用，
  不是常驻服务。
- ✅ **零依赖、单目录部署**：目标机只要有 Python 3.6+（UOS 20 / 麒麟 V10 都自带 3.7），
  拷过去就能跑；不需要 pip、不需要联网、不需要 root。
- ✅ **双击即用**：`install.sh` 生成桌面图标与应用菜单项，双击弹出窗口。
- ✅ **环境探测**：一条 `/probe` 拿到发行版/厂商/构建号、CPU 架构、内存磁盘、桌面环境
  （DDE/UKUI）、X11/Wayland、sudo 是否免密、已装运行时与可用工具，并给出针对性提示。
- ✅ **国产系统命令速查**：`/cheatsheet` 按**这台机器真实存在的工具**过滤命令，
  装软件、看服务、查端口、开 SSH、放行防火墙，都给出对得上的写法。
- ✅ **三种执行方式**：一次性 `/exec`、流式 `/stream`（SSE）、持久 PTY `/sessions`
  （`sudo` 要密码、安装器要 `y/n`、TUI 程序，都靠它）。
- ✅ **文件传输**：`/fs/*` 支持列目录、上传、下载、建目录、删除，限制在 `~`、`/tmp` 等白名单根目录内。
- ✅ **局域网发现**：UDP 8767 广播，本机 `bridge.py discover` 自动找到机器，不用问 IP。
- ✅ **内置仪表盘**：浏览器打开 `http://<目标IP>:8767/`，直接执行命令、看探测结果、
  生成速查清单——纯离线页面，不依赖任何 CDN。
- ✅ **审计留痕**：窗口之外还写 JSONL 审计（命令、退出码、来源 IP），方便事后回看。

## 3. 效果预览

**目标机：窗口里实时滚动请求流水**

```text
── 国产桌面 AI 桥接器 v1.1.0 ────────────────────────────────────
  名称        lab-pc
  监听        http://0.0.0.0:8767  （局域网可访问）
  局域网地址  http://192.168.1.20:8767
  来源限制    不限制（允许任意 IP；无鉴权，请只在可信网络使用）
  鉴权        无
  配置文件    /home/user/.config/cn-desktop-bridge/config.json
  日志        /home/user/.config/cn-desktop-bridge/logs/bridge.log
  审计        /home/user/.config/cn-desktop-bridge/logs/audit.jsonl
  窗口里会实时打印每个请求、命令正文和执行结果
  关闭窗口或按 Ctrl+C 即停止服务（没有后台模式）
──────────────────────────────────────────────────────────────

  等待请求…（每个请求会实时打印在这里）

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

**本机：内置仪表盘（浏览器打开 `http://<目标IP>:8767/`，无需令牌）**

![仪表盘](screenshot/仪表盘.png)

> 截图取自开发机；在 UOS / 麒麟目标机上会显示真实的发行版、桌面环境与探测数据。

## 4. 目录结构

```text
plugin-bridge-linux-cn-desktop/
├── bridge_server.py            # 目标机入口（前台窗口；状态/配置/参数）
├── bridge/                     # 目标机服务端（纯标准库，Python 3.6+）
│   ├── server.py               #   HTTP 路由、限流、SSE、审计、窗口流水
│   ├── runner.py               #   一次性命令执行（超时/进程组回收/输出上限/编码回退）
│   ├── sessions.py             #   持久 PTY 会话（环形缓冲 + 绝对游标）
│   ├── probe.py                #   环境探测脚本与解析（UOS/麒麟专有文件）
│   ├── knowledge.py            #   国产系统命令知识库（apt/rpm + 厂商差异）
│   ├── fsapi.py                #   受限根目录的文件读写
│   ├── security.py             #   来源 IP 策略、限流、命令黑名单
│   ├── console.py              #   窗口流水与启动信息（这个产品的"界面"）
│   ├── discovery.py            #   局域网 UDP 广播发现
│   ├── audit.py / config.py    #   审计日志 / 配置
│   └── dashboard.html          #   离线仪表盘
├── launcher/                   # 目标机侧：启动脚本、桌面图标、安装/卸载
│   ├── start.sh                #   前台启动（双击图标走这里）
│   ├── install.sh / uninstall.sh
│   ├── cn-desktop-bridge.desktop.in / icon.svg
│   └── 使用说明.txt             #   拷到目标机的第一份说明
├── skill/cn-desktop-bridge/    # 本机侧：DeepSeek Harness 技能
│   ├── SKILL.md                #   AI 的操作手册
│   ├── scripts/bridge.py       #   命令行客户端（AI 直接调用）
│   └── references/             #   接口参考 / 排错 / 国产系统速查
├── docs/
│   ├── API.md                  #   完整接口文档
│   ├── 部署指南.md              #   目标机部署、防火墙、升级
│   └── 国产系统速查.md          #   UOS / 麒麟 / 中标麒麟 命令对照
├── scripts/install.ps1         # 本机一键安装技能
├── tools/pack.py               # 打目标机分发包（dist/*.tar.gz）
└── tests/                      # 单元 + 集成测试（标准库 unittest）
```

## 5. 快速开始

**目标机最快一步（能访问 GitHub 时，克隆 + 装桌面图标）：**

```bash
git clone https://github.com/AFAP/plugin-bridge-linux-cn-desktop.git && cd plugin-bridge-linux-cn-desktop && sh install.sh
```

装完双击桌面上的「国产桌面 AI 桥接器」即可。**本机**安装 AI 技能：

```powershell
git clone https://github.com/AFAP/plugin-bridge-linux-cn-desktop.git; powershell -ExecutionPolicy Bypass -File plugin-bridge-linux-cn-desktop\scripts\install.ps1
```

### 5.1 目标机（离线 / 内网，推荐）

```bash
# 1) 拷过去并解压（U 盘 / 共享目录 / 内网下载都行）
tar -xzf cn-desktop-bridge-1.1.0.tar.gz
cd cn-desktop-bridge-1.1.0

# 2) 安装桌面图标（只写当前用户目录，不需要 root）
sh install.sh

# 3) 双击桌面上的「国产桌面 AI 桥接器」；或者命令行启动
sh start.sh
```

### 5.2 本机（跑 AI 的机器）

```powershell
# 安装 DeepSeek Harness 技能（可选；不用 DSH 也可以直接用客户端脚本）
powershell -ExecutionPolicy Bypass -File scripts\install.ps1

# 登记目标机（同名会覆盖）
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" `
       targets add uos1 http://192.168.1.20:8767

# 自检：两行 ✓ 就可以开工
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" selfcheck

# 摸清这台机器
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" probe

# 执行命令 / 装软件该用什么命令
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" exec "df -h"
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" cheatsheet --task install
```

不知道目标机 IP？在同一个局域网里扫一下：

```powershell
python "$env:USERPROFILE\.dsh\skills\cn-desktop-bridge\scripts\bridge.py" discover
```

## 6. 使用与部署

### 6.1 启动与停止

| 场景 | 命令 |
|---|---|
| 双击图标 / 前台启动 | 双击桌面图标，或 `sh start.sh` |
| 停止 | 窗口里按 `Ctrl+C`，或直接关闭窗口 |
| 看状态 | `python3 bridge_server.py --status`（目标机本地执行） |
| 换端口 | `sh start.sh --port 8768` |
| 只给本机用 | `sh start.sh --host 127.0.0.1` |
| 关闭请求流水 | `sh start.sh --quiet` |

窗口关闭服务即停，**没有后台模式**；需要长时间调试就保持窗口/终端开着。

### 6.2 验证

```bash
ss -lntp | grep 8767                       # 应为 0.0.0.0:8767
curl -s http://127.0.0.1:8767/health
curl -s -H "Content-Type: application/json" -d '{"command":"uname -a"}' http://127.0.0.1:8767/exec
```

执行最后一条时，窗口里应立刻出现对应的请求流水与命令输出。
另一台机器用 `curl http://<目标IP>:8767/health` 验证局域网可达（不通先查防火墙）。

### 6.3 防火墙

```bash
# UOS / Debian 系（默认常常没装 ufw）
sudo ufw allow 8767/tcp
# 麒麟 / RPM 系
sudo firewall-cmd --add-port=8767/tcp --permanent && sudo firewall-cmd --reload
```

### 6.4 升级与卸载

```bash
# 升级：停窗口 → 解压新版本 → 重新安装桌面入口
sh install.sh
# 卸载（保留配置与日志）
sh uninstall.sh
# 卸载并清配置
sh uninstall.sh --purge
```

详细步骤（含离线部署、systemd 说明、现场核查清单）见 [docs/部署指南.md](docs/部署指南.md)。

## 7. API 速查

完整说明（字段、示例、错误码）见 [docs/API.md](docs/API.md)。**没有鉴权，不需要任何请求头。**

| 操作 | 请求 |
|---|---|
| 健康检查 | `GET /health` |
| 服务信息与限制 | `GET /info` |
| 环境探测 | `GET /probe?level=basic&raw=0` |
| 命令速查 | `GET /cheatsheet?task=install` |
| 执行命令 | `POST /exec` `{"command":"df -h","timeout":30}` |
| 流式执行 | `GET /stream?command=dmesg%20%7C%20tail` |
| 批量执行 | `POST /batch` `{"commands":[{"name":"a","command":"uname -a"}]}` |
| 新建交互会话 | `POST /sessions` `{"shell":"bash","cols":120,"rows":32}` |
| 写入 / 读取会话 | `POST /sessions/{id}/write` `{"data":"ls\n"}` / `GET /sessions/{id}/read?cursor=0&wait=5` |
| 列目录 / 下载 / 上传 | `GET /fs/list?path=~` / `GET /fs/get?path=~/a.log` / `PUT /fs/put?path=~/a.deb` |
| 接口清单 | `GET /help` |

```bash
BASE=http://192.168.1.20:8767

curl -s $BASE/health
curl -s $BASE/probe | head -c 1500
curl -s -H "Content-Type: application/json" \
     -d '{"command":"cat /etc/os-release"}' $BASE/exec
```

响应（节选）：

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

## 8. 配置项

配置文件：`~/.config/cn-desktop-bridge/config.json`（首次启动自动生成）。

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `bind_host` | `0.0.0.0` | 监听地址；只想本机调试可改 `127.0.0.1` |
| `port` | `8767` | HTTP 端口（UDP 发现默认同号） |
| `allowed_clients` | `["*"]` | 默认不限制来源；`[]`=仅内网；可写 `192.168.0.0/16` 这类白名单 |
| `allow_public` | `false` | 仅当 `allowed_clients` 为空时生效：允许内网之外的来源 |
| `exec_enabled` / `sessions_enabled` / `fs_enabled` / `probe_enabled` | `true` | 能力开关 |
| `default_timeout` / `max_timeout` | `30` / `600` | 命令超时（秒） |
| `max_output_bytes` | `2097152` | 单流输出上限，超出截断并标记 `truncated` |
| `max_concurrent_commands` | `4` | 并发命令上限 |
| `session_max` / `session_idle_timeout` | `8` / `1800` | 会话数量与空闲回收（秒） |
| `session_buffer_bytes` | `1048576` | 每个会话保留的输出缓冲 |
| `fs_roots` | `["~","/tmp","/var/tmp"]` | 文件接口允许的根目录 |
| `fs_max_upload_bytes` | `67108864` | 单文件上传上限（64MB） |
| `rate_limit_per_minute` | `600` | 每 IP 每分钟请求上限 |
| `command_denylist` | `[]` | 可选的正则黑名单（默认不拦截） |
| `audit_enabled` | `true` | 审计日志（`logs/audit.jsonl`） |
| `discovery_enabled` / `discovery_port` | `true` / `8767` | 局域网 UDP 发现 |
| `dashboard_enabled` | `true` | 浏览器仪表盘 |
| `console_requests` | `true` | 窗口里打印每个请求 |
| `console_commands` | `true` | 窗口里打印命令正文与输出预览 |
| `console_output_preview_lines` / `console_output_preview_chars` | `6` / `1200` | 输出预览的规模 |
| `log_level` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

优先级：默认值 < 配置文件 < 环境变量（`CN_BRIDGE_PORT` 等）< 命令行参数。

常用命令：

```bash
python3 bridge_server.py --status        # 当前是否在运行（本机执行）
python3 bridge_server.py --print-config  # 打印配置
python3 bridge_server.py --port 8768     # 换端口
python3 bridge_server.py --quiet         # 关闭请求流水
```

## 9. 日志与排错

日志目录：`~/.config/cn-desktop-bridge/logs/`

| 文件 | 内容 |
|---|---|
| `bridge.log` | 运行日志（滚动，5×5MB） |
| `audit.jsonl` | 审计记录：时间、来源 IP、命令、退出码、耗时（不含输出正文） |

| 现象 | 排查方向 |
|---|---|
| 本机连不上 | 目标机窗口还在吗？`ss -lntp \| grep 8767` 是否 `0.0.0.0`；防火墙；两机同网段 |
| 窗口里没有任何请求 | 窗口是否还开着；客户端是否连对了 IP/端口；是否用了 `--quiet` |
| 403 `ip_not_allowed` | 目标机配置了 `allowed_clients` 白名单，来源不在其中；请用户放开或换网络 |
| 429 `rate_limited` | 请求太密（默认 600 次/分钟），放慢节奏 |
| 双击图标没反应 | `chmod +x *.sh`；右键"允许启动/信任"；终端里跑 `sh start.sh` 看报错 |
| `需要 Python 3.6+` | `sudo apt install -y python3` / `sudo dnf install -y python3` |
| 命令 `exit=127` | 命令不存在：先 `cheatsheet` 或 `command -v` 确认 |
| 中文乱码 | 客户端已自动 UTF-8→GB18030 回退；仍乱看 `--json` 的 `encoding` |

完整排错：[skill/cn-desktop-bridge/references/troubleshooting.md](skill/cn-desktop-bridge/references/troubleshooting.md)。

## 10. 安全与合规（务必阅读）

**这个服务不做鉴权，默认也不限制来源 IP**，因为它被设计成"人手动开、用完关"的调试窗口：

- **默认允许任意能连上端口的来源**；需要时可用 `allowed_clients` 收紧到指定网段；
- **没有后台、没有开机自启**：窗口在，服务在；窗口关，服务停；
- 每 IP 有请求频率上限；**文件接口限制在白名单根目录内**；
- 审计日志记录命令与退出码，**不记录输出正文**；
- 还可配 `command_denylist` 拦截危险命令；`--allow-clients` 可临时限定来源。

仍然需要注意：

- **同一网络里任何人都能调用它**（这就是"无鉴权 + 默认不限来源"的含义），请只在可信网络使用；
- **不要**把端口映射到公网；不要在多人共用的机器上长期开着；
- 危险命令（`rm -rf`、`mkfs`、改分区、停关键服务）执行前请人工确认；
- 细节与威胁模型见 [SECURITY.md](SECURITY.md)。

## 11. FAQ

**Q：为什么不做鉴权？**
A：它是给国产桌面适配调试用的临时工具：人在目标机前手动打开窗口、用完就关，
令牌反而让"把地址发给 AI"变成两步操作。安全边界因此是"显式人工开关 + 用完即关"，
默认不限制来源（需要时可用 `allowed_clients` 收紧），并在窗口里把每次调用都打印出来——
你能看到 AI 做了什么。
需要鉴权/常驻的场景，请改用 SSH + 专用运维平台，或给端口前置一层带鉴权的反向代理。

**Q：为什么不能后台运行？**
A：后台模式会让"忘了关的监听端口"变成常态，而这正是调试工具最不该出现的问题。
窗口关闭即停止，也不写守护进程日志，行为可预期。

**Q：为什么用 Python 而不是单个静态二进制？**
A：目标机是国产桌面，Python 3 是系统自带（UOS 20 / 麒麟 V10 都是 3.7），
单目录拷过去就能跑，出问题现场能直接看代码改代码；交叉编译到
x86_64/aarch64/loongarch64/mips64 四套架构的二进制维护成本高。
真需要二进制时可以用 PyInstaller/Nuitka 把 `bridge/` 打进去，接口不变。

**Q：需要 root 吗？**
A：不需要。服务以当前登录用户运行，需要提权的操作走 PTY 会话 `sudo`，
和人在终端里操作完全一样。

**Q：多个目标机怎么管？**
A：本机 `bridge.py targets add` 可以登记任意多台，`--target` 切换；同名覆盖即更新。

## 12. 开发与构建

```bash
# 全部测试（标准库 unittest，跨平台；PTY 相关用例只在 Linux 上跑）
python -m unittest discover -s tests -t . -v

# 只测接口与窗口流水
python -m unittest tests.test_http tests.test_console -v

# 打目标机分发包
python tools/pack.py
```

模块分层：入口 `bridge_server.py` → 配置 `bridge/config.py` → HTTP `bridge/server.py`
→ 执行 `bridge/runner.py` / 会话 `bridge/sessions.py` / 文件 `bridge/fsapi.py`
→ 探测与知识库 `bridge/probe.py` + `bridge/knowledge.py`，窗口输出统一走 `bridge/console.py`。

发布流程：打 tag（如 `v1.1.0`）→ GitHub Actions（`.github/workflows/release.yml`）
跑测试与 shellcheck → 生成 `cn-desktop-bridge-<版本>.tar.gz` 与 SHA-256 →
自动发布 Release；也可在 Actions 页面手动 `Run workflow` 验证。

## 13. 相关文档

- [docs/API.md](docs/API.md) —— 完整接口文档（人也看得懂）
- [docs/部署指南.md](docs/部署指南.md) —— 目标机部署、防火墙、升级
- [docs/国产系统速查.md](docs/国产系统速查.md) —— UOS / 麒麟 / 中标麒麟 命令对照
- [skill/cn-desktop-bridge/SKILL.md](skill/cn-desktop-bridge/SKILL.md) —— AI 操作手册
- [SECURITY.md](SECURITY.md) —— 安全边界与风险
- [CHANGELOG.md](CHANGELOG.md) —— 版本记录

## 14. License

[MIT](LICENSE) © plugin-bridge-linux-cn-desktop contributors

> 免责声明：本工具仅供已获授权的运维、适配与测试使用。使用者须保证对目标机器拥有合法操作权限，
> 因滥用或误操作造成的后果由使用者自行承担。
