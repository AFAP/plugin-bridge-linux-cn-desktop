# 更新日志

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [1.1.1] - 2026-12-15

### 变更

- **默认不限制来源 IP**：`allowed_clients` 默认值由 `[]` 改为 `["*"]`，监听地址仍为
  `0.0.0.0`。任何能连上端口的来源都可访问；需要收紧时用 `--allow-clients 192.168.1.0/24`
  或配置网段白名单（`[]` 仍表示仅内网）。
- 启动窗口把「来源限制」和「鉴权」分开显示；`/help`、仪表盘、连接信息与文档同步改为
  「默认不限制来源、无鉴权」。

### 修复

- **桌面图标启动时找不到 Python 3**（麒麟现场反馈）：桌面图标启动的进程不读 `~/.bashrc`，
  PATH 往往比终端里短，`python3` 装在 `~/anaconda3/bin`、`/opt` 等处时就会误报
  「没有找到 Python 3.6 或更高版本」。
  - `start.sh` 现在按 PATH → `/usr/local/bin` → `/usr/bin` → `~/.local/bin` →
    `/opt/python*/bin` → conda/anaconda → `~/.pyenv/versions/*/bin` 顺序查找，
    并支持 `CN_BRIDGE_PYTHON` 显式指定；
  - `install.sh` 把找到的解释器绝对路径写进桌面图标（`Exec=env CN_BRIDGE_PYTHON=... /bin/sh ...`）；
    对 `Exec` 参数做转义，安装目录或解释器路径带空格时也能正常启动；
  - 启动第一行打印 `使用解释器：<路径>（<版本>）`；失败时打印 PATH 与 `python3`/`python` 的
    实际指向和版本，并给出三种处理办法。

## [1.1.0] - 2026-11-22

**改为「显性窗口 + 无鉴权」的内网调试工具**：去掉令牌机制，去掉所有后台运行方式，
窗口成为唯一的交互界面——每个请求、命令正文和执行结果都实时打印出来。

### 变更（不兼容）

- **移除鉴权**：不再生成/校验令牌，`--token`、`--show-token`、`--rotate-token`、
  `auth_required`、`auth_fail_limit` 等全部删除；`/health`、`/info` 不再返回 `auth_required`。
  安全边界改为「仅内网来源 + 人工开关窗口」。
- **移除后台模式**：删除 `--daemon`、`--daemon-child`、`--stop`、`start-bg.sh`、`stop.sh`，
  以及 `install.sh --autostart`。服务只在前台窗口运行，关窗口即停止。
- 配置文件版本升到 2；旧配置里的 `token`/`auth_required` 字段会被忽略。
- 客户端 `bridge.py` 去掉 `--token` 与目标令牌存储；`targets add` 只登记名称和地址。

### 新增

- **窗口实时流水**：每个请求打印一行
  （时间、序号、来源 IP、方法、路径、状态码、耗时），
  `exec`/`stream`/`batch` 额外打印命令正文、退出码、耗时、输出字节数与输出预览；
  `probe` 打印识别到的系统与家族；`fs` 打印路径与大小；`session` 打印会话 id 与游标。
- 会话 `write` 的输入内容只显示字节数（避免密码出现在窗口里）。
- 新增配置项 `console_requests`、`console_output_preview_lines`、
  `console_output_preview_chars`；`--quiet` 可关闭流水。
- 启动信息改为「窗口模式」提示：监听地址、局域网地址、无鉴权说明、关窗口即停。
- 仪表盘去掉令牌输入，打开即连；顶部标注「内网调试模式 · 无鉴权」。

### 保持不变

- 命令执行/流式/PTY 会话/文件接口/环境探测/命令速查/局域网发现的全部能力。
- 仅内网来源、请求限流、可选命令黑名单、审计日志、文件白名单。

### 测试

- 257 个用例：配置/校验、IP 策略与限流、命令执行、探测解析（UOS/麒麟/中标麒麟真实格式）、
  知识库过滤、文件越界与大小限制、会话缓冲游标、HTTP 全接口、**窗口流水格式与打印**、
  客户端 CLI、局域网发现、并发信号量回收、运行态文件与 PID 校验。

## [1.0.0] - 2026-11-22

首个可用版本：在国产桌面（UOS / 银河麒麟 / 中标麒麟 / openKylin）上双击启动一个
带令牌鉴权的 HTTP 桥接服务，让局域网内的 AI 探测环境、执行命令、开交互终端、传文件。

### 新增

- **目标机服务**
  - 零依赖（纯标准库，Python 3.6+），单目录拷贝即可运行。
  - `GET /health`、`/info`、`/help` 基础接口与浏览器仪表盘（离线可用）。
  - 命令执行：`POST /exec`，支持超时、工作目录、登录 shell、环境变量、stdin、
    输出上限、UTF-8→GB18030 自动解码、进程组回收。
  - 流式执行：`GET|POST /stream`（SSE：`start`/`stdout`/`stderr`/`exit`/`end`/`error`）。
  - 批量执行：`POST /batch`（最多 20 条，顺序执行）。
  - 持久 PTY 会话：`/sessions` 增删读写、Ctrl+C、窗口调整；环形缓冲 + 绝对游标。
  - 环境探测：`GET /probe`，一次采集发行版/厂商/构建号、CPU/内存/磁盘、桌面环境、
    网络、权限、运行时、工具链、安全模块，并生成针对性提示。
  - 命令速查：`GET /cheatsheet`，按目标机真实存在的工具过滤 deb/rpm 分支与厂商差异命令。
  - 文件接口：`/fs/list|stat|get|put|mkdir|rm`，白名单根目录、原子写入、大小限制。
  - 局域网发现：UDP 8767 广播应答，客户端可自动找到目标机。
  - 安全：令牌鉴权、来源 IP 策略、限流、鉴权失败封禁、可选命令黑名单、审计日志。
  - 运维：`--daemon/--stop/--status/--show-token/--rotate-token/--print-config`。
- **目标机部署**
  - `install.sh` 生成桌面图标与应用菜单项（含 `gio` 信任标记）、可选登录自启。
  - `start.sh` / `start-bg.sh` / `stop.sh`，自动探测可用的 Python 3.6+。
  - `uninstall.sh`（`--purge` 清配置）、`使用说明.txt`、SVG 图标。
  - `tools/pack.py` 打 tar.gz，显式写入 0755 权限。
- **本机侧**
  - DeepSeek Harness 技能 `cn-desktop-bridge`：SKILL.md + 接口参考 + 排错 + 国产系统速查。
  - 命令行客户端 `bridge.py`：`targets`、`discover`、`selfcheck`、`health`、`info`、
    `probe`、`cheatsheet`、`exec`、`stream`、`batch`、`session`、`fs`、`raw`。
  - `scripts/install.ps1` 一键安装技能到 `~/.dsh/skills`。

[1.1.1]: https://github.com/AFAP/plugin-bridge-linux-cn-desktop/releases/tag/v1.1.1
[1.1.0]: https://github.com/AFAP/plugin-bridge-linux-cn-desktop/releases/tag/v1.1.0
[1.0.0]: https://github.com/AFAP/plugin-bridge-linux-cn-desktop/releases/tag/v1.0.0
