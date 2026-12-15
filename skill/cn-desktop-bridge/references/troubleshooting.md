# 排错手册

按「现象 → 先查什么 → 怎么解决」组织。排查时优先在**目标机本地**确认窗口还在不在，
再回到本机查网络。

> 这个服务是**前台窗口程序**：窗口关掉服务就停了，没有后台进程可以重启。

## A. 本机（跑 AI 的那台）

### A1. `连不上桥接器 http://...`

按顺序查：

1. 目标机窗口还开着吗？窗口里最后一行是"等待请求…"还是已经回到 shell 提示符？
   （如果窗口关了，服务就停了，这是设计如此。）
2. 端口对不对：窗口里显示的局域网地址可能是 `192.168.1.20:8767`，不是 `127.0.0.1`。
3. 两台机器是否同网段：目标机 `ip -br addr` 看 IP，本机 `ping <目标IP>`。
4. 目标机防火墙：

```bash
# 先看谁在听
ss -lntp | grep 8767          # 应看到 0.0.0.0:8767，如果只有 127.0.0.1 说明启动时用了 --host 127.0.0.1
# UOS/Deepin（默认没装 ufw，装了才需要放行）
sudo ufw status verbose && sudo ufw allow 8767/tcp
# 麒麟桌面 / RPM 系
sudo firewall-cmd --list-all && sudo firewall-cmd --add-port=8767/tcp --permanent && sudo firewall-cmd --reload
# 兜底看 iptables
sudo iptables -S | head
```

### A2. 403 `ip_not_allowed`

目标机配置了来源白名单（`allowed_clients` 非 `["*"]`），当前来源不在允许范围内。
让用户在配置里加入本机地址/网段（如 `192.168.0.0/16`），或把 `allowed_clients` 设为 `["*"]`
取消限制，然后重启服务（关窗口再开）。默认 `allowed_clients` 为 `["*"]`，不会返回这个错误。

### A3. 429 `rate_limited`

请求太密（默认每分钟 600 次）。放慢节奏，或让用户调大 `rate_limit_per_minute`。
注意 `--status` 也会算一次请求，但频率远达不到上限。

### A4. 窗口里看不到请求

- 用户在 `--quiet` 模式启动了服务：行为是"只显示启动信息"；
- 客户端连到了别的机器（`bridge.py targets list` 核对地址）；
- 客户端根本没发出去（看客户端报错）。

### A5. 命令返回 `exit=127` / `126`

- `127`：命令不存在。先 `exec "command -v <名字>"` 或看 `cheatsheet` 里该工具是否 `available`。
- `126`：没有执行权限。`ls -l` 看权限，必要时 `chmod +x` 或用 `bash <脚本>`。

### A6. 中文乱码

客户端已按 UTF-8 解码，并在明显乱码时回退 GB18030。仍然乱：

- 看 `--json` 输出里的 `encoding` 字段；
- 用 `exec "locale"` 确认目标机 `LANG`；
- 读文件时优先 `fs get` 拉回本地再看，而不是 `cat`。

### A7. `discover` 找不到

- 服务启动时若 UDP 8767 被占用，发现功能会自动关闭（窗口里会有 WARNING），
  此时直接用 IP 连接即可。
- 广播可能被交换机/防火墙拦截；`--broadcast <网段广播地址>` 试一下，
  或直接 `--base http://<IP>:8767`。

### A8. 输出被截断

`--json` 里 `truncated: true`。处理办法：

- 缩小输出：`| head -100`、`--lines 200` 之类；
- 分页/分片查询（例如日志按时间切）；
- 让用户改 `max_output_bytes`（默认 2MB）。

## B. 目标机（服务端）

### B1. 双击图标没反应

1. 图标/脚本没有执行权限：`chmod +x start.sh cn-desktop-bridge.desktop`。
2. 桌面环境要求「信任」：右键图标 → 允许启动/信任此应用。
3. 直接看终端里报什么：

```bash
cd <安装目录>
sh start.sh
```

如果连终端窗口都没弹出来，说明 `.desktop` 里的 `Exec=` 路径不对——用
`install.sh` 重新生成一份（它会把绝对路径写进去）。

### B2. 启动报 `需要 Python 3.6 或更高版本`

```bash
python3 -V
```

- 没有 python3：`sudo apt install -y python3`（麒麟/ UOS），或 `sudo dnf install -y python3`。
- 版本太低（如 3.5）：装 `python3.7+`（`sudo apt install python3.7` 或系统更新），
  不要动系统自带的 Python，避免搞坏桌面。
- **终端里正常、双击图标却报找不到**：桌面图标启动的进程不读 `~/.bashrc`，PATH 比终端里短
  （`python3` 在 `~/anaconda3/bin`、`/opt` 下自编译安装时最典型）。处理：
  - 让目标机用户重跑 `sh install.sh`——它会把找到的解释器绝对路径写进桌面图标 `Exec=`
    （`env CN_BRIDGE_PYTHON=/usr/bin/python3 /bin/sh .../start.sh`）；
  - 或手动指定：`CN_BRIDGE_PYTHON=/usr/bin/python3 sh start.sh`。
  新版 `start.sh` 会继续在 `/usr/local/bin`、`/usr/bin`、`~/.local/bin`、`/opt/python*/bin`、
  `~/.pyenv/versions/*/bin` 里找，并在启动第一行打印 `使用解释器：...（Python x.y.z）`。
- 判断顺序：先在**同一个终端**里 `sh start.sh` 看到 `使用解释器：` 那行，
  再用桌面图标启动对比——两行的路径不同，就是 GUI PATH 的问题。

### B3. 端口被占用 `bind_failed`

```bash
ss -lntp | grep 8767      # 看谁占着
```

换端口启动：`python3 bridge_server.py --port 8768`，并把本机登记改成新端口。
UDP 8767 被占用不影响 HTTP，只会关掉局域网发现。

### B4. 服务"自己没了"

这是前台窗口程序：窗口被关闭、终端被关、SSH 断线、按了 Ctrl+C，服务都会停。
如果不希望它停，就保持那个窗口/终端开着；**不要**用 `nohup` 硬留后台，
否则就违背了"看得见、用完就关"的设计。

### B5. 仪表盘打不开但接口能用

浏览器访问 `http://<目标IP>:8767/` 是否正常。若显示 404 且错误码是
`dashboard_disabled`，说明启动时加了 `--no-dashboard`。

### B6. 会话（PTY）不可用

`/sessions` 返回 `pty_unsupported`，说明当前平台没有 PTY（例如把服务跑在
Windows 上做测试）。目标机是 Linux 时不应该出现；若出现，检查是否用了精简
容器环境。

## C. 诊断信息收集清单

让用户提供这些，基本能定位 90% 的问题：

```bash
# 目标机
python3 bridge_server.py --status
python3 bridge_server.py --print-config
tail -n 50 ~/.config/cn-desktop-bridge/logs/bridge.log
tail -n 20 ~/.config/cn-desktop-bridge/logs/audit.jsonl
ss -lntp | grep 8767
python3 -V
# 以及：窗口截图（里面有请求流水，最直观）
```

```powershell
# 本机
python "<技能目录>\scripts\bridge.py" --version
python "<技能目录>\scripts\bridge.py" health --target <名字>
```

审计日志里不记录命令输出正文，只记录命令、退出码、耗时和来源 IP，可以放心提供。
