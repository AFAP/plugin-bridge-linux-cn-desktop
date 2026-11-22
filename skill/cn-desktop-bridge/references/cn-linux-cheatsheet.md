# 国产 Linux 命令速查（静态参考）

> 这是给 AI 离线参考的静态表。**实际动手前优先用 `/probe` + `/cheatsheet`**：
> 服务端会按这台机器真实存在的工具过滤一遍，比记忆可靠。
> 标注「可能不存在」的条目以 `cheatsheet` 的 `available` 为准。

## 1. 三步识别这台机器是什么

```bash
cat /etc/os-release                 # 所有发行版通用：看 ID / ID_LIKE / PRETTY_NAME
uname -m                            # 架构：x86_64 / aarch64 / loongarch64 / mips64
echo $XDG_CURRENT_DESKTOP $XDG_SESSION_TYPE   # 桌面：DDE / UKUI，X11 / Wayland
```

厂商专有文件（存在才说明）：

| 系统 | 专有文件 | 说明 |
|---|---|---|
| 统信 UOS | `/etc/os-version`、`/etc/UnionTech-release`、`/etc/product-info` | `MinorVersion=1060` 这类小版本号 |
| 银河麒麟 V10 | `/etc/kylin-build`、`/etc/.kyinfo`、`/etc/.kylinfo` | `milestone=Desktop-V10-SP1-…` |
| openKylin | `/etc/os-release` 里 `ID=openkylin` | 基于 Debian，apt |
| 中标麒麟 V7 | `/etc/neokylin-release`、`/etc/system-release` | RPM 系 |

典型 `os-release`：

```ini
# 统信 UOS 桌面 20
PRETTY_NAME="UnionTech OS Desktop 20 Pro"
ID=uos
VERSION_CODENAME=fuyu

# 银河麒麟桌面 V10 SP1
NAME="Kylin"
ID=kylin
ID_LIKE=debian
KYLIN_RELEASE_ID="2403"

# 中标麒麟 V7
ID=neokylin
ID_LIKE="rhel fedora"
```

## 2. 包管理：deb 还是 rpm

| 任务 | Debian 系（UOS / 麒麟桌面 / openKylin / Deepin） | RPM 系（麒麟服务器 / 中标麒麟 / openEuler / 龙蜥） |
|---|---|---|
| 刷新索引 | `sudo apt update` | `sudo dnf makecache`（或 `yum makecache`） |
| 安装 | `sudo apt install -y <包名>` | `sudo dnf install -y <包名>` |
| 装本地包 | `sudo apt install -y ./x.deb` | `sudo dnf install -y ./x.rpm`（或 `sudo rpm -ivh x.rpm`） |
| 卸载 | `sudo apt remove -y <包名>`（`purge` 连配置删） | `sudo dnf remove -y <包名>` |
| 搜索 | `apt-cache search <关键词>` | `dnf search <关键词>` |
| 已安装列表 | `dpkg -l \| grep <关键词>` | `rpm -qa \| grep <关键词>` |
| 文件属于哪个包 | `dpkg -S $(command -v <命令>)` | `rpm -qf $(command -v <命令>)` |
| 源配置 | `/etc/apt/sources.list`、`/etc/apt/sources.list.d/` | `/etc/yum.repos.d/*.repo` |
| 修复依赖 | `sudo apt -f install`、`sudo dpkg --configure -a` | `sudo dnf check`、`sudo rpm -Va` |

判断方法（比记品牌更可靠）：

```bash
command -v apt dpkg        # 有输出 → deb 系
command -v dnf yum rpm     # 有输出 → rpm 系
```

## 3. 系统与服务

| 任务 | 命令 |
|---|---|
| 看系统概览 | `hostnamectl`（systemd 系统） |
| 看内核 | `uname -a`、`uname -r` |
| 看 CPU | `lscpu`、`nproc` |
| 看内存 | `free -h`、`cat /proc/meminfo` |
| 看磁盘 | `df -hT`、`lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT` |
| 看进程 | `ps -eo pid,ppid,%cpu,%mem,comm,args --sort=-%cpu \| head` |
| 看端口 | `ss -lntp`（root 才能看到进程名）、`ss -lntp \| grep 8767` |
| 服务状态 | `systemctl status <unit> --no-pager` |
| 重启服务 | `sudo systemctl restart <unit>` |
| 开机自启 | `sudo systemctl enable --now <unit>` |
| 失败的服务 | `systemctl --failed --no-pager` |
| 日志（服务） | `journalctl -u <unit> -n 100 --no-pager` |
| 日志（本次开机错误） | `journalctl -p err -b -n 100 --no-pager` |
| 日志文件 | deb 系：`/var/log/syslog`；rpm 系：`/var/log/messages` |
| 开机耗时 | `systemd-analyze blame \| head -20` |
| 时间 | `timedatectl`、`date` |

## 4. 网络

