# -*- coding: utf-8 -*-
"""国产桌面系统知识库：识别发行版家族 + 给出对得上的命令。

这个模块想解决的问题是：**同一件事，在不同国产系统上命令不一样**。
比如装软件，统信 UOS 和银河麒麟桌面版是 ``apt``，麒麟服务器版/中标麒麟是
``dnf/yum``；看版本号，UOS 看 ``/etc/os-version``，麒麟看 ``/etc/kylin-build``。

知识库里每一条命令都带 ``tools`` 依赖，最终由 ``/cheatsheet`` 按目标机上
**真实存在的工具**过滤一遍，所以模型看到的是「这台机器上能直接跑的写法」，
而不是一份抄来抄去、跑起来报 command not found 的清单。
"""

import re

FAMILY_LABELS = {
    "debian": "Debian 系（apt/dpkg）",
    "rpm": "RedHat 系（dnf/yum/rpm）",
    "suse": "SUSE 系（zypper）",
    "arch": "Arch 系（pacman）",
    "unknown": "未知家族",
}

VENDOR_LABELS = {
    "uos": "统信 UOS",
    "deepin": "深度 Deepin",
    "kylin": "银河麒麟",
    "openkylin": "开放麒麟 openKylin",
    "neokylin": "中标麒麟 NeoKylin",
    "anolis": "龙蜥 Anolis",
    "openeuler": "openEuler",
    "centos": "CentOS",
    "ubuntu": "Ubuntu",
    "debian": "Debian",
    "fedora": "Fedora",
    "rhel": "RedHat",
    "suse": "SUSE",
    "generic": "通用 Linux",
}

DESKTOP_LABELS = {
    "DDE": "DDE（深度/统信桌面）",
    "UKUI": "UKUI（银河麒麟桌面）",
    "KDE": "KDE Plasma",
    "GNOME": "GNOME",
    "XFCE": "XFCE",
    "MATE": "MATE",
    "CINNAMON": "Cinnamon",
    "LXQT": "LXQt",
    "UNKNOWN": "未知桌面环境",
}

# 厂商识别关键字（按优先级）
_VENDOR_PATTERNS = (
    ("uos", ("uos", "uniontech", "统信", "uel20")),
    ("openkylin", ("openkylin", "开放麒麟")),
    ("neokylin", ("neokylin", "中标麒麟")),
    ("kylin", ("kylin", "银河麒麟", "麒麟")),
    ("deepin", ("deepin", "深度")),
    ("anolis", ("anolis", "龙蜥")),
    ("openeuler", ("openeuler", "欧拉")),
    ("centos", ("centos",)),
    ("ubuntu", ("ubuntu",)),
    ("debian", ("debian",)),
    ("fedora", ("fedora",)),
    ("rhel", ("red hat", "rhel")),
    ("suse", ("suse", "sles")),
)

_RPM_IDS = ("rhel", "centos", "fedora", "openeuler", "anolis", "neokylin", "rocky", "almalinux")


def detect_family(os_release, tools=None):
    """判断包管理体系。

    优先级：**现场能用的包管理器** > ``ID``/``ID_LIKE`` 声明 > ``unknown``。
    现场证据优先，是因为同一品牌桌面版/服务器版的包管理体系并不相同。
    """
    tools = set(tools or ())
    if tools & {"apt", "apt-get", "dpkg"} and not tools & {"dnf", "yum"}:
        return "debian"
    if tools & {"dnf", "yum", "rpm"} and not tools & {"apt", "dpkg"}:
        return "rpm"
    if tools & {"zypper"}:
        return "suse"
    if tools & {"pacman"}:
        return "arch"
    # 两边都有（少见：装了第三方包管理），按 ID 判断
    tokens = _tokens(os_release)
    if "debian" in tokens or "ubuntu" in tokens:
        return "debian"
    if tokens & set(_RPM_IDS):
        return "rpm"
    if "kylin" in tokens:
        # 麒麟桌面走 deb，服务器版有 rpm 分支；没有现场证据时按桌面版推断
        return "debian"
    return "unknown"


