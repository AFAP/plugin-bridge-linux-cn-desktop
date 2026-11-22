#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""国产桌面 AI 桥接器 · 本机客户端（供 AI 助手 / 脚本调用）。

纯标准库，无需 pip install。在**跑 AI 的那台机器**上执行，通过 HTTP 操作局域网内
目标机上的桥接器服务。服务端不做鉴权，只限制内网来源。

快速开始：

    python bridge.py discover                                  # 局域网里找桥接器
    python bridge.py targets add uos1 http://192.168.1.20:8767
    python bridge.py selfcheck                                 # 一次验证连通性
    python bridge.py probe                                     # 这台机器到底是什么系统
    python bridge.py exec "uname -a"                           # 执行命令
    python bridge.py cheatsheet --task install                 # 装软件该用什么命令

目标登记在 ``%APPDATA%\\cn-desktop-bridge\\targets.json``（Linux/macOS 为
``~/.config/cn-desktop-bridge/targets.json``），也可以用 ``--base``
或环境变量 ``CN_BRIDGE_BASE`` 临时指定。

退出码：
    0  成功
    1  远端命令执行失败（exit_code 非 0），或探测结果不健康
    2  连不上 / HTTP 错误 / 服务端返回错误
    3  本地用法或配置错误（没登记目标、文件不存在等）
"""

import argparse
import http.client
import json
import os
import socket
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

VERSION = "1.1.0"
DEFAULT_PORT = 8767
DISCOVERY_MAGIC = b"CNBRIDGE/1 DISCOVER"
DISCOVERY_SERVICE = "cn-desktop-bridge"

EXIT_OK = 0
EXIT_REMOTE_FAILED = 1
EXIT_NETWORK = 2
EXIT_USAGE = 3


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def ensure_utf8_console():
    """Windows 控制台默认不是 UTF-8，中文输出会变成乱码或抛异常。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def print_line(text=""):
    sys.stdout.write(str(text) + "\n")
    sys.stdout.flush()


def print_err(text=""):
    sys.stderr.write(str(text) + "\n")
    sys.stderr.flush()


def display_width(text):
    width = 0
    for char in str(text):
        if unicodedata.east_asian_width(char) in ("F", "W"):
            width += 2
        elif unicodedata.combining(char):
            continue
        else:
            width += 1
    return width


def pad(text, width):
    text = "" if text is None else str(text)
    return text + " " * max(0, width - display_width(text))


def config_dir():
    base = os.environ.get("CN_BRIDGE_CLIENT_DIR")
    if base:
        return os.path.expanduser(base)
    if os.name == "nt":
        root = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    else:
        root = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(root, "cn-desktop-bridge")


def targets_path(explicit=None):
    if explicit:
        return os.path.expanduser(explicit)
    env = os.environ.get("CN_BRIDGE_TARGETS")
    if env:
        return os.path.expanduser(env)
    return os.path.join(config_dir(), "targets.json")


def load_targets(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            payload = json.load(stream)
    except (OSError, ValueError):
        return {"version": 1, "default": None, "targets": {}}
    if not isinstance(payload, dict):
        return {"version": 1, "default": None, "targets": {}}
    payload.setdefault("targets", {})
    payload.setdefault("default", None)
    return payload


def save_targets(path, payload):
    directory = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(directory):
        os.makedirs(directory, 0o700)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)


def normalize_base(value):
    text = str(value or "").strip()
    if not text:
        return ""
    if not text.startswith("http://") and not text.startswith("https://"):
        text = "http://" + text
    return text.rstrip("/")


# ---------------------------------------------------------------------------
# 目标解析
# ---------------------------------------------------------------------------


class Target(object):
    def __init__(self, name, base, note=""):
        self.name = name
        self.base = normalize_base(base)
        self.note = note or ""

    def describe(self):
        return "{0} ({1})".format(self.name or "-", self.base)


class ClientError(Exception):
    def __init__(self, message, code=EXIT_USAGE, hint=None):
        Exception.__init__(self, message)
        self.message = message
        self.code = code
        self.hint = hint


def resolve_target(args, require=True):
    """按 --base > 环境变量 > 目标登记 的顺序取目标。"""
    base = getattr(args, "base", None)
    name = getattr(args, "target", None)
    path = targets_path(getattr(args, "config", None))
    store = load_targets(path)

    if base:
        return Target(name or "adhoc", base)

    env_base = os.environ.get("CN_BRIDGE_BASE")
    if env_base:
        return Target(name or "env", env_base)

    targets = store.get("targets") or {}
    chosen = name or store.get("default")
    if not chosen and len(targets) == 1:
        chosen = list(targets.keys())[0]
    if not chosen:
        if not require:
            return None
        raise ClientError(
            "还没有登记目标机",
            EXIT_USAGE,
            hint=(
                "先登记一台：\n"
                "  python bridge.py targets add uos1 http://192.168.1.20:8767\n"
                "或用 --base（也支持环境变量 CN_BRIDGE_BASE）\n"
                "不知道地址？先在目标机上启动服务，然后执行 python bridge.py discover"
            ),
        )
    entry = targets.get(chosen)
    if not isinstance(entry, dict):
        raise ClientError("目标不存在：{0}".format(chosen), EXIT_USAGE,
                          hint="用 python bridge.py targets list 查看已登记的目标")
    return Target(chosen, entry.get("base") or "", entry.get("note") or "")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Response(object):
    def __init__(self, status, body, headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}

    @property
    def ok(self):
        return 200 <= self.status < 300 and isinstance(self.body, dict) and self.body.get("ok") is not False

    def error_text(self):
        if isinstance(self.body, dict) and isinstance(self.body.get("error"), dict):
            err = self.body["error"]
            text = err.get("message") or err.get("code") or "未知错误"
            if err.get("hint"):
                text += "\n提示：" + err["hint"]
            return text
        return str(self.body)[:500]


