# -*- coding: utf-8 -*-
"""环境探测：把这台「不知道是什么」的国产机器摸清楚。

一次 ``/probe`` 只跑**一个** shell 脚本（而不是几十次往返），脚本里每段用
``@@CNB-SECTION:xxx@@`` 分隔，最后在服务端解析成结构化 JSON：

* 发行版：``/etc/os-release`` + UOS 的 ``/etc/os-version``、麒麟的 ``/etc/kylin-build``/``/etc/.kyinfo``；
* 硬件：CPU 型号/核心数、内存、磁盘；
* 桌面：DDE/UKUI、X11/Wayland、显示变量；
* 权限：是否 root、sudo 是否免密；
* 工具链：apt/dnf/systemctl/ss/xrandr... 到底有没有；
* 结论：家族（deb/rpm）、厂商、包管理器，以及给操作者的注意事项。

脚本里统一 ``LC_ALL=C``，否则中文系统上 ``lscpu`` 会输出「架构：aarch64」，
正则解析会全部失配。原始环境语言另外单独采集。
"""

import os
import re
import time

from . import knowledge
from .errors import unavailable
from .runner import run_command
from .util import now_iso

SECTION_PREFIX = "@@CNB-SECTION:"

# 需要现场确认是否存在的外部命令/桌面组件。知识库里的 ``tools`` 依赖这些名字。
TOOL_GROUPS = [
    "apt apt-get apt-cache dpkg dnf yum rpm zypper pacman",
    "systemctl systemd-analyze journalctl service chkconfig",
    "ss netstat lsof nmcli ip ifconfig iptables",
    "ufw firewall-cmd getenforce sestatus aa-status",
    "hostnamectl timedatectl localectl",
    "python3 python node java gcc g++ git curl wget vim nano tar unzip",
    "docker podman",
    "xrandr xdotool gsettings scrot import glxinfo",
    "gnome-screenshot deepin-screenshot ukui-screenshot",
    "dde-control-center ukui-control-center mate-control-center gnome-control-center",
    "deepin-terminal ukui-terminal kylin-software-center",
    "uosinfo lspci lsusb dmidecode lshw lpstat im-config",
]
TOOL_LIST = " ".join(TOOL_GROUPS).split()