```bash
ip -br addr                    # 网卡与地址
ip route                       # 默认网关
cat /etc/resolv.conf           # DNS
nmcli device status            # NetworkManager 管理的设备（桌面版一般都有）
ping -c 4 <网关>
ss -tn state established       # 已建立连接
```

改静态 IP：桌面版优先用图形界面（DDE/UKUI 控制中心）——命令行改
`/etc/network/interfaces` 或 `nmcli` 容易和 NetworkManager 打架。

## 5. 桌面环境相关

| 任务 | UOS / Deepin（DDE） | 银河麒麟（UKUI） |
|---|---|---|
| 打开控制中心 | `dde-control-center` | `ukui-control-center` |
| 终端 | `deepin-terminal` | `ukui-terminal`（或 `x-terminal-emulator`） |
| 截图 | `deepin-screenshot` | `ukui-screenshot` |
| 文件管理器 | `dde-file-manager` | `peony` |
| 改分辨率 | 控制中心 → 显示，或 `xrandr` | 控制面板 → 显示，或 `xrandr` |
| 输入法 | `fcitx5` / `ibus`（看 `$GTK_IM_MODULE`） | 同左 |

这些命令**不一定装**，用 `command -v` 确认：
`command -v dde-control-center ukui-control-center deepin-screenshot ukui-screenshot`。

## 6. SSH

麒麟桌面版 / UOS 桌面版**默认只装 openssh-client**，需要远程登录时要自己装：

```bash
# Debian 系（UOS / 麒麟桌面）
systemctl status ssh --no-pager || sudo apt install -y openssh-server
sudo systemctl enable --now ssh

# RPM 系（麒麟服务器 / 中标麒麟）
systemctl status sshd --no-pager || sudo dnf install -y openssh-server
sudo systemctl enable --now sshd

ss -lntp | grep :22
```

> 桥接器本身就是为了「没有 SSH」的场景，确认 SSH 是否可用属于额外信息。

## 7. 防火墙

| 系统 | 默认防火墙 | 放行端口 |
|---|---|---|
| UOS 桌面 | 通常**没装 ufw** | `sudo apt install -y ufw` 后 `sudo ufw allow 8767/tcp` |
| 麒麟桌面 | 通常未启用 firewalld | `sudo firewall-cmd --add-port=8767/tcp --permanent && sudo firewall-cmd --reload` |
| 麒麟服务器 | 常见 firewalld | 同上 |
| 兜底 | iptables | `sudo iptables -S`、`sudo iptables -I INPUT -p tcp --dport 8767 -j ACCEPT`（临时） |

先确认服务监听在 `0.0.0.0:8767`，再怀疑防火墙——排查顺序别搞反。

## 8. 架构差异（装包前必看）

| `uname -m` | 常见机型 | 包后缀 |
|---|---|---|
| `x86_64` | 兆芯、海光、Intel/AMD | `amd64` / `x86_64` |
| `aarch64` | 飞腾、鲲鹏、麒麟 990 | `arm64` / `aarch64` |
| `loongarch64` | 龙芯 3A5000/3A6000 | `loongarch64` |
| `mips64` | 老龙芯 3A3000/3A4000 | `mips64el` |
| `sw_64` | 申威 | `sw_64` |

装错架构的包会报「软件包体系结构不符」，别去改 `dpkg --force-architecture`，
换对的包。

## 9. 常见坑

1. **麒麟 V4 / 中标麒麟 V7 是 yum 系**，V10 桌面是 apt 系，别按品牌记，按 `command -v` 判断。
2. **UOS 桌面默认没有 ufw**，端口不通先查监听地址，再查防火墙。
3. **桌面版的 PATH 和 SSH 里不一样**：GUI 启动的程序拿不到 `/etc/profile` 的 PATH，
   桥接器里用 `login: true`（`bash -lc`）能补齐。
4. **`sudo` 要密码**：`/exec` 不能代填，必须开会话（PTY）再输入。
5. **中文 locale 下 `lscpu` 等输出是中文**：桥接器的探测脚本已强制 `LC_ALL=C`，
   自己写解析时也要注意。
6. **`systemctl` 在无 systemd 的容器/精简系统里不可用**，先 `ps -p 1 -o comm=` 确认。
7. **Deepin 23 / openKylin 用 apt**，但软件源与 UOS 企业源不同，别混用源。
8. **离线环境**：所有软件包要么在本地源，要么手工 `dpkg -i` / `rpm -ivh` 加依赖；
   不要让 AI 自作主张往 `sources.list` 里加公网源。
9. **时间不同步**会导致 HTTPS/证书/审计时间错乱：`timedatectl` 看 NTP 状态。
10. **远程桌面/虚拟化环境**（`systemd-detect-virt` 有输出）里硬件信息是透传的，
    `lspci`/`dmidecode` 可能不准。

## 10. 让机器自己回答

不确定就用这几条，比猜快：

```bash
cat /etc/os-release
command -v apt dnf yum zypper pacman
systemctl --failed --no-pager
ss -lntp
```

或者直接：

```powershell
python bridge.py cheatsheet --task <任务>
```