def request(target, method, path, payload=None, timeout=60, raw=False):
    url = target.base + path
    data = None
    headers = {"Accept": "application/json", "User-Agent": "cnbridge-client/" + VERSION}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read()
            status = getattr(response, "status", 200)
            response_headers = dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        body = exc.read()
        status = exc.code
        response_headers = dict(exc.headers.items()) if exc.headers else {}
    except urllib.error.URLError as exc:
        raise ClientError(
            "连不上桥接器 {0}：{1}".format(target.base, exc.reason),
            EXIT_NETWORK,
            hint="确认目标机服务在跑（目标机上执行 bridge_server.py --status），且两台机器在同一局域网、防火墙放行端口",
        )
    except (socket.timeout, TimeoutError):
        raise ClientError("请求超时：{0} {1}".format(method, path), EXIT_NETWORK, hint="加大 --timeout 重试")
    except (http.client.HTTPException, OSError) as exc:
        raise ClientError("请求失败：{0}".format(exc), EXIT_NETWORK)

    if raw:
        return Response(status, body, response_headers)
    text = body.decode("utf-8", "replace")
    try:
        parsed = json.loads(text) if text else {}
    except ValueError:
        parsed = {"ok": False, "raw": text}
    return Response(status, parsed, response_headers)


def api(target, method, path, payload=None, timeout=60):
    """发请求；HTTP 错误统一转成 ClientError。"""
    response = request(target, method, path, payload, timeout)
    if response.status == 403:
        raise ClientError("被拒绝：" + response.error_text(), EXIT_NETWORK)
    if response.status == 404 and isinstance(response.body, dict) and response.body.get("error", {}).get("code") == "endpoint_not_found":
        raise ClientError("接口不存在（桥接器版本可能过旧）：" + path, EXIT_NETWORK)
    if not response.ok:
        raise ClientError("服务端返回错误（HTTP {0}）：{1}".format(response.status, response.error_text()), EXIT_NETWORK)
    return response.body


# ---------------------------------------------------------------------------
# 输出格式
# ---------------------------------------------------------------------------


def dump_json(payload):
    print_line(json.dumps(payload, ensure_ascii=False, indent=2))


def print_table(rows, header=None):
    if not rows:
        return
    widths = []
    for column in range(len(rows[0])):
        width = max(display_width(str(row[column])) for row in rows)
        widths.append(width)
    if header:
        print_line("  ".join(pad(item, widths[index]) for index, item in enumerate(header)))
        print_line("  ".join("-" * widths[index] for index in range(len(header))))
    for row in rows:
        print_line("  ".join(pad(item, widths[index]) for index, item in enumerate(row)))