BASIC_SECTIONS = [
    ("locale", 'echo "LANG=${LANG:-}"; echo "LC_ALL=${LC_ALL:-}"; echo "LANGUAGE=${LANGUAGE:-}"; locale 2>/dev/null | head -3'),
    (
        "session",
        'echo "XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-}"; '
        'echo "XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-}"; '
        'echo "XDG_SESSION_DESKTOP=${XDG_SESSION_DESKTOP:-}"; '
        'echo "DESKTOP_SESSION=${DESKTOP_SESSION:-}"; '
        'echo "DISPLAY=${DISPLAY:-}"; '
        'echo "WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-}"; '
        'echo "SHELL=${SHELL:-}"; '
        'echo "TERM=${TERM:-}"; '
        'echo "SSH_CONNECTION=${SSH_CONNECTION:-}"',
    ),
    ("os_release", "cat /etc/os-release 2>/dev/null"),
    ("os_version", "cat /etc/os-version 2>/dev/null"),
    ("uniontech_release", "cat /etc/UnionTech-release 2>/dev/null"),
    (
        "kylin",
        "cat /etc/kylin-build 2>/dev/null; echo '---'; "
        "cat /etc/.kyinfo 2>/dev/null; echo '---'; cat /etc/.kylinfo 2>/dev/null",
    ),
    ("uname", 'uname -a 2>/dev/null; echo "ARCH=$(uname -m 2>/dev/null)"; echo "BITS=$(getconf LONG_BIT 2>/dev/null)"'),
    ("hostname", "hostname 2>/dev/null; hostnamectl 2>/dev/null | head -10"),
    ("uptime", 'cat /proc/uptime 2>/dev/null; echo "NOW=$(date +%s 2>/dev/null)"'),
    ("lscpu", "lscpu 2>/dev/null"),
    ("meminfo", "head -6 /proc/meminfo 2>/dev/null"),
    ("df", "df -hT -x tmpfs -x devtmpfs -x squashfs -x overlay 2>/dev/null"),
    ("ip", "ip -br addr 2>/dev/null || ifconfig -a 2>/dev/null | head -40"),
    ("route", "ip route 2>/dev/null | head -4"),
    ("dns", "grep -v '^#' /etc/resolv.conf 2>/dev/null | grep -v '^$' | head -5"),
    ("user", 'id 2>/dev/null; echo "USER_NAME=${USER:-$(whoami 2>/dev/null)}"; '
             'echo "HOME_DIR=${HOME:-}"; '
             'echo "SUDO_NOPASSWD=$(sudo -n true 2>/dev/null && echo yes || echo no)"; '
             'echo "SUDO_PRESENT=$(command -v sudo >/dev/null 2>&1 && echo yes || echo no)"'),
    ("init", "ps -p 1 -o comm= 2>/dev/null; systemctl is-system-running 2>/dev/null"),
    (
        "virt",
        "systemd-detect-virt 2>/dev/null; "
        "cat /sys/class/dmi/id/product_name 2>/dev/null; "
        "cat /sys/class/dmi/id/sys_vendor 2>/dev/null",
    ),
    ("tools", "; ".join('command -v {0} >/dev/null 2>&1 && echo "{0}=yes"'.format(name) for name in TOOL_LIST)),
    (
        "runtime",
        'python3 -V 2>&1 | head -1; node -v 2>&1 | head -1; '
        'java -version 2>&1 | head -1; gcc --version 2>&1 | head -1; git --version 2>&1 | head -1',
    ),
    (
        "security",
        "getenforce 2>/dev/null; aa-status --enabled 2>/dev/null && echo AA=enabled; "
        "command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | head -1; "
        "command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state 2>/dev/null",
    ),
    ("failed", "systemctl --failed --no-legend 2>/dev/null | head -8"),
]

FULL_SECTIONS = [
    ("packages", "dpkg -l 2>/dev/null | wc -l; rpm -qa 2>/dev/null | wc -l"),
    ("disks", "lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT 2>/dev/null | head -30"),
    ("kernel_log", "dmesg 2>/dev/null | tail -20"),
    ("timers", "systemctl list-timers --no-pager 2>/dev/null | head -10"),
]


def build_script(level="basic"):
    """拼出探测脚本。"""
    sections = list(BASIC_SECTIONS)
    if str(level).lower() == "full":
        sections += FULL_SECTIONS
    lines = [
        "# cn-desktop-bridge 环境探测脚本（只读命令，不含任何写操作）",
        'echo "CNB_PROBE_VERSION=1"',
    ]
    for name, body in sections:
        lines.append("printf '%s\\n' '{0}{1}@@'".format(SECTION_PREFIX, name))
        lines.append(body)
        if name == "session":
            # 语言变量已采集，之后的命令统一用 C locale，保证 lscpu / hostnamectl /
            # df 的字段名是英文，正则解析不会因为中文标签而失配。
            lines.append("export LC_ALL=C LANG=C 2>/dev/null || true")
    lines.append("printf '%s\\n' '{0}end@@'".format(SECTION_PREFIX))
    lines.append("exit 0")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def split_sections(raw):
    """把脚本输出按标记切成 ``{段名: 文本}``。"""
    sections = {}
    current = None
    buffer = []
    marker = re.compile(r"^" + re.escape(SECTION_PREFIX) + r"([A-Za-z0-9_]+)@@\s*$")
    for line in (raw or "").splitlines():
        match = marker.match(line.strip())
        if match:
            if current is not None:
                sections[current] = "\n".join(buffer).strip("\n")
            current = match.group(1)
            buffer = []
            continue
        if current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip("\n")
    return sections


def parse_shell_assignments(text):
    """解析 ``KEY=value`` 行（允许值里有空格）。"""
    result = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        result[key] = value.strip()
    return result


def parse_os_release(text):
    """解析 ``/etc/os-release``（KEY=值，值可能带引号）。"""
    data = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        data[key.strip()] = value
    return data


