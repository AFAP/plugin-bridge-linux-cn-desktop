---
name: cn-desktop-bridge
description: 通过局域网内国产桌面（统信 UOS、银河麒麟、中标麒麟、openKylin 等）上运行的桥接器 HTTP 服务，探测目标机器的系统环境、执行命令、开交互终端、传输文件。适用于没有 SSH、环境未知的信创桌面机。
whenToUse: 用户要求操作/排查局域网里的国产系统机器（UOS、统信、麒麟、openKylin、信创桌面、国产化适配机），或提到桥接器、cn-desktop-bridge、8767 端口、没有 SSH 的机器、要在国产机上装软件/看日志/查环境/传文件时。
---

# 国产桌面 AI 桥接器 · 操作技能

## 这个技能解决什么问题

信创机器（UOS / 银河麒麟 / 中标麒麟 / openKylin）通常**没有 SSH**，还经常禁 U 盘、
断外网，机器上是什么 CPU 架构、装的什么包管理器、桌面是 DDE 还是 UKUI，事前都不知道。

桥接器就是为此准备的：在目标机上双击启动一个**前台窗口**服务（HTTP，默认 `8767`），
操作者能在那扇窗口里**实时看到你的每一次调用**；你在局域网另一头通过 REST 接口
探测和执行。**不需要 SSH，不需要装任何第三方 Python 包，也不需要令牌。**

```
本机 AI ──HTTP──> 目标机桥接器(8767) ──> 目标机 shell / 文件系统 / PTY
                          │
                          └── 窗口里实时打印：谁调了什么、命令正文、执行结果
```

> ⚠️ 这意味着目标机前的人能看到你执行的一切，包括你写的命令。
> 不要试图绕过、隐藏或清理痕迹；所有操作都应能向用户解释清楚。

## 先决条件（每次开始前确认一次）

目标机上的窗口服务要开着（双击「国产桌面 AI 桥接器」图标，或执行 `sh start.sh`）。
窗口里会显示**局域网地址**（例如 `http://192.168.1.20:8767`）。

如果用户没给地址，先做局域网发现：

```powershell
python "<技能目录>\scripts\bridge.py" discover
```

- 有输出 → 说明找到了机器；地址形如 `http://192.168.1.20:8767`。
- 没输出 → 请用户确认窗口是否还开着、两台机器是否同网段、防火墙是否放行 TCP/UDP 8767。

## 第一步：登记目标 + 自检

```powershell
python "<技能目录>\scripts\bridge.py" targets add uos1 http://192.168.1.20:8767
python "<技能目录>\scripts\bridge.py" selfcheck --target uos1
```

`selfcheck` 输出两行 `✓` 才算通了：

```
✓ 健康检查  lab-pc v1.1.1 · lab-pc
✓ 接口检查  用户 user，能力：audit、dashboard、exec、fs、probe、stream
```

之后所有命令都可以省略 `--target`（已登记为默认目标），或统一带 `--target uos1`。

**退出码约定**（脚本/管道里判断用）：

| 退出码 | 含义 | 处理 |
|---|---|---|
| 0 | 成功 | — |
| 1 | 远端命令执行失败（exit_code ≠ 0） | 看 stderr 分析，别原样重试 |
| 2 | 连不上 / HTTP 错误 / 来源被拒绝 | 先 `health`，再查网络与防火墙 |
| 3 | 本地配置问题（没登记目标、文件不存在） | 按提示补配置 |

## 第二步：先探测，再动手（不要跳过）

环境未知时**永远先跑 probe**，它是这台机器的"体检报告"：

```powershell
python "<技能目录>\scripts\bridge.py" probe --target uos1
```

输出会直接告诉你：

- 发行版与厂商（`统信 UOS 20` / `银河麒麟 V10 SP1` / `中标麒麟`…）、构建号、架构（x86_64 / aarch64 / loongarch64）；
- 包管理体系（`apt` 还是 `dnf/yum`）、桌面环境（DDE / UKUI）、X11 还是 Wayland；
- CPU/内存/磁盘、网卡与网关、当前用户与 sudo 是否免密；
- 已安装的运行时（python3 / node / java / gcc）和可用工具（`systemctl`、`ss`、`xrandr`…）；
- 一组「注意事项」，例如「UOS 默认没装 ufw」「银河麒麟桌面版默认只有 openssh-client」「ARM64 要选 aarch64 包」。