def human_uptime(seconds):
    try:
        value = int(float(seconds))
    except (TypeError, ValueError):
        return "-"
    if value < 60:
        return "{0} 秒".format(value)
    if value < 3600:
        return "{0} 分钟".format(value // 60)
    if value < 86400:
        return "{0} 小时 {1} 分".format(value // 3600, (value % 3600) // 60)
    return "{0} 天 {1} 小时".format(value // 86400, (value % 86400) // 3600)


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------


def cmd_targets(args):
    path = targets_path(getattr(args, "config", None))
    store = load_targets(path)
    action = args.action
    if action == "list":
        targets = store.get("targets") or {}
        if not targets:
            print_line("还没有登记任何目标。用 targets add 添加，或用 discover 先找一找。")
            return EXIT_OK
        rows = []
        for name in sorted(targets):
            entry = targets[name] or {}
            mark = "*" if name == store.get("default") else ""
            rows.append([name + mark, entry.get("base") or "-", entry.get("note") or ""])
        print_table(rows, ["名称", "地址", "备注"])
        print_line("")
        print_line("配置文件：{0}".format(path))
        return EXIT_OK
    if action == "add":
        if not args.name or not args.base:
            raise ClientError("用法：targets add 名称 地址", EXIT_USAGE)
        entry = (store.get("targets") or {}).get(args.name, {})
        entry["base"] = normalize_base(args.base)
        if args.note:
            entry["note"] = args.note
        store.setdefault("targets", {})[args.name] = entry
        if args.make_default or not store.get("default"):
            store["default"] = args.name
        save_targets(path, store)
        print_line("已登记：{0} -> {1}".format(args.name, entry["base"]))
        return EXIT_OK
    if action == "use":
        if not args.name:
            raise ClientError("用法：targets use 名称", EXIT_USAGE)
        if args.name not in (store.get("targets") or {}):
            raise ClientError("目标不存在：{0}".format(args.name), EXIT_USAGE)
        store["default"] = args.name
        save_targets(path, store)
        print_line("默认目标已切换为：{0}".format(args.name))
        return EXIT_OK
    if action == "remove":
        if not args.name:
            raise ClientError("用法：targets remove 名称", EXIT_USAGE)
        targets = store.get("targets") or {}
        if args.name not in targets:
            raise ClientError("目标不存在：{0}".format(args.name), EXIT_USAGE)
        targets.pop(args.name)
        if store.get("default") == args.name:
            store["default"] = next(iter(targets), None)
        save_targets(path, store)
        print_line("已删除：{0}".format(args.name))
        return EXIT_OK
    if action == "show":
        target = resolve_target(args)
        print_line("名称：{0}".format(target.name))
        print_line("地址：{0}".format(target.base))
        print_line("备注：{0}".format(target.note or "-"))
        return EXIT_OK
    raise ClientError("未知操作：{0}".format(action), EXIT_USAGE)


def cmd_discover(args):
    port = args.port
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.4)
        targets = [args.broadcast]
        try:
            hostname = socket.gethostname()
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                address = info[4][0]
                if not address.startswith("127.") and address not in targets:
                    targets.append(address)
        except (OSError, RuntimeError):
            pass
        for address in targets:
            try:
                sock.sendto(DISCOVERY_MAGIC, (address, port))
            except OSError:
                continue
        deadline = time.time() + float(args.wait)
        while time.time() < deadline:
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                reply = json.loads(data.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if reply.get("service") != DISCOVERY_SERVICE:
                continue
            found[address[0]] = reply
    finally:
        sock.close()

    if not found:
        print_line("没有发现任何桥接器（UDP {0}）。".format(port))
        print_line("请确认：目标机服务已启动、两台机器在同一网段、目标机防火墙放行 UDP {0}。".format(port))
        print_line("也可以直接用 --base http://<目标 IP>:{0} 连接。".format(port))
        return EXIT_NETWORK if not args.json else EXIT_OK

    if args.json:
        dump_json(found)
        return EXIT_OK
    rows = []
    for address in sorted(found):
        reply = found[address]
        rows.append(
            [
                address,
                reply.get("http_port"),
                reply.get("name") or reply.get("hostname") or "-",
                reply.get("version") or "-",
                reply.get("os_family") or "-",
            ]
        )
    print_table(rows, ["IP", "端口", "名称", "版本", "包管理"])
    print_line("")
    print_line("登记其中一台：python bridge.py targets add <名字> http://<IP>:{0}".format(port))
    return EXIT_OK


def cmd_health(args):
    target = resolve_target(args)
    payload = request(target, "GET", "/health", timeout=args.timeout).body
    if args.json or not isinstance(payload, dict):
        dump_json(payload)
    else:
        print_line("服务：{0}".format(payload.get("name")))
        print_line("版本：{0}".format(payload.get("version")))
        print_line("主机：{0}".format(payload.get("hostname")))
        print_line("状态：{0}".format("正常" if payload.get("status") == "ok" else payload.get("status")))
        print_line("运行：{0}".format(human_uptime(payload.get("uptime_s"))))
    return EXIT_OK if isinstance(payload, dict) and payload.get("status") == "ok" else EXIT_REMOTE_FAILED


def cmd_info(args):
    target = resolve_target(args)
    payload = api(target, "GET", "/info", timeout=args.timeout)
    if args.json:
        dump_json(payload)
        return EXIT_OK
    print_line("名称：{0}".format(payload.get("name")))
    print_line("版本：{0}".format(payload.get("version")))
    print_line("主机：{0}  平台：{1}  Python {2}".format(payload.get("hostname"), payload.get("platform"), payload.get("python")))
    print_line("监听：{0}".format(payload.get("listen")))
    print_line("用户：{0}{1}".format(payload.get("user"), "（root）" if payload.get("is_root") else ""))
    print_line("运行：{0}".format(human_uptime(payload.get("uptime_s"))))
    features = payload.get("features") or {}
    enabled = [key for key, value in features.items() if value]
    print_line("能力：{0}".format("、".join(enabled) or "-"))
    limits = payload.get("limits") or {}
    print_line(
        "限制：默认超时 {0} 秒 / 最长 {1} 秒 / 输出 {2} 字节 / 并发 {3}".format(
            limits.get("default_timeout"), limits.get("max_timeout"),
            limits.get("max_output_bytes"), limits.get("max_concurrent_commands"),
        )
    )
    print_line("文件根目录：{0}".format("、".join(payload.get("fs_roots") or []) or "-"))
    return EXIT_OK


def cmd_probe(args):
    target = resolve_target(args)
    query = "/probe?level={0}".format("full" if args.level == "full" else "basic")
    if args.raw:
        query += "&raw=1"
    payload = api(target, "GET", query, timeout=args.timeout or 90)
    if args.json:
        dump_json(payload)
        return EXIT_OK
    system = payload.get("system") or {}
    os_info = system.get("os") or {}
    hardware = payload.get("hardware") or {}
    cpu = hardware.get("cpu") or {}
    memory = hardware.get("memory") or {}
    desktop = payload.get("desktop") or {}
    network = payload.get("network") or {}
    privileges = payload.get("privileges") or {}
    print_line("系统      {0}  [{1}]".format(os_info.get("pretty_name") or os_info.get("name") or "-", os_info.get("id") or "?"))
    print_line("家族      {0} · 包管理 {1} · 厂商 {2}".format(
        os_info.get("family_label") or "-", os_info.get("package_manager") or "-", os_info.get("vendor_label") or "-"))
    print_line("版本      {0} / 构建 {1} / Release {2}".format(
        os_info.get("version") or "-", os_info.get("build") or "-", os_info.get("release_id") or "-"))
    print_line("内核      {0} · {1} · {2} 位".format(system.get("kernel") or "-", system.get("arch") or "-", system.get("bits") or "?"))
    print_line("CPU       {0} · {1} 核".format(cpu.get("model") or "-", cpu.get("cores") or "?"))
    print_line("内存      {0}（已用 {1}%）".format(memory.get("total_human") or "-", memory.get("usage_percent") or "?"))
    for disk in (hardware.get("disks") or [])[:4]:
        print_line("磁盘      {0} {1} 已用 {2} ({3})".format(disk.get("mount"), disk.get("size"), disk.get("used"), disk.get("use_percent")))
    print_line("桌面      {0} · {1}{2}".format(desktop.get("de_label") or "-", desktop.get("session_type") or "-",
                                              " · 远程会话" if desktop.get("remote") else ""))
    for interface in (network.get("interfaces") or [])[:4]:
        if interface.get("name") == "lo":
            continue
        print_line("网络      {0} {1} {2}".format(interface.get("name"), interface.get("state") or "", " ".join(interface.get("addresses") or [])))
    print_line("网关      {0} · DNS {1}".format(network.get("default_gateway") or "-", "、".join(network.get("dns") or []) or "-"))
    print_line("用户      {0} (uid {1}) · sudo {2}".format(
        privileges.get("user") or "-", privileges.get("uid") or "?",
        "免密" if privileges.get("sudo_nopasswd") else ("需要密码" if privileges.get("sudo_present") else "不可用")))
    runtime = payload.get("runtime") or {}
    if runtime:
        print_line("运行时    " + " · ".join("{0} {1}".format(key, value) for key, value in sorted(runtime.items())))
    tools = payload.get("tools") or {}
    present = [name for name, value in tools.items() if value]
    if present:
        print_line("可用工具  " + " ".join(present[:28]) + (" …" if len(present) > 28 else ""))
    notes = payload.get("notes") or []
    if notes:
        print_line("")
        print_line("注意事项")
        for note in notes:
            print_line("  · " + note)
    if args.raw:
        print_line("")
        print_line("原始输出已包含在 --json 的 raw 字段中")
    return EXIT_OK


def cmd_cheatsheet(args):
    target = resolve_target(args)
    query = "/cheatsheet"
    if args.task:
        query += "?task=" + urllib.parse.quote(args.task)
    payload = api(target, "GET", query, timeout=args.timeout)
    if args.json:
        dump_json(payload)
        return EXIT_OK
    print_line("系统识别：{0} · {1} · {2}".format(
        payload.get("family_label") or "-", payload.get("vendor_label") or "-", payload.get("desktop_label") or "-"))
    print_line("")
    keyword = (args.filter or "").lower()
    shown = 0
    for task in payload.get("tasks") or []:
        haystack = (task.get("title") or "") + " " + " ".join(task.get("keywords") or [])
        if keyword and keyword not in haystack.lower():
            continue
        shown += 1
        print_line("■ {0}  [{1}]".format(task.get("title"), task.get("id")))
        for command in task.get("commands") or []:
            marker = "  " if command.get("available") else "× "
            line = "  {0}{1}".format(marker, command.get("cmd"))
            if not command.get("available"):
                line += "   （缺少：{0}）".format("、".join(command.get("missing") or []))
            elif command.get("note"):
                line += "   —— {0}".format(command.get("note"))
            if command.get("requires_root"):
                line += "   [需 root]"
            print_line(line)
        if task.get("placeholders"):
            print_line("    占位符：{0}".format("、".join("<{0}>".format(item) for item in task["placeholders"])))
        print_line("")
    if not shown:
        print_line("没有匹配的任务（用 --task <id> 或去掉 --filter）")
    notes = payload.get("notes") or []
    if notes:
        print_line("注意事项")
        for note in notes:
            print_line("  · " + note)
    return EXIT_OK


def cmd_exec(args):
    target = resolve_target(args)
    payload = {"command": args.command, "timeout": args.timeout}
    if args.cwd:
        payload["cwd"] = args.cwd
    if args.login:
        payload["login"] = True
    if args.stdin is not None:
        payload["stdin"] = sys.stdin.read() if args.stdin == "-" else args.stdin
    body = api(target, "POST", "/exec", payload, timeout=(args.timeout or 30) + 30)
    if args.json:
        dump_json(body)
    else:
        if body.get("stdout"):
            sys.stdout.write(body["stdout"])
            if not body["stdout"].endswith("\n"):
                sys.stdout.write("\n")
        if body.get("stderr"):
            sys.stderr.write(body["stderr"])
            if not body["stderr"].endswith("\n"):
                sys.stderr.write("\n")
        print_err(
            "[exit={0} {1}ms {2}{3}]".format(
                body.get("exit_code"), body.get("duration_ms", 0),
                body.get("stopped_reason") or "completed",
                " 输出已截断" if body.get("truncated") else "",
            )
        )
    exit_code = body.get("exit_code")
    if exit_code in (None, -1):
        return EXIT_REMOTE_FAILED
    return EXIT_OK if exit_code == 0 else EXIT_REMOTE_FAILED


def cmd_stream(args):
    target = resolve_target(args)
    url = target.base + "/stream?command=" + urllib.parse.quote(args.command)
    if args.timeout:
        url += "&timeout=" + str(args.timeout)
    headers = {"Accept": "text/event-stream", "User-Agent": "cnbridge-client/" + VERSION}
    req = urllib.request.Request(url, headers=headers)
    exit_code = None
    try:
        with urllib.request.urlopen(req, timeout=(args.timeout or 300) + 30) as response:
            buffer = b""
            read_chunk = getattr(response, "read1", None) or response.read
            for chunk in iter(lambda: read_chunk(4096), b""):
                buffer += chunk
                while b"\n\n" in buffer:
                    raw_event, buffer = buffer.split(b"\n\n", 1)
                    event, data = _parse_sse(raw_event.decode("utf-8", errors="replace"))
                    if event in ("stdout", "stderr"):
                        text = (data or {}).get("data", "") if isinstance(data, dict) else str(data)
                        stream = sys.stdout if event == "stdout" else sys.stderr
                        stream.write(text)
                        stream.flush()
                    elif event == "exit":
                        exit_code = (data or {}).get("exit_code")
                    elif event == "error":
                        print_err("[stream error] {0}".format(data))
                        if args.json:
                            dump_json(data)
                        return EXIT_REMOTE_FAILED
    except urllib.error.HTTPError as exc:
        raise ClientError("流式执行失败（HTTP {0}）：{1}".format(exc.code, exc.read().decode("utf-8", "replace")[:300]), EXIT_NETWORK)
    except urllib.error.URLError as exc:
        raise ClientError("连不上桥接器：{0}".format(exc.reason), EXIT_NETWORK)
    except KeyboardInterrupt:
        return 130
    if exit_code is None:
        print_err("[stream] 未收到退出码，连接可能中断")
        return EXIT_REMOTE_FAILED
    return EXIT_OK if exit_code == 0 else EXIT_REMOTE_FAILED


def _parse_sse(text):
    event, data = None, None
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            raw = line[len("data:"):].strip()
            try:
                data = json.loads(raw)
            except ValueError:
                data = raw
    return event, data


def cmd_batch(args):
    target = resolve_target(args)
    if args.file == "-":
        content = sys.stdin.read()
    else:
        try:
            with open(os.path.expanduser(args.file), "r", encoding="utf-8") as stream:
                content = stream.read()
        except OSError as exc:
            raise ClientError("读不到命令文件：{0}".format(exc), EXIT_USAGE)
    commands = []
    stripped = content.strip()
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except ValueError as exc:
            raise ClientError("命令文件不是合法 JSON：{0}".format(exc), EXIT_USAGE)
        for item in parsed:
            commands.append(item if isinstance(item, dict) else {"command": item})
    else:
        for line in stripped.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                commands.append({"command": line})
    if not commands:
        raise ClientError("没有可执行的命令", EXIT_USAGE)
    body = api(target, "POST", "/batch", {"commands": commands, "timeout": args.timeout}, timeout=args.timeout * len(commands) + 30)
    if args.json:
        dump_json(body)
    failed = 0
    for item in body.get("results") or []:
        if not item.get("ok"):
            failed += 1
            print_line("✗ {0}: {1}".format(item.get("name"), item.get("error", {}).get("message", "失败")))
            continue
        print_line("✓ {0} (exit={1})".format(item.get("name"), item.get("exit_code")))
        if item.get("stdout"):
            for line in item["stdout"].rstrip().splitlines():
                print_line("    " + line)
        if item.get("stderr"):
            for line in item["stderr"].rstrip().splitlines():
                print_err("    " + line)
    return EXIT_OK if failed == 0 else EXIT_REMOTE_FAILED


def cmd_session(args):
    target = resolve_target(args)
    action = args.action
    if action == "new":
        payload = {"cols": args.cols, "rows": args.rows}
        if args.shell:
            payload["shell"] = args.shell
        if args.cwd:
            payload["cwd"] = args.cwd
        if args.name:
            payload["name"] = args.name
        body = api(target, "POST", "/sessions", payload)
        if args.json:
            dump_json(body)
        else:
            print_line("已创建会话：{0} (pid {1}, {2})".format(body.get("id"), body.get("pid"), body.get("shell")))
            print_line("下一步：python bridge.py session run {0} \"ls -l\"".format(body.get("id")))
        return EXIT_OK
    if action == "list":
        body = api(target, "GET", "/sessions")
        if args.json:
            dump_json(body)
            return EXIT_OK
        if not body.get("sessions"):
            print_line("当前没有会话。")
            return EXIT_OK
        rows = []
        for item in body["sessions"]:
            rows.append([item.get("id"), item.get("pid"), "在线" if item.get("alive") else "已退出",
                         str(item.get("idle_seconds")) + "s", item.get("cursor"), item.get("name") or ""])
        print_table(rows, ["ID", "PID", "状态", "空闲", "游标", "名称"])
        return EXIT_OK
    if action == "read":
        query = "/sessions/{0}/read?max={1}".format(urllib.parse.quote(args.session_id), args.max)
        if args.cursor is not None:
            query += "&cursor=" + str(args.cursor)
        if args.wait:
            query += "&wait=" + str(args.wait)
        if args.raw:
            query += "&strip=0"
        body = api(target, "GET", query, timeout=args.wait + 30)
        if args.json:
            dump_json(body)
        else:
            sys.stdout.write(body.get("data") or "")
            sys.stdout.flush()
            print_err("[cursor={0} alive={1}{2}]".format(
                body.get("cursor"), body.get("alive"), " dropped={0}".format(body["dropped_bytes"]) if body.get("dropped_bytes") else ""))
        return EXIT_OK
    if action == "write":
        raw_data = args.data if args.data is not None else args.command
        if raw_data is None:
            raise ClientError("用法：session write <id> <数据>", EXIT_USAGE)
        data = raw_data.replace("\\n", "\n").replace("\\t", "\t")
        body = api(target, "POST", "/sessions/{0}/write".format(urllib.parse.quote(args.session_id)),
                   {"data": data, "enter": bool(args.enter)})
        if args.json:
            dump_json(body)
        else:
            print_line("已写入 {0} 字节，当前游标 {1}".format(body.get("bytes"), body.get("cursor")))
        return EXIT_OK
    if action == "interrupt":
        body = api(target, "POST", "/sessions/{0}/interrupt".format(urllib.parse.quote(args.session_id)), {})
        dump_json(body) if args.json else print_line("已发送 Ctrl+C")
        return EXIT_OK
    if action == "close":
        body = api(target, "DELETE", "/sessions/{0}".format(urllib.parse.quote(args.session_id)))
        dump_json(body) if args.json else print_line("已关闭会话 {0}".format(args.session_id))
        return EXIT_OK
    if action == "run":
        # 写命令 -> 等待 -> 读到静默为止，最贴合「像人一样敲一条命令」
        session_id = args.session_id
        api(target, "POST", "/sessions/{0}/write".format(urllib.parse.quote(session_id)),
            {"data": args.command + "\n"})
        deadline = time.time() + (args.timeout or 30)
        cursor = None
        collected = []
        idle_rounds = 0
        while time.time() < deadline:
            query = "/sessions/{0}/read?max=65536&wait=1".format(urllib.parse.quote(session_id))
            if cursor is not None:
                query += "&cursor=" + str(cursor)
            body = api(target, "GET", query, timeout=20)
            text = body.get("data") or ""
            cursor = body.get("cursor")
            if text:
                collected.append(text)
                idle_rounds = 0
            else:
                idle_rounds += 1
                if idle_rounds >= 2:
                    break
            if not body.get("alive", True):
                break
        output = "".join(collected)
        if args.json:
            dump_json({"ok": True, "id": session_id, "cursor": cursor, "output": output})
        else:
            sys.stdout.write(output)
            sys.stdout.flush()
        return EXIT_OK
    raise ClientError("未知会话操作：{0}".format(action), EXIT_USAGE)


def cmd_fs(args):
    target = resolve_target(args)
    action = args.action
    if action == "ls":
        body = api(target, "GET", "/fs/list?path=" + urllib.parse.quote(args.path or "~"))
        if args.json:
            dump_json(body)
            return EXIT_OK
        for entry in body.get("entries") or []:
            kind = {"dir": "d", "file": "-", "symlink": "l"}.get(entry.get("type"), "?")
            size = entry.get("size")
            print_line("{0} {1} {2:>10} {3} {4}".format(
                kind, entry.get("mode") or "-", size if size is not None else "-",
                entry.get("mtime") or "-", entry.get("name") + (" -> " + entry["target"] if entry.get("target") else "")))
        print_line("")
        print_line("{0} 个条目 · {1}".format(body.get("count"), body.get("path")))
        return EXIT_OK
    if action == "stat":
        body = api(target, "GET", "/fs/stat?path=" + urllib.parse.quote(args.path))
        dump_json(body) if args.json else print_table(
            [[key, value] for key, value in body.items() if key != "ok"], ["字段", "值"])
        return EXIT_OK
    if action == "cat":
        response = request(target, "GET", "/fs/get?path=" + urllib.parse.quote(args.path), raw=True)
        if response.status != 200:
            raise ClientError("读取失败（HTTP {0}）".format(response.status), EXIT_NETWORK)
        sys.stdout.write(response.body.decode("utf-8", "replace"))
        return EXIT_OK
    if action == "get":
        response = request(target, "GET", "/fs/get?path=" + urllib.parse.quote(args.path), raw=True)
        if response.status != 200:
            raise ClientError("下载失败（HTTP {0}）".format(response.status), EXIT_NETWORK)
        local = os.path.expanduser(args.local) if args.local else os.path.basename(args.path.rstrip("/"))
        with open(local, "wb") as stream:
            stream.write(response.body)
        print_line("已保存 {0}（{1} 字节）".format(local, len(response.body)))
        return EXIT_OK
    if action == "put":
        local = os.path.expanduser(args.path)
        if not os.path.isfile(local):
            raise ClientError("本地文件不存在：{0}".format(local), EXIT_USAGE)
        remote = args.local or ("~/上传/" + os.path.basename(local))
        with open(local, "rb") as stream:
            data = stream.read()
        body = _upload(target, remote, data, args.mode)
        dump_json(body) if args.json else print_line("已上传到 {0}（{1} 字节）".format(body.get("path"), body.get("bytes")))
        return EXIT_OK
    if action == "rm":
        payload = {"path": args.path, "recursive": bool(args.recursive)}
        body = api(target, "POST", "/fs/rm", payload)
        dump_json(body) if args.json else print_line("已删除：{0}".format(body.get("path")))
        return EXIT_OK
    if action == "mkdir":
        body = api(target, "POST", "/fs/mkdir", {"path": args.path, "parents": True})
        dump_json(body) if args.json else print_line("已创建：{0}".format(body.get("path")))
        return EXIT_OK
    raise ClientError("未知文件操作：{0}".format(action), EXIT_USAGE)


def _upload(target, remote, data, mode=None):
    query = "/fs/put?mkdir=1&path=" + urllib.parse.quote(remote)
    if mode:
        query += "&mode=" + urllib.parse.quote(str(mode))
    url = target.base + query
    headers = {"Content-Type": "application/octet-stream", "User-Agent": "cnbridge-client/" + VERSION}
    req = urllib.request.Request(url, data=data, headers=headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        raise ClientError("上传失败（HTTP {0}）：{1}".format(exc.code, text[:300]), EXIT_NETWORK)
    except urllib.error.URLError as exc:
        raise ClientError("上传失败：{0}".format(exc.reason), EXIT_NETWORK)


def cmd_raw(args):
    target = resolve_target(args)
    payload = None
    if args.body:
        try:
            payload = json.loads(args.body)
        except ValueError as exc:
            raise ClientError("--body 不是合法 JSON：{0}".format(exc), EXIT_USAGE)
    elif args.body_file:
        try:
            with open(os.path.expanduser(args.body_file), "r", encoding="utf-8") as stream:
                payload = json.load(stream)
        except (OSError, ValueError) as exc:
            raise ClientError("读取 --body-file 失败：{0}".format(exc), EXIT_USAGE)
    path = args.path
    if not path.startswith("/"):
        path = "/" + path
    body = api(target, args.method.upper(), path, payload, timeout=args.timeout)
    dump_json(body)
    return EXIT_OK


def cmd_selfcheck(args):
    """一次把「能不能用」验完：健康 -> 接口。"""
    target = resolve_target(args)
    steps = []

    def step(name, func):
        try:
            detail = func()
            steps.append((name, "✓", detail or ""))
            return True
        except ClientError as exc:
            steps.append((name, "✗", exc.message))
            return False

    def health():
        payload = request(target, "GET", "/health", timeout=10).body
        return "{0} v{1} · {2}".format(payload.get("name"), payload.get("version"), payload.get("hostname"))

    def info():
        payload = api(target, "GET", "/info", timeout=15)
        features = payload.get("features") or {}
        enabled = [key for key, value in features.items() if value]
        return "用户 {0}，能力：{1}".format(payload.get("user"), "、".join(enabled) or "-")

    ok = step("健康检查", health)
    if ok:
        step("接口检查", info)
    print_line("目标：{0}".format(target.describe()))
    print_line("")
    for name, mark, detail in steps:
        print_line("{0} {1}  {2}".format(mark, pad(name, 6), detail))
    if all(mark == "✓" for _, mark, _ in steps):
        print_line("")
        print_line("下一步：python bridge.py probe    # 摸清这台机器的系统、架构、桌面和可用工具")
        return EXIT_OK
    print_line("")
    print_line("先解决上面的 ✗ 再继续；排错见 references/troubleshooting.md")
    return EXIT_NETWORK


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------


def add_common_options(parser, suppress=False):
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument("--target", "-t", default=default, help="目标名（在 targets 里登记的名字）")
    parser.add_argument("--base", default=default, help="直接指定地址，如 http://192.168.1.20:8767")
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS if suppress else False,
                        help="以 JSON 输出（便于程序解析）")
    parser.add_argument("--timeout", type=int, default=default, help="请求超时秒数（默认 60）")
    parser.add_argument("--config", default=default, help="客户端目标配置文件路径")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    add_common_options(common, suppress=True)

    parser = argparse.ArgumentParser(
        prog="bridge.py",
        description="国产桌面 AI 桥接器 · 本机客户端 v{0}".format(VERSION),
        epilog=(
            "常用示例：\n"
            "  python bridge.py discover\n"
            "  python bridge.py targets add uos1 http://192.168.1.20:8767\n"
            "  python bridge.py selfcheck\n"
            "  python bridge.py probe\n"
            "  python bridge.py exec \"df -h\"\n"
            "  python bridge.py cheatsheet --task install\n"
            "  python bridge.py session new  # 然后 session run <id> \"sudo -i\"\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_common_options(parser)
    parser.add_argument("--version", action="version", version="bridge.py " + VERSION)
    sub = parser.add_subparsers(dest="subcommand")

    p_targets = sub.add_parser("targets", parents=[common], help="登记/查看目标机")
    p_targets.add_argument("action", choices=["list", "add", "use", "remove", "show"])
    p_targets.add_argument("name", nargs="?")
    p_targets.add_argument("base", nargs="?")
    p_targets.add_argument("--note", help="备注")
    p_targets.add_argument("--make-default", action="store_true", help="同时设为默认目标")
    p_targets.set_defaults(func=cmd_targets)

    p_discover = sub.add_parser("discover", parents=[common], help="局域网 UDP 广播发现桥接器")
    p_discover.add_argument("--port", type=int, default=DEFAULT_PORT, help="发现端口（默认 8767）")
    p_discover.add_argument("--wait", type=float, default=3.0, help="等待应答秒数")
    p_discover.add_argument("--broadcast", default="255.255.255.255", help="广播地址")
    p_discover.set_defaults(func=cmd_discover)

    p_health = sub.add_parser("health", parents=[common], help="健康检查")
    p_health.set_defaults(func=cmd_health)

    p_info = sub.add_parser("info", parents=[common], help="服务信息与限制")
    p_info.set_defaults(func=cmd_info)

    p_probe = sub.add_parser("probe", parents=[common], help="探测系统环境")
    p_probe.add_argument("--level", choices=["basic", "full"], default="basic")
    p_probe.add_argument("--raw", action="store_true", help="附带原始命令输出（体积较大）")
    p_probe.set_defaults(func=cmd_probe)

    p_cheat = sub.add_parser("cheatsheet", parents=[common], help="按本机实际情况给出命令清单")
    p_cheat.add_argument("--task", help="只看某个任务，例如 install")
    p_cheat.add_argument("--filter", help="按关键词过滤任务")
    p_cheat.set_defaults(func=cmd_cheatsheet)

    p_exec = sub.add_parser("exec", parents=[common], help="执行一条命令")
    p_exec.add_argument("command", help="要执行的命令（支持管道、重定向）")
    p_exec.add_argument("--cwd", help="工作目录，默认用户主目录")
    p_exec.add_argument("--login", action="store_true", help="用登录 shell（bash -lc）执行")
    p_exec.add_argument("--stdin", help="给命令的标准输入，- 表示从本机 stdin 读")
    p_exec.set_defaults(func=cmd_exec)

    p_stream = sub.add_parser("stream", parents=[common], help="流式执行（SSE）")
    p_stream.add_argument("command")
    p_stream.set_defaults(func=cmd_stream)

    p_batch = sub.add_parser("batch", parents=[common], help="批量执行（文件里一行一条，或 JSON 数组）")
    p_batch.add_argument("file", help="命令文件，- 表示 stdin")
    p_batch.set_defaults(func=cmd_batch)

    p_session = sub.add_parser("session", parents=[common], help="持久交互会话（sudo/TUI 用这个）")
    p_session.add_argument("action", choices=["new", "list", "read", "write", "run", "interrupt", "close"])
    p_session.add_argument("session_id", nargs="?")
    p_session.add_argument("command", nargs="?", help="run 时执行的命令")
    p_session.add_argument("data", nargs="?", help="write 时发送的数据，支持 \\n")
    p_session.add_argument("--shell", help="new 时指定 shell")
    p_session.add_argument("--cwd", help="new 时指定工作目录")
    p_session.add_argument("--cols", type=int, default=120)
    p_session.add_argument("--rows", type=int, default=32)
    p_session.add_argument("--name", help="new 时给会话起个名字")
    p_session.add_argument("--cursor", type=int, help="read 的起始游标（默认只读新输出）")
    p_session.add_argument("--max", type=int, default=65536, help="read 单次最多字节数")
    p_session.add_argument("--wait", type=int, default=0, help="read 长轮询等待秒数")
    p_session.add_argument("--raw", action="store_true", help="read 时保留终端控制符")
    p_session.add_argument("--enter", action="store_true", help="write 时自动补回车")
    p_session.set_defaults(func=cmd_session)

    p_fs = sub.add_parser("fs", parents=[common], help="文件操作")
    p_fs.add_argument("action", choices=["ls", "stat", "cat", "get", "put", "rm", "mkdir"])
    p_fs.add_argument("path", nargs="?", help="远端路径；put 时是本地文件路径")
    p_fs.add_argument("local", nargs="?", help="get 时的本地路径；put 时的远端路径")
    p_fs.add_argument("--mode", help="put 时的权限，八进制，如 644")
    p_fs.add_argument("--recursive", action="store_true", help="rm 时递归删除目录")
    p_fs.set_defaults(func=cmd_fs)

    p_raw = sub.add_parser("raw", parents=[common], help="直接调用任意接口（调试用）")
    p_raw.add_argument("method", choices=["GET", "POST", "PUT", "DELETE", "get", "post", "put", "delete"])
    p_raw.add_argument("path")
    p_raw.add_argument("--body", help="JSON 请求体")
    p_raw.add_argument("--body-file", help="从文件读 JSON 请求体")
    p_raw.set_defaults(func=cmd_raw)

    p_check = sub.add_parser("selfcheck", parents=[common], help="一次性验证连通性")
    p_check.set_defaults(func=cmd_selfcheck)

    return parser


def main(argv=None):
    ensure_utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "subcommand", None):
        parser.print_help()
        return EXIT_OK
    try:
        return args.func(args)
    except ClientError as exc:
        print_err("错误：" + exc.message)
        if exc.hint:
            print_err("提示：" + exc.hint)
        return exc.code
    except KeyboardInterrupt:
        print_err("")
        return 130
    except BrokenPipeError:
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