def parse_ini_like(text):
    """解析 UOS ``/etc/os-version``、麒麟 ``/etc/.kyinfo`` 这类 INI 风格文件。

    返回扁平的 ``{小写键: 值}``，忽略 ``[section]`` 头与带 ``[]`` 的本地化键。
    """
    data = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("[") or line.startswith(";"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if "[" in key:  # SystemName[zh_CN]
            continue
        data[key.lower()] = value.strip()
    return data


def parse_uname(text):
    data = parse_shell_assignments(text)
    first = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    parts = first.split()
    result = {
        "sysname": parts[0] if parts else None,
        "nodename": parts[1] if len(parts) > 1 else None,
        "release": parts[2] if len(parts) > 2 else None,
        "version": parts[3] if len(parts) > 3 else None,
        "machine": parts[-1] if len(parts) > 4 else data.get("ARCH"),
        "arch": data.get("ARCH") or (parts[-1] if len(parts) > 4 else None),
        "bits": data.get("BITS"),
    }
    try:
        result["bits"] = int(result["bits"]) if result["bits"] else None
    except (TypeError, ValueError):
        result["bits"] = None
    return result


def parse_lscpu(text):
    """解析 ``lscpu``（C locale）。兼容 x86 / ARM / LoongArch 的不同字段。"""
    fields = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields[key.strip().lower()] = value.strip()
    model = (
        fields.get("model name")
        or fields.get("model")
        or fields.get("processor")
        or fields.get("hardware")
        or ""
    )
    cpu = {
        "arch": fields.get("architecture"),
        "model": model.strip() or None,
        "cores": _int(fields.get("cpu(s)")),
        "threads_per_core": _int(fields.get("thread(s) per core")),
        "cores_per_socket": _int(fields.get("core(s) per socket")),
        "sockets": _int(fields.get("socket(s)")),
        "vendor": fields.get("vendor id") or fields.get("implementer"),
        "mhz_max": _float(fields.get("cpu max mhz")),
        "mhz_min": _float(fields.get("cpu min mhz")),
        "op_modes": fields.get("cpu op-mode(s)"),
    }
    return cpu


def parse_meminfo(text):
    """解析 ``/proc/meminfo`` 前几行。"""
    values = {}
    for line in (text or "").splitlines():
        match = re.match(r"^([A-Za-z_() ]+):\s+(\d+)\s*(kB)?", line)
        if not match:
            continue
        key = match.group(1).strip().lower().replace("(", "_").replace(")", "")
        number = int(match.group(2))
        values[key] = number * 1024 if match.group(3) else number
    total = values.get("memtotal")
    available = values.get("memavailable") or values.get("memfree")
    return {
        "total_bytes": total,
        "available_bytes": available,
        "total_human": _human_mb(total),
        "available_human": _human_mb(available),
        "usage_percent": round(100.0 * (1 - available / total), 1) if total and available else None,
    }


def parse_df(text):
    """解析 ``df -hT`` 输出。"""
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.lower().startswith("filesystem"):
            continue
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        rows.append(
            {
                "filesystem": parts[0],
                "fstype": parts[1],
                "size": parts[2],
                "used": parts[3],
                "avail": parts[4],
                "use_percent": parts[5],
                "mount": parts[6],
            }
        )
    return rows


def parse_ip_br(text):
    """解析 ``ip -br addr``（或 ifconfig 的兜底输出）。"""
    interfaces = []
    for line in (text or "").splitlines():
        line = line.rstrip()
        if not line.strip():
            continue
        if re.match(r"^\d+:\s", line.strip()):  # ifconfig 兜底格式
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0].rstrip(":")
        state = parts[1]
        addresses = []
        for item in parts[2:]:
            if "/" in item or ":" in item:
                addresses.append(item)
        interfaces.append({"name": name, "state": state, "addresses": addresses})
    return interfaces


def parse_route(text):
    """解析默认网关。"""
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "default":
            gateway = parts[2]
            device = None
            if "dev" in parts:
                index = parts.index("dev")
                if index + 1 < len(parts):
                    device = parts[index + 1]
            return {"gateway": gateway, "device": device}
    return {"gateway": None, "device": None}