需要原始命令输出（排查解析异常时）加 `--raw`，或要更详细的日志/包列表加 `--level full`。

## 第三步：确定"这活该怎么干"

国产系统最大的坑是**同一件事命令不一样**。别凭记忆，问服务端：

```powershell
python "<技能目录>\scripts\bridge.py" cheatsheet --task install
python "<技能目录>\scripts\bridge.py" cheatsheet --filter 防火墙
```

返回的每条命令都带 `available` 标记（`×` 表示这台机器没有对应工具），
照着有 `✓` 的那条用，就不会出现 `command not found`。

## 执行命令

### 一次性命令（最常用）

```powershell
python "<技能目录>\scripts\bridge.py" exec "uname -a"
python "<技能目录>\scripts\bridge.py" exec "systemctl status ssh --no-pager"
python "<技能目录>\scripts\bridge.py" exec "df -h" --json       # 需要机器解析时
python "<技能目录>\scripts\bridge.py" exec "ls -l /opt" --cwd /
python "<技能目录>\scripts\bridge.py" exec "echo $PATH" --login  # 需要 /etc/profile 里的 PATH
```

- 走 `bash -c`（没有 bash 时自动退 `sh -c`），支持管道、重定向、`&&`。
- 默认超时 30 秒，上限由服务端配置（通常 600）。装软件、编译这类慢活用 `--timeout 300`。
- `stdout` 与 `stderr` 分开返回；控制台最后一行 `[exit=...]` 是摘要。
- 输出超过服务端上限会被截断，`--json` 里的 `truncated` 为 `true`，此时结论要说明"输出已截断"。
- **stdin 默认是空的**（相当于 `/dev/null`）。需要喂输入时用 `--stdin` 或改用会话。
- 每条命令都会出现在目标机窗口里（含命令正文和输出预览），长命令注意别把窗口刷爆。

### 流式（长时间、持续输出）

```powershell
python "<技能目录>\scripts\bridge.py" stream "ping -c 4 192.168.1.1" --timeout 60
python "<技能目录>\scripts\bridge.py" stream "tail -f /var/log/syslog" --timeout 30
```

适合 `ping`、`tail -f`、长编译、`apt install` 这类要实时看进度的命令；
Ctrl+C 中断会同时让服务端杀掉子进程。

### 需要交互 / 提权（sudo）

`exec` 不能代填密码（stdin 是空的），必须开一个 PTY 会话，像人一样敲：

```powershell
python "<技能目录>\scripts\bridge.py" session new --target uos1     # 返回会话 id，例如 3f2a1c9d
python "<技能目录>\scripts\bridge.py" session run 3f2a1c9d "sudo apt update"
python "<技能目录>\scripts\bridge.py" session read 3f2a1c9d --wait 3  # 看到 [sudo] password for ...
python "<技能目录>\scripts\bridge.py" session write 3f2a1c9d "<密码>" --enter
python "<技能目录>\scripts\bridge.py" session read 3f2a1c9d --wait 5
```

- `session run` = 写命令 + 读输出到静默为止，最省事。
- `session read` 默认只读**新输出**（tail 模式）；想从头读用 `--cursor 0`。
- TUI 程序（`top`、`vim`、`nano`）要么用 `--raw` 读原始控制符，要么别用它，改用非交互命令。
- **密码只能由用户提供，且不得写入任何文件或日志**；用户不提供时停下来问，不要猜。
  窗口里只显示"写入 N 字节"，不会回显密码内容。

## 传输文件（没有 scp 也能传）

```powershell
python "<技能目录>\scripts\bridge.py" fs ls /home/user/下载
python "<技能目录>\scripts\bridge.py" fs put .\driver.zip /home/user/下载/driver.zip
python "<技能目录>\scripts\bridge.py" fs get /var/log/syslog .\syslog.txt
python "<技能目录>\scripts\bridge.py" fs cat /etc/os-release
```

- 只能访问服务端配置的根目录（默认 `~`、`/tmp`、`/var/tmp`），越界会返回 403。
- 单个文件默认上限 64MB（可配置）；大文件先确认目标分区剩余空间（`probe` 里有）。