def detect_vendor(os_release, desktop=None):
    """判断厂商（UOS/银河麒麟/中标麒麟/Deepin/...）。"""
    text = " ".join(
        str(os_release.get(key, ""))
        for key in ("ID", "ID_LIKE", "NAME", "PRETTY_NAME", "VERSION", "VERSION_ID")
    ).lower()
    for vendor, keywords in _VENDOR_PATTERNS:
        if any(keyword in text for keyword in keywords):
            return vendor
    if desktop:
        desktop_upper = str(desktop).upper()
        if "DDE" in desktop_upper:
            return "deepin"
        if "UKUI" in desktop_upper:
            return "kylin"
    return "generic"


def detect_desktop(session_env=None, tools=None):
    """从会话环境变量推断桌面环境，退化到「已安装的控制中心」。"""
    env = session_env or {}
    raw = " ".join(
        str(env.get(key) or "") for key in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "XDG_SESSION_DESKTOP")
    ).upper()
    for key in ("DDE", "UKUI", "KDE", "GNOME", "XFCE", "MATE", "CINNAMON", "LXQT"):
        if key in raw:
            return key
    tools = set(tools or ())
    if tools & {"dde-control-center", "dde-file-manager", "deepin-terminal"}:
        return "DDE"
    if tools & {"ukui-control-center", "ukui-terminal", "kylin-software-center"}:
        return "UKUI"
    return "UNKNOWN"


def _tokens(os_release):
    bag = set()
    for key in ("ID", "ID_LIKE"):
        value = str(os_release.get(key, "")).lower()
        for token in re.split(r"[\s,]+", value):
            if token:
                bag.add(token)
    return bag


def describe(os_release, tools=None, session_env=None):
    """汇总识别结果，供 ``/probe`` 与 ``/cheatsheet`` 使用。"""
    tools = set(tools or ())
    family = detect_family(os_release, tools)
    desktop = detect_desktop(session_env, tools)
    vendor = detect_vendor(os_release, desktop)
    return {
        "family": family,
        "family_label": FAMILY_LABELS.get(family, FAMILY_LABELS["unknown"]),
        "vendor": vendor,
        "vendor_label": VENDOR_LABELS.get(vendor, VENDOR_LABELS["generic"]),
        "desktop": desktop,
        "desktop_label": DESKTOP_LABELS.get(desktop, DESKTOP_LABELS["UNKNOWN"]),
        "package_manager": _primary_pm(family, tools),
    }


def _primary_pm(family, tools):
    order = {
        "debian": ("apt", "apt-get", "dpkg"),
        "rpm": ("dnf", "yum", "rpm"),
        "suse": ("zypper", "rpm"),
        "arch": ("pacman",),
    }.get(family, ())
    for name in order:
        if name in tools:
            return name
    return order[0] if order else None


# ---------------------------------------------------------------------------
# 命令知识库
# ---------------------------------------------------------------------------


def c(cmd, note=None, root=False, tools=None, files=None):
    """构造一条命令建议。"""
    return {
        "cmd": cmd,
        "note": note,
        "requires_root": bool(root),
        "tools": list(tools or []),
        "files": list(files or []),
    }