def parse_dns(text):
    servers = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].lower() == "nameserver":
            servers.append(parts[1])
    return servers


def parse_id(text):
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    result = {"user": None, "uid": None, "gid": None, "groups": []}
    match = re.search(r"uid=(\d+)\(([^)]*)\)", line)
    if match:
        result["uid"] = int(match.group(1))
        result["user"] = match.group(2)
    match = re.search(r"gid=(\d+)\(([^)]*)\)", line)
    if match:
        result["gid"] = int(match.group(1))
    match = re.search(r"groups=([^\s]+)", line)
    if match:
        result["groups"] = re.findall(r"\d+\(([^)]*)\)", match.group(1))
    return result


def parse_tools(text):
    """解析工具存在性：``name=yes``。"""
    tools = set()
    for line in (text or "").splitlines():
        line = line.strip()
        if line.endswith("=yes"):
            tools.add(line[:-4])
    return tools


def parse_runtime(text):
    """解析 python/node/java/gcc/git 版本行。"""
    result = {}
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    for line in lines:
        match = re.match(r"^Python\s+([\w.]+)", line)
        if match:
            result["python3"] = match.group(1)
            continue
        match = re.match(r"^v(\d+\.\d+\.\d+)", line)
        if match and "node" not in result:
            result["node"] = match.group(1)
            continue
        match = re.search(r'version "([^"]+)"', line)
        if match:
            result["java"] = match.group(1)
            continue
        match = re.match(r"^(?:gcc|cc)\s+\(.*\)\s+([\w.]+)", line)
        if match:
            result["gcc"] = match.group(1)
            continue
        match = re.match(r"^git version\s+([\w.]+)", line)
        if match:
            result["git"] = match.group(1)
    return result


def parse_hostnamectl(text):
    data = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower().replace(" ", "_")
        if key in ("static_hostname", "operating_system", "kernel", "architecture", "hardware_vendor", "hardware_model", "firmware_version", "virtualization", "chassis", "machine_id", "boot_id"):
            data[key] = value.strip()
    return data


def parse_uptime(text):
    values = parse_shell_assignments(text)
    result = {"uptime_seconds": None, "now": None}
    first = (text or "").strip().split()
    if first:
        try:
            result["uptime_seconds"] = int(float(first[0]))
        except ValueError:
            pass
    if values.get("NOW"):
        try:
            result["now"] = int(values["NOW"])
        except ValueError:
            pass
    return result


def parse_kylin(text):
    """解析 ``/etc/kylin-build``、``/etc/.kyinfo``、``/etc/.kylinfo`` 的组合输出。"""
    chunks = (text or "").split("---")
    build = chunks[0].strip() if chunks else ""
    kyinfo = parse_ini_like(chunks[1]) if len(chunks) > 1 else {}
    kylinfo = parse_ini_like(chunks[2]) if len(chunks) > 2 else {}
    milestone = kyinfo.get("milestone") or kylinfo.get("milestone")
    return {
        "build": build or None,
        "milestone": milestone,
        "dist_id": kyinfo.get("dist_id"),
        "product": kyinfo.get("name"),
        "arch": kyinfo.get("arch"),
        "time": kyinfo.get("time"),
    }


def parse_security(text):
    result = {"selinux": None, "apparmor": None, "firewall": None}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line in ("Enforcing", "Permissive", "Disabled"):
            result["selinux"] = line.lower()
        elif line.strip() == "AA=enabled":
            result["apparmor"] = "enabled"
        elif line.startswith("Status:"):
            result["firewall"] = "ufw:" + line.split(":", 1)[1].strip().lower()
        elif line in ("running", "not running"):
            result["firewall"] = "firewalld:" + line
    return result


def parse_packages_count(text):
    numbers = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line.isdigit():
            numbers.append(int(line))
    numbers = [number for number in numbers if number > 1]
    return max(numbers) if numbers else None


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