## 安全红线（不可违反）

1. 桥接器等于目标机的 shell，且**目标机前的人能在窗口里看到你的每一次调用**。
   只操作被授权的机器，命令要能解释清为什么执行。
2. 破坏性操作（`rm -rf`、`dd`、`mkfs`、`systemctl disable`、批量删除、改分区、
   生产数据库 DDL/DML）**必须先向用户确认**，并优先选择可回滚的做法。
3. 口令、私钥、身份信息等敏感内容：不写入文件、不回显、不进日志；
   转述给用户时脱敏（`password=***`）。
4. 不要为了"跑通"而修改系统默认软件源、关闭防火墙、关闭 SELinux、改 root 密码。
   这些动作要么由用户执行，要么明确说明后果并取得同意。
5. 不要在目标机上安装来源不明的软件包；离线包要让用户确认来源。
6. 服务没有鉴权，但**这不等于可以随意使用**：是否允许你操作由用户决定，
   用完提醒用户可以关掉窗口。

## 排错速查

| 现象 | 处理 |
|---|---|
| `连不上桥接器` | 目标机窗口是否还开着？IP/端口对不对？防火墙？ |
| 窗口里看不到请求 | 用户在 `--quiet` 模式，或客户端连到了别的机器 |
| 403 / `ip_not_allowed` | 目标机设了 `allowed_clients` 白名单，请用户放开该来源或换网络 |
| 429 `rate_limited` | 请求太密（默认 600 次/分钟），放慢节奏 |
| `exit=127` | 命令不存在：先 `cheatsheet` 或 `exec "command -v xxx"` 确认路径 |
| `exit=126` | 没执行权限：检查文件权限或 sudo |
| 输出乱码 | 客户端已按 UTF-8 解码并自动尝试 GB18030；仍乱码时看 `--json` 的 `encoding` 字段 |
| `命令被服务端拦截` | 命中 `command_denylist`：向用户说明，不要想办法绕过 |
| `会话不存在` | 空闲超时被回收（默认 30 分钟），重新 `session new` |
| `路径不在允许的根目录内` | 用 `~`、`/tmp`、`/var/tmp`，或让用户改配置 `fs_roots` |

更细的排错与接口字段见：
- `references/api.md` —— 全部 REST 接口与字段
- `references/troubleshooting.md` —— 按现象排查
- `references/cn-linux-cheatsheet.md` —— 国产系统命令对照表（静态版，可离线看）

## 典型会话

**用户："帮我看看 192.168.1.20 那台 UOS 能不能装 Python 3.11。"**

1. `targets add uos1 http://192.168.1.20:8767` → `selfcheck` 两行 ✓。
2. `probe` → 读出：UOS 20 专业版 1060、x86_64、apt、DDE、内存 15.5G、python3 3.7.3、已装 gcc。
3. `exec "apt-cache policy python3.11"` → 源里没有；`exec "cat /etc/apt/sources.list"` 看源。
4. 结论：系统源没有 3.11，建议用 `python3.7 + venv`，或让用户提供离线 deb；不要贸然加第三方源。

**用户："这台麒麟的某个服务起不来了。"**

1. `probe` → 银河麒麟 V10 SP1、UKUI、systemd。
2. `cheatsheet --task service` 确认命令；`exec "systemctl --failed --no-pager"`。
3. `exec "systemctl status <unit> --no-pager"` → 看错误；
   `exec "journalctl -u <unit> -n 100 --no-pager"`（或 `cheatsheet --task logs` 给的 syslog 路径）。
4. 需要改配置时，先 `fs get` 备份，再用 `session` 里以 sudo 编辑，改完 `systemctl restart` 复核。

**用户："把这个 deb 装到那台飞腾机器上。"**

1. `probe` → aarch64（飞腾）→ **必须用 arm64 的包**，x86_64 的装不上。
2. `fs put .\tool_arm64.deb ~/下载/tool_arm64.deb`。
3. `session new` → `session run <id> "sudo apt install -y ~/下载/tool_arm64.deb"`（提示密码时 `session write` 送入）。
4. `exec "dpkg -l | grep tool"` 复核安装结果。