TASKS = [
    {
        "id": "system-version",
        "title": "查看系统版本",
        "keywords": ["版本", "系统信息", "os", "release", "发行版"],
        "commands": {
            "any": [
                c("cat /etc/os-release", "所有发行版通用的第一手信息"),
                c("uname -a", "内核版本 + 架构"),
                c("hostnamectl", "systemd 系统上的系统概览（部分精简系统没有）"),
            ],
            "vendor:uos": [
                c("cat /etc/os-version", "UOS 专有：MinorVersion 即 1060/1070 这类版本号"),
                c("uosinfo", "UOS 专有：一行输出发行版与构建信息", tools=["uosinfo"]),
                c("cat /etc/UnionTech-release", "UOS 专有发行版说明文件"),
            ],
            "vendor:kylin": [
                c("cat /etc/kylin-build", "银河麒麟专有：Kylin-Desktop V10-SP1 Build 20210722"),
                c("cat /etc/.kyinfo", "银河麒麟专有：milestone/dist_id 里有 SP 补丁级别"),
                c("grep KYLIN_RELEASE_ID /etc/os-release", "银河麒麟：小版本号（如 2403）"),
            ],
            "vendor:neokylin": [
                c("cat /etc/neokylin-release", "中标麒麟发行版信息"),
                c("cat /etc/system-release", "红帽系通用发行版信息"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "arch-cpu",
        "title": "查看架构与 CPU",
        "keywords": ["架构", "cpu", "arm", "aarch64", "龙芯", "飞腾", "鲲鹏", "兆芯", "海光"],
        "commands": {
            "any": [
                c("uname -m", "x86_64 / aarch64 / loongarch64 / mips64"),
                c("lscpu", "CPU 型号、核心数、架构"),
                c("nproc", "可用逻辑核数"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "memory",
        "title": "查看内存",
        "keywords": ["内存", "memory", "free"],
        "commands": {"any": [c("free -h"), c("cat /proc/meminfo | head -5")]},
        "placeholders": [],
    },
    {
        "id": "disk",
        "title": "查看磁盘与分区",
        "keywords": ["磁盘", "分区", "空间", "df", "挂载"],
        "commands": {
            "any": [
                c("df -hT"),
                c("lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT"),
                c("du -sh ~/* 2>/dev/null | sort -h | tail -20", "看主目录里谁最占空间"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "network",
        "title": "查看网络配置",
        "keywords": ["网络", "ip", "网卡", "dns", "网关", "静态ip"],
        "commands": {
            "any": [
                c("ip -br addr", "网卡与 IPv4/IPv6 地址"),
                c("ip route", "默认网关"),
                c("cat /etc/resolv.conf", "DNS"),
                c("nmcli device status", "NetworkManager 管理的设备", tools=["nmcli"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "ports",
        "title": "查看端口占用",
        "keywords": ["端口", "监听", "port", "socket", "占用"],
        "commands": {
            "any": [
                c("ss -lntp", "需要 root 才能看到进程名", root=True, tools=["ss"]),
                c("ss -lnt", "不显示进程名，普通用户可用", tools=["ss"]),
                c("netstat -lntp", "老系统只有 netstat", root=True, tools=["netstat"]),
                c("lsof -i :8767", "查单个端口的占用进程", root=True, tools=["lsof"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "process",
        "title": "查看进程",
        "keywords": ["进程", "ps", "cpu", "占用", "杀进程"],
        "commands": {
            "any": [
                c("ps -eo pid,ppid,%cpu,%mem,comm,args --sort=-%cpu | head -20"),
                c("pgrep -af <关键字>", "按名字/参数模糊查找进程"),
                c("kill -15 <pid>", "先温和结束，必要时再 kill -9"),
            ],
        },
        "placeholders": ["关键字", "pid"],
    },
    {
        "id": "service",
        "title": "查看与操作服务（systemd）",
        "keywords": ["服务", "systemctl", "开机自启", "重启"],
        "commands": {
            "any": [
                c("systemctl list-units --type=service --state=running --no-pager"),
                c("systemctl status <unit> --no-pager"),
                c("sudo systemctl restart <unit>", root=True),
                c("sudo systemctl enable --now <unit>", root=True, note="设为开机自启并立即启动"),
                c("systemctl list-unit-files --state=enabled --no-pager", "看哪些服务开机自启"),
            ],
            "rpm": [c("chkconfig --list", "老红帽系可能还在用 chkconfig", tools=["chkconfig"])],
        },
        "placeholders": ["unit"],
    },
    {
        "id": "logs",
        "title": "查看日志",
        "keywords": ["日志", "journalctl", "syslog", "报错"],
        "commands": {
            "any": [
                c("journalctl -u <unit> -n 100 --no-pager", "按服务看日志", tools=["journalctl"]),
                c("journalctl -p err -b -n 100 --no-pager", "本次开机以来的错误", tools=["journalctl"]),
            ],
            "debian": [c("tail -n 100 /var/log/syslog")],
            "rpm": [c("tail -n 100 /var/log/messages")],
        },
        "placeholders": ["unit"],
    },
    {
        "id": "install",
        "title": "安装软件",
        "keywords": ["安装", "install", "apt", "yum", "dnf", "软件包", "deb", "rpm"],
        "commands": {
            "debian": [
                c("sudo apt update", "先更新索引", root=True, tools=["apt"]),
                c("sudo apt install -y <pkg>", root=True, tools=["apt"]),
                c("sudo apt install -y ./xxx.deb", "安装本地 deb 包（必须带 ./ 路径）", root=True, tools=["apt"]),
                c("sudo dpkg -i xxx.deb && sudo apt -f install -y", "离线 deb 依赖修复", root=True, tools=["dpkg"]),
            ],
            "rpm": [
                c("sudo dnf install -y <pkg>", root=True, tools=["dnf"]),
                c("sudo yum install -y <pkg>", root=True, tools=["yum"]),
                c("sudo dnf install -y ./xxx.rpm", "安装本地 rpm 包", root=True, tools=["dnf"]),
                c("sudo rpm -ivh xxx.rpm", "不带依赖解析的直装", root=True, tools=["rpm"]),
            ],
        },
        "placeholders": ["pkg"],
    },
    {
        "id": "uninstall",
        "title": "卸载软件",
        "keywords": ["卸载", "remove", "purge", "erase"],
        "commands": {
            "debian": [
                c("sudo apt remove -y <pkg>", root=True, tools=["apt"]),
                c("sudo apt purge -y <pkg>", "连配置文件一起删", root=True, tools=["apt"]),
            ],
            "rpm": [
                c("sudo dnf remove -y <pkg>", root=True, tools=["dnf"]),
                c("sudo rpm -e <pkg>", root=True, tools=["rpm"]),
            ],
        },
        "placeholders": ["pkg"],
    },
    {
        "id": "search-package",
        "title": "搜索/查询软件包",
        "keywords": ["搜索", "search", "源里有没有", "版本"],
        "commands": {
            "debian": [
                c("apt-cache search <关键字>", tools=["apt-cache"]),
                c("apt-cache policy <pkg>", "看源里版本与已安装版本", tools=["apt-cache"]),
                c("apt list --installed 2>/dev/null | grep -i <pkg>", tools=["apt"]),
            ],
            "rpm": [
                c("dnf search <关键字>", tools=["dnf"]),
                c("dnf info <pkg>", tools=["dnf"]),
                c("rpm -qa | grep -i <pkg>", tools=["rpm"]),
            ],
        },
        "placeholders": ["关键字", "pkg"],
    },
    {
        "id": "which-package",
        "title": "查文件属于哪个包",
        "keywords": ["属于哪个包", "dpkg -S", "rpm -qf"],
        "commands": {
            "debian": [c("dpkg -S $(command -v <cmd>)", tools=["dpkg"])],
            "rpm": [c("rpm -qf $(command -v <cmd>)", tools=["rpm"])],
        },
        "placeholders": ["cmd"],
    },
    {
        "id": "repo",
        "title": "查看软件源",
        "keywords": ["源", "repo", "sources.list", "镜像"],
        "commands": {
            "debian": [
                c("cat /etc/apt/sources.list"),
                c("ls -l /etc/apt/sources.list.d/"),
                c("apt policy", "各源的优先级与命中情况", tools=["apt"]),
            ],
            "rpm": [
                c("ls -l /etc/yum.repos.d/"),
                c("dnf repolist -v", tools=["dnf"]),
                c("yum repolist", tools=["yum"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "desktop",
        "title": "查看桌面环境与会话类型",
        "keywords": ["桌面", "dde", "ukui", "x11", "wayland", "图形"],
        "commands": {
            "any": [
                c("echo $XDG_CURRENT_DESKTOP $XDG_SESSION_TYPE $DESKTOP_SESSION"),
                c("ps -e -o comm | grep -Ei 'dde|ukui|gnome|kwin|xfce|mate' | sort -u"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "control-center",
        "title": "打开控制中心/设置",
        "keywords": ["控制中心", "设置", "控制面板"],
        "commands": {
            "vendor:uos": [c("dde-control-center", "UOS/深度控制中心", tools=["dde-control-center"])],
            "vendor:kylin": [c("ukui-control-center", "银河麒麟控制面板", tools=["ukui-control-center"])],
            "any": [
                c("mate-control-center", tools=["mate-control-center"]),
                c("gnome-control-center", tools=["gnome-control-center"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "screenshot",
        "title": "截图",
        "keywords": ["截图", "screenshot", "screen"],
        "commands": {
            "any": [
                c("deepin-screenshot", "UOS/深度截图工具", tools=["deepin-screenshot"]),
                c("ukui-screenshot", "银河麒麟截图工具", tools=["ukui-screenshot"]),
                c("gnome-screenshot -f /tmp/screenshot.png", tools=["gnome-screenshot"]),
                c("scrot /tmp/screenshot.png", tools=["scrot"]),
                c("import -window root /tmp/screenshot.png", "ImageMagick 兜底", tools=["import"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "display",
        "title": "查看/设置分辨率（X11）",
        "keywords": ["分辨率", "显示器", "xrandr", "双屏"],
        "commands": {
            "any": [
                c("xrandr", "列出输出与可用分辨率", tools=["xrandr"]),
                c("xrandr --output <output> --mode <mode>", "改分辨率", tools=["xrandr"]),
                c("echo $WAYLAND_DISPLAY", "非空说明是 Wayland 会话，xrandr 不适用"),
            ],
        },
        "placeholders": ["output", "mode"],
    },
    {
        "id": "hostname",
        "title": "查看/修改主机名",
        "keywords": ["主机名", "hostname"],
        "commands": {
            "any": [
                c("hostname"),
                c("hostnamectl", tools=["hostnamectl"]),
                c("sudo hostnamectl set-hostname <name>", root=True, tools=["hostnamectl"]),
            ],
        },
        "placeholders": ["name"],
    },
    {
        "id": "time",
        "title": "时间与时区",
        "keywords": ["时间", "时区", "ntp", "同步"],
        "commands": {
            "any": [
                c("timedatectl", tools=["timedatectl"]),
                c("date"),
                c("cat /etc/timezone"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "firewall",
        "title": "查看防火墙状态",
        "keywords": ["防火墙", "ufw", "firewalld", "iptables", "端口不通"],
        "commands": {
            "debian": [
                c("sudo ufw status verbose", root=True, tools=["ufw"]),
                c("sudo ufw allow <port>/tcp", "放行端口", root=True, tools=["ufw"]),
            ],
            "rpm": [
                c("sudo firewall-cmd --state", root=True, tools=["firewall-cmd"]),
                c("sudo firewall-cmd --list-all", root=True, tools=["firewall-cmd"]),
                c("sudo firewall-cmd --add-port=<port>/tcp --permanent && sudo firewall-cmd --reload",
                  "放行端口", root=True, tools=["firewall-cmd"]),
            ],
            "any": [c("sudo iptables -S", "兜底查看规则", root=True, tools=["iptables"])],
        },
        "placeholders": ["port"],
    },
    {
        "id": "selinux",
        "title": "查看 SELinux/AppArmor",
        "keywords": ["selinux", "apparmor", "安全模块"],
        "commands": {
            "any": [
                c("getenforce", tools=["getenforce"]),
                c("sestatus", tools=["sestatus"]),
                c("aa-status", tools=["aa-status"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "ssh",
        "title": "开启 SSH 服务",
        "keywords": ["ssh", "远程登录", "sshd"],
        "commands": {
            "debian": [
                c("systemctl status ssh --no-pager", tools=["systemctl"]),
                c("sudo apt install -y openssh-server", root=True, tools=["apt"]),
                c("sudo systemctl enable --now ssh", root=True, tools=["systemctl"]),
            ],
            "rpm": [
                c("systemctl status sshd --no-pager", tools=["systemctl"]),
                c("sudo dnf install -y openssh-server", root=True, tools=["dnf"]),
                c("sudo systemctl enable --now sshd", root=True, tools=["systemctl"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "hardware",
        "title": "查看硬件信息",
        "keywords": ["硬件", "lspci", "lsusb", "dmidecode", "型号"],
        "commands": {
            "any": [
                c("lspci", "PCI 设备（显卡/网卡）", tools=["lspci"]),
                c("lsusb", "USB 设备", tools=["lsusb"]),
                c("sudo dmidecode -t system", "整机型号/序列号，需要 root", root=True, tools=["dmidecode"]),
                c("sudo lshw -short", "硬件清单", root=True, tools=["lshw"]),
                c("cat /sys/class/dmi/id/product_name", "整机型号（无需 root）"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "gpu",
        "title": "查看显卡与驱动",
        "keywords": ["显卡", "驱动", "gpu", "openGL"],
        "commands": {
            "any": [
                c("lspci -k | grep -EA3 'VGA|3D'", "看型号与正在使用的内核驱动", tools=["lspci"]),
                c("glxinfo -B", "OpenGL 渲染器", tools=["glxinfo"]),
                c("lsmod | grep -Ei 'nvidia|amdgpu|i915|radeon'"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "user",
        "title": "查看用户与 sudo 权限",
        "keywords": ["用户", "权限", "sudo", "组"],
        "commands": {
            "any": [
                c("id"),
                c("groups"),
                c("sudo -l", "看当前用户能 sudo 哪些命令", root=True),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "boot",
        "title": "开机耗时与自启项",
        "keywords": ["开机慢", "自启", "启动项", "boot"],
        "commands": {
            "any": [
                c("systemd-analyze blame | head -20", tools=["systemd-analyze"]),
                c("systemctl list-unit-files --state=enabled --no-pager"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "container",
        "title": "查看容器",
        "keywords": ["docker", "容器", "podman"],
        "commands": {
            "any": [
                c("docker ps -a", tools=["docker"]),
                c("systemctl status docker --no-pager", tools=["systemctl"]),
                c("podman ps -a", tools=["podman"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "python",
        "title": "查看 Python/Node/Java 运行时",
        "keywords": ["python", "node", "java", "运行时", "开发环境"],
        "commands": {
            "any": [
                c("python3 -V"),
                c("command -v python3 python node java gcc git"),
                c("python3 -m venv /tmp/cnbridge-venv", note="自建虚拟环境，不动系统包"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "locale",
        "title": "查看语言与编码",
        "keywords": ["编码", "乱码", "locale", "中文"],
        "commands": {
            "any": [
                c("locale"),
                c("echo $LANG $LC_ALL"),
                c("localectl status", tools=["localectl"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "proxy",
        "title": "查看代理设置",
        "keywords": ["代理", "proxy", "上网"],
        "commands": {
            "any": [
                c("env | grep -i proxy", "进程环境里的代理（可能为空）"),
                c("gsettings get org.gnome.system.proxy mode", tools=["gsettings"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "printer",
        "title": "查看打印机",
        "keywords": ["打印机", "cups", "lp"],
        "commands": {
            "any": [
                c("lpstat -p -d", tools=["lpstat"]),
                c("systemctl status cups --no-pager", tools=["systemctl"]),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "input-method",
        "title": "查看输入法环境",
        "keywords": ["输入法", "fcitx", "ibus", "中文输入"],
        "commands": {
            "any": [
                c("echo $GTK_IM_MODULE $QT_IM_MODULE $XMODIFIERS"),
                c("ps -e -o comm | grep -Ei 'fcitx|ibus' | sort -u"),
            ],
        },
        "placeholders": [],
    },
    {
        "id": "net-test",
        "title": "网络连通性测试",
        "keywords": ["ping", "连通", "延迟", "curl"],
        "commands": {
            "any": [
                c("ping -c 4 <host>"),
                c("curl -I --max-time 5 http://<host>", tools=["curl"]),
                c("ss -tn state established", "看已建立的连接", tools=["ss"]),
            ],
        },
        "placeholders": ["host"],
    },
]


def _task_commands(task, family, vendor, desktop):
    groups = task.get("commands") or {}
    keys = ["any"]
    if family:
        keys.append(family)
    if vendor:
        keys.append("vendor:" + vendor)
    if desktop:
        keys.append("desktop:" + str(desktop).lower())
    seen = set()
    result = []
    for key in keys:
        for item in groups.get(key, []):
            if item["cmd"] in seen:
                continue
            seen.add(item["cmd"])
            result.append(item)
    return result


def build_cheatsheet(family, vendor=None, desktop=None, tools=None, files=None, task_id=None):
    """生成「这台机器上能直接跑」的命令清单。"""
    tools = set(tools or ())
    files = set(files or ())
    selected = []
    for task in TASKS:
        if task_id and task["id"] != task_id:
            continue
        commands = []
        for item in _task_commands(task, family, vendor, desktop):
            missing_tools = [name for name in item["tools"] if name not in tools]
            missing_files = [path for path in item["files"] if path not in files]
            commands.append(
                {
                    "cmd": item["cmd"],
                    "note": item["note"],
                    "requires_root": item["requires_root"],
                    "tools": item["tools"],
                    "available": not missing_tools and not missing_files,
                    "missing": missing_tools + missing_files,
                }
            )
        selected.append(
            {
                "id": task["id"],
                "title": task["title"],
                "keywords": task["keywords"],
                "placeholders": task.get("placeholders") or [],
                "commands": commands,
            }
        )
    return {
        "family": family,
        "family_label": FAMILY_LABELS.get(family, FAMILY_LABELS["unknown"]),
        "vendor": vendor,
        "vendor_label": VENDOR_LABELS.get(vendor, VENDOR_LABELS["generic"]),
        "desktop": desktop,
        "desktop_label": DESKTOP_LABELS.get(desktop or "UNKNOWN", DESKTOP_LABELS["UNKNOWN"]),
        "tasks": selected,
    }


def build_notes(described, os_release=None, arch=None, privileges=None):
    """针对这台机器给出的「操作前必读」提示。"""
    notes = []
    family = described.get("family")
    vendor = described.get("vendor")
    desktop = described.get("desktop")
    pm = described.get("package_manager")

    if family == "debian":
        notes.append("这是 deb 系系统：安装软件用 apt/dpkg，不要照抄 yum 命令。")
    elif family == "rpm":
        notes.append("这是 rpm 系系统：安装软件用 dnf/yum，不要照抄 apt 命令。")
    elif family == "unknown":
        notes.append("未能确定包管理体系，先用 /probe 看 tools 字段里到底有 apt 还是 dnf。")

    if vendor == "uos":
        notes.append("统信 UOS：版本号看 /etc/os-version 的 MinorVersion，或执行 uosinfo。")
        notes.append("UOS 桌面默认没有安装 ufw，排查端口不通时先确认服务监听地址，再考虑防火墙。")
    elif vendor == "kylin":
        notes.append("银河麒麟：/etc/kylin-build 和 /etc/.kyinfo 里有 SP 补丁级别；桌面版默认用 apt。")
        notes.append("银河麒麟桌面版通常只预装 openssh-client，需要 SSH 时先 apt install openssh-server。")
    elif vendor == "neokylin":
        notes.append("中标麒麟（V7 及更早）多为 rpm 系，服务名常见 sshd 而不是 ssh。")
    elif vendor == "deepin":
        notes.append("深度 Deepin：apt/dpkg 体系，控制中心是 dde-control-center。")

    if desktop == "DDE":
        notes.append("桌面是 DDE：设置中心 dde-control-center，截图工具 deepin-screenshot。")
    elif desktop == "UKUI":
        notes.append("桌面是 UKUI：控制面板 ukui-control-center，截图工具 ukui-screenshot。")
    elif desktop == "UNKNOWN":
        notes.append("桌面环境未知（可能在 SSH/后台环境启动，没有 DISPLAY）：做 GUI 相关操作前先确认图形会话。")

    arch_text = str(arch or "")
    if arch_text in ("aarch64", "arm64"):
        notes.append("ARM64 架构：下载软件包要选 aarch64/arm64 版本，x86_64 的包装不上。")
    elif "loongarch" in arch_text:
        notes.append("LoongArch 架构：软件源与包名常带 loongarch64，很多通用 x86 包不可用。")
    elif "mips" in arch_text:
        notes.append("MIPS 架构（老龙芯）：可用软件较少，优先用系统源里的包。")

    if privileges:
        if privileges.get("is_root"):
            notes.append("服务以 root 运行，命令本身就是 root 权限，注意别误伤系统文件。")
        elif privileges.get("sudo_nopasswd"):
            notes.append("当前用户可免密 sudo，/exec 里可以直接写 sudo。")
        else:
            notes.append("当前用户 sudo 需要密码：/exec 不能代填密码，需要提权的操作请走会话（/sessions）再输入密码。")

    if pm:
        notes.append("包管理器实际命令：{0}（可用 /cheatsheet 查看对得上的写法）。".format(pm))
    return notes