def summarize(sections, level="basic", duration_ms=0, tools_override=None):
    """把解析出来的各段拼成最终响应。"""
    os_release = parse_os_release(sections.get("os_release"))
    os_version = parse_ini_like(sections.get("os_version"))
    kylin = parse_kylin(sections.get("kylin"))
    uniontech = (sections.get("uniontech_release") or "").strip()
    uname = parse_uname(sections.get("uname"))
    hostnamectl = parse_hostnamectl(sections.get("hostname"))
    cpu = parse_lscpu(sections.get("lscpu"))
    memory = parse_meminfo(sections.get("meminfo"))
    disks = parse_df(sections.get("df"))
    interfaces = parse_ip_br(sections.get("ip"))
    route = parse_route(sections.get("route"))
    dns = parse_dns(sections.get("dns"))
    identity = parse_id(sections.get("user"))
    user_extra = parse_shell_assignments(sections.get("user"))
    tools = parse_tools(sections.get("tools"))
    if tools_override:
        tools |= set(tools_override)
    runtime = parse_runtime(sections.get("runtime"))
    security = parse_security(sections.get("security"))
    session = parse_shell_assignments(sections.get("session"))
    locale_info = parse_shell_assignments(sections.get("locale"))
    uptime = parse_uptime(sections.get("uptime"))
    init_text = (sections.get("init") or "").strip()
    init_name = init_text.splitlines()[0].strip() if init_text else None
    system_state = init_text.splitlines()[1].strip() if len(init_text.splitlines()) > 1 else None
    virt_lines = [line.strip() for line in (sections.get("virt") or "").splitlines() if line.strip()]
    product_name = virt_lines[1] if len(virt_lines) > 1 else None
    sys_vendor = virt_lines[2] if len(virt_lines) > 2 else None
    virt = virt_lines[0] if virt_lines else None

    described = knowledge.describe(os_release, tools, session)
    vendor = described["vendor"]
    # UOS / 麒麟的专有文件可以反过来纠正 ID 缺失的情况
    if os_version and vendor == "generic":
        vendor = "uos"
        described["vendor"] = vendor
        described["vendor_label"] = knowledge.VENDOR_LABELS.get(vendor, "")
    if kylin.get("milestone") and vendor == "generic":
        vendor = "kylin"
        described["vendor"] = vendor
        described["vendor_label"] = knowledge.VENDOR_LABELS.get(vendor, "")

    build = None
    if vendor == "uos":
        build = os_version.get("minorversion") or os_version.get("majorversion")
    elif vendor == "kylin":
        build = kylin.get("milestone") or kylin.get("build")
    release_id = os_release.get("KYLIN_RELEASE_ID") or os_release.get("VERSION_ID")

    os_info = {
        "id": os_release.get("ID"),
        "name": os_release.get("NAME"),
        "pretty_name": os_release.get("PRETTY_NAME"),
        "version": os_release.get("VERSION"),
        "version_id": os_release.get("VERSION_ID"),
        "codename": os_release.get("VERSION_CODENAME"),
        "id_like": os_release.get("ID_LIKE"),
        "release_id": release_id,
        "build": build,
        "family": described["family"],
        "family_label": described["family_label"],
        "vendor": vendor,
        "vendor_label": described["vendor_label"],
        "package_manager": described["package_manager"],
        "files": {
            "/etc/os-release": bool(sections.get("os_release")),
            "/etc/os-version": bool(sections.get("os_version")),
            "/etc/kylin-build": bool(kylin.get("build")),
            "/etc/.kyinfo": bool(kylin.get("milestone") or kylin.get("dist_id")),
            "/etc/UnionTech-release": bool(uniontech),
        },
        "raw": {
            "os_release": os_release,
            "os_version": os_version,
            "kylin": kylin,
            "uniontech_release": uniontech or None,
        },
    }

    privileges = {
        "user": identity.get("user") or user_extra.get("USER_NAME"),
        "uid": identity.get("uid"),
        "gid": identity.get("gid"),
        "groups": identity.get("groups") or [],
        "is_root": (identity.get("uid") == 0) or (user_extra.get("USER_NAME") == "root"),
        "sudo_present": user_extra.get("SUDO_PRESENT") == "yes",
        "sudo_nopasswd": user_extra.get("SUDO_NOPASSWD") == "yes",
        "home": user_extra.get("HOME_DIR"),
    }

    desktop = {
        "de": described["desktop"],
        "de_label": described["desktop_label"],
        "xdg_current_desktop": session.get("XDG_CURRENT_DESKTOP") or None,
        "session_type": session.get("XDG_SESSION_TYPE") or None,
        "desktop_session": session.get("DESKTOP_SESSION") or None,
        "display": session.get("DISPLAY") or None,
        "wayland_display": session.get("WAYLAND_DISPLAY") or None,
        "remote": bool(session.get("SSH_CONNECTION")),
    }

    network = {
        "hostname": hostnamectl.get("static_hostname") or uname.get("nodename"),
        "interfaces": interfaces,
        "default_gateway": route.get("gateway"),
        "default_device": route.get("device"),
        "dns": dns,
    }

    result = {
        "ok": True,
        "collected_at": now_iso(),
        "level": level,
        "duration_ms": duration_ms,
        "system": {
            "hostname": network["hostname"],
            "kernel": uname.get("release"),
            "kernel_version": uname.get("version"),
            "arch": uname.get("arch") or cpu.get("arch"),
            "bits": uname.get("bits"),
            "os": os_info,
            "init": init_name,
            "system_state": system_state,
            "virt": virt,
            "product_name": product_name,
            "sys_vendor": sys_vendor,
            "uptime_seconds": uptime.get("uptime_seconds"),
            "boot_time": (
                (uptime["now"] - uptime["uptime_seconds"]) if uptime.get("now") and uptime.get("uptime_seconds") else None
            ),
            "operating_system": hostnamectl.get("operating_system"),
            "chassis": hostnamectl.get("chassis"),
        },
        "hardware": {
            "cpu": cpu,
            "memory": memory,
            "disks": disks,
        },
        "desktop": desktop,
        "network": network,
        "privileges": privileges,
        "packages": {
            "family": described["family"],
            "family_label": described["family_label"],
            "vendor": vendor,
            "vendor_label": described["vendor_label"],
            "package_manager": described["package_manager"],
            "installed_count": parse_packages_count(sections.get("packages")),
        },
        "runtime": runtime,
        "tools": {name: (name in tools) for name in sorted(tools)},
        "security": security,
        "locale": {
            "lang": locale_info.get("LANG") or None,
            "lc_all": locale_info.get("LC_ALL") or None,
            "language": locale_info.get("LANGUAGE") or None,
        },
        "notes": knowledge.build_notes(described, os_release, uname.get("arch"), privileges),
    }
    result["notes"].extend(_extra_notes(result))
    return result


def _extra_notes(result):
    """根据探测结果补充的临时提示。"""
    notes = []
    root_disk = next((item for item in result["hardware"]["disks"] if item.get("mount") == "/"), None)
    if root_disk:
        try:
            percent = int(str(root_disk.get("use_percent") or "0").rstrip("%"))
            if percent >= 90:
                notes.append("根分区已使用 {0}，先清理再装软件。".format(root_disk.get("use_percent")))
        except ValueError:
            pass
    memory = result["hardware"]["memory"]
    if memory.get("usage_percent") and memory["usage_percent"] >= 90:
        notes.append("内存使用率 {0}%，注意别跑大编译任务。".format(memory["usage_percent"]))
    if result["system"]["virt"] and result["system"]["virt"] not in ("none", ""):
        notes.append("运行在虚拟化环境中（{0}），硬件信息可能被透传/裁剪。".format(result["system"]["virt"]))
    return notes


class EnvironmentProbe(object):
    """执行探测脚本并解析。"""

    def __init__(self, config, logger=None, runner_fn=None):
        self.config = config
        self.logger = logger
        self._run = runner_fn or run_command

    def collect(self, level="basic", raw=False, timeout=None):
        if os.name != "posix":
            raise unavailable(
                "环境探测只支持 Linux（当前服务运行在 {0}）".format(os.name),
                code="unsupported_platform",
                hint="本项目的目标机服务部署在 UOS/麒麟等 Linux 桌面；Windows 上仅用于开发自测",
            )
        level = "full" if str(level).lower() == "full" else "basic"
        script = build_script(level)
        budget = min(int(self.config.max_output_bytes or 2097152), 4 * 1024 * 1024)
        started = time.monotonic()
        result = self._run(
            script,
            timeout=float(timeout or self.config.probe_timeout or 20),
            max_output_bytes=budget,
            encoding="utf-8",
            shell="bash" if os.path.exists("/bin/bash") else "sh",
        )
        duration_ms = int((time.monotonic() - started) * 1000)
        sections = split_sections(result.stdout)
        if self.logger is not None and result.exit_code not in (0, None):
            self.logger.debug("探测脚本退出码 %s：%s", result.exit_code, (result.stderr or "")[:400])
        summary = summarize(sections, level, duration_ms)
        if raw:
            summary["raw"] = sections
        return summary

    def collect_facts(self, timeout=8):
        """轻量探测：只取发行版、工具存在性、桌面会话和专有文件。

        ``/cheatsheet`` 用它判断「这台机器到底能跑哪些命令」，比完整探测快得多。
        """
        if os.name != "posix":
            raise unavailable(
                "环境探测只支持 Linux（当前服务运行在 {0}）".format(os.name),
                code="unsupported_platform",
            )
        script = build_facts_script()
        result = self._run(
            script,
            timeout=float(timeout),
            max_output_bytes=512 * 1024,
            encoding="utf-8",
            shell="bash" if os.path.exists("/bin/bash") else "sh",
        )
        sections = split_sections(result.stdout)
        return parse_facts(sections)


def build_facts_script():
    """轻量事实脚本：一次 shell 调用搞定。"""
    lines = ["# cn-desktop-bridge 轻量事实采集", 'echo "FACTS=1"']
    for name, body in FACTS_SECTIONS:
        lines.append("printf '%s\\n' '{0}{1}@@'".format(SECTION_PREFIX, name))
        lines.append(body)
    lines.append("printf '%s\\n' '{0}end@@'".format(SECTION_PREFIX))
    lines.append("exit 0")
    return "\n".join(lines)


FACTS_SECTIONS = [
    ("os_release", "cat /etc/os-release 2>/dev/null"),
    ("os_version", "cat /etc/os-version 2>/dev/null"),
    (
        "kylin",
        "cat /etc/kylin-build 2>/dev/null; echo '---'; cat /etc/.kyinfo 2>/dev/null; echo '---'; "
        "cat /etc/.kylinfo 2>/dev/null",
    ),
    (
        "session",
        'echo "XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-}"; '
        'echo "XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-}"; '
        'echo "DESKTOP_SESSION=${DESKTOP_SESSION:-}"; '
        'echo "DISPLAY=${DISPLAY:-}"',
    ),
    (
        "tools",
        "; ".join('command -v {0} >/dev/null 2>&1 && echo "{0}=yes"'.format(name) for name in TOOL_LIST),
    ),
    (
        "files",
        "for f in /etc/os-version /etc/kylin-build /etc/.kyinfo /etc/UnionTech-release; do "
        'test -e "$f" && echo "$f=yes"; done',
    ),
]


def parse_facts(sections):
    """把轻量事实整理成 ``{os_release, tools, session, files, kylin, os_version}``。"""
    files = set()
    for line in (sections.get("files") or "").splitlines():
        line = line.strip()
        if line.endswith("=yes"):
            files.add(line[:-4])
    return {
        "os_release": parse_os_release(sections.get("os_release")),
        "os_version": parse_ini_like(sections.get("os_version")),
        "kylin": parse_kylin(sections.get("kylin")),
        "session": parse_shell_assignments(sections.get("session")),
        "tools": parse_tools(sections.get("tools")),
        "files": files,
    }


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _float(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _human_mb(value):
    if not value:
        return None
    return "{0:.1f} GB".format(value / (1024.0 ** 3)) if value >= 1024 ** 3 else "{0:.0f} MB".format(value / (1024.0 ** 2))
