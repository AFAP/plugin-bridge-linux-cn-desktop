#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""国产桌面 AI 桥接器 —— 目标机入口（**前台窗口程序**）。

在一台「不知道是什么系统」的国产桌面（UOS / 银河麒麟 / 中标麒麟 / openKylin …）
上双击或执行本文件，它会在 ``0.0.0.0:8767`` 起一个 HTTP 服务，把
「执行命令 / 交互终端 / 文件传输 / 环境探测 / 系统速查」暴露成 REST API。

设计上刻意**只做前台**：

* 没有后台模式、没有开机自启、没有守护进程；
* 窗口里实时打印每一个收到的请求、命令正文和执行结果；
* 关闭窗口（或 Ctrl+C）= 服务停止，不会留下"忘了关"的监听端口；
* 不做鉴权，默认不限制来源 IP；请只在可信网络使用，用完就关窗口——临时调试工具，不作为生产服务。

常用命令：

    python3 bridge_server.py                 # 启动（双击图标走的就是这个）
    python3 bridge_server.py --status        # 看运行状态、访问地址
    python3 bridge_server.py --port 8768     # 换端口
    python3 bridge_server.py --print-config  # 打印当前配置

零依赖：只用 Python 标准库，最低支持 Python 3.6。
"""

import argparse
import errno
import json
import os
import signal
import socket
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

MIN_PYTHON = (3, 6)


def _check_python():
    if sys.version_info < MIN_PYTHON:
        sys.stderr.write(
            "需要 Python {0}.{1} 或更高版本，当前是 {2}\n".format(
                MIN_PYTHON[0], MIN_PYTHON[1], ".".join(str(part) for part in sys.version_info[:3])
            )
        )
        return False
    return True


if not _check_python():  # pragma: no cover - 极老环境
    sys.exit(1)

from bridge import __version__  # noqa: E402
from bridge import console  # noqa: E402
from bridge.config import Config  # noqa: E402
from bridge.errors import ApiError  # noqa: E402
from bridge.server import BridgeApp  # noqa: E402
from bridge.util import atomic_write_json, format_host_port, read_json_file  # noqa: E402

APP_TITLE = "国产桌面 AI 桥接器"
SERVICE_NAME = "cn-desktop-bridge"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_RUNNING = 3


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(
        prog="bridge_server.py",
        description="{0}（目标机服务端，前台窗口程序）v{1}".format(APP_TITLE, __version__),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 bridge_server.py                 启动服务，窗口里实时显示请求\n"
            "  python3 bridge_server.py --port 8768     换端口\n"
            "  python3 bridge_server.py --allow-clients 192.168.1.0/24  只允许指定来源\n"
            "  python3 bridge_server.py --status        查看当前是否在运行\n"
            "  python3 bridge_server.py --print-config  打印配置\n"
            "\n"
            "停止服务：在窗口里按 Ctrl+C，或直接关闭窗口。\n"
        ),
    )
    parser.add_argument("--config", metavar="PATH", help="配置文件路径（默认 ~/.config/cn-desktop-bridge/config.json）")
    parser.add_argument("--host", metavar="HOST", help="监听地址（默认 0.0.0.0，即局域网可访问）")
    parser.add_argument("--port", metavar="PORT", type=int, help="监听端口（默认 8767）")
    parser.add_argument("--name", metavar="NAME", help="服务名（默认取主机名）")
    parser.add_argument("--print-config", action="store_true", help="打印当前配置后退出")
    parser.add_argument("--status", action="store_true", help="查看运行状态")
    parser.add_argument(
        "--allow-public",
        action="store_true",
        help="兼容旧配置：当 allowed_clients 为空时允许公网来源（默认已不限制来源）",
    )
    parser.add_argument(
        "--allow-clients",
        metavar="LIST",
        help="只允许这些来源，逗号分隔的 IP/CIDR，覆盖配置 allowed_clients；例如 192.168.1.0/24,10.0.0.5",
    )
    parser.add_argument(
        "--allow-any",
        action="store_true",
        help="显式取消来源限制（覆盖配置里的 allowed_clients；默认已不限制）",
    )
    parser.add_argument("--no-discovery", action="store_true", help="关闭局域网 UDP 广播发现")
    parser.add_argument("--no-dashboard", action="store_true", help="关闭浏览器仪表盘")
    parser.add_argument("--no-fs", action="store_true", help="关闭文件读写接口")
    parser.add_argument("--no-sessions", action="store_true", help="关闭 PTY 会话接口")
    parser.add_argument("--log-level", metavar="LEVEL", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="日志级别")
    parser.add_argument("--no-color", action="store_true", help="窗口里不输出颜色")
    parser.add_argument("--quiet", action="store_true", help="不打印请求流水（只保留启动信息）")
    parser.add_argument("--version", action="store_true", help="打印版本号后退出")
    return parser


def config_overrides(args):
    overrides = {}
    if args.host:
        overrides["bind_host"] = args.host
    if args.port:
        overrides["port"] = args.port
    if args.name:
        overrides["name"] = args.name
    if args.log_level:
        overrides["log_level"] = args.log_level
    if args.no_discovery:
        overrides["discovery_enabled"] = False
    if args.no_dashboard:
        overrides["dashboard_enabled"] = False
    if args.no_fs:
        overrides["fs_enabled"] = False
    if args.no_sessions:
        overrides["sessions_enabled"] = False
    if args.quiet:
        overrides["console_requests"] = False
        overrides["console_commands"] = False
    if args.allow_public:
        overrides["allow_public"] = True
    if args.allow_clients:
        rules = [item.strip() for item in str(args.allow_clients).split(",") if item.strip()]
        if rules:
            overrides["allowed_clients"] = rules
    if args.allow_any:
        overrides["allowed_clients"] = ["*"]
    return overrides


# ---------------------------------------------------------------------------
# 运行态文件
# ---------------------------------------------------------------------------


def write_runtime(config, host, port, urls):
    payload = {
        "service": SERVICE_NAME,
        "version": __version__,
        "name": config.display_name,
        "pid": os.getpid(),
        "host": host,
        "port": port,
        "urls": urls,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "config_path": config.path,
        "log_path": config.log_path,
        "python": "{0}.{1}.{2}".format(*sys.version_info[:3]),
    }
    try:
        atomic_write_json(config.runtime_path, payload, mode=0o600)
    except OSError as exc:
        console.console_error("写入运行状态失败：{0}".format(exc))
    try:
        with open(config.pid_path, "w", encoding="utf-8") as stream:
            stream.write(str(os.getpid()))
    except OSError:
        pass
    return payload


def clear_runtime(config):
    for path in (config.runtime_path, config.pid_path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def read_pid(config):
    try:
        with open(config.pid_path, "r", encoding="utf-8") as stream:
            return int(stream.read().strip())
    except (OSError, ValueError):
        pass
    payload = read_json_file(config.runtime_path, default=None)
    if isinstance(payload, dict) and payload.get("pid"):
        try:
            return int(payload["pid"])
        except (TypeError, ValueError):
            return None
    return None


def pid_alive(pid):
    if not pid:
        return False
    if os.name == "posix":
        try:
            os.kill(pid, 0)
            return True
        except OSError as exc:
            return exc.errno == errno.EPERM
        except (OverflowError, ValueError):
            return False
    # Windows 上 os.kill(pid, 0) 不可靠（会直接抛 SystemError），改用 Win32 API
    try:  # pragma: no cover - 仅 Windows 开发环境
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        try:
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 连接信息
# ---------------------------------------------------------------------------


def desktop_directory():
    """尽量找到桌面目录（UOS/Kylin 是「桌面」，老版本是 Desktop）。"""
    try:
        output = subprocess_check_output(["xdg-user-dir", "DESKTOP"], timeout=2)
        if output and os.path.isdir(output):
            return output
    except (OSError, ValueError):
        pass
    for candidate in ("~/桌面", "~/Desktop"):
        path = os.path.expanduser(candidate)
        if os.path.isdir(path):
            return path
    return None


def subprocess_check_output(argv, timeout=2):
    import subprocess

    output = subprocess.check_output(argv, stderr=subprocess.DEVNULL, timeout=timeout)
    return output.decode("utf-8", "replace").strip()


def write_connection_info(config, urls):
    """把地址和用法写成一份文本，方便复制到本机。"""
    directory = desktop_directory() if os.name == "posix" else None
    directory = directory or config.config_dir
    path = os.path.join(directory, "桥接器连接信息.txt")
    target = urls[0] if urls else "http://<目标机IP>:{0}".format(config.port)
    lines = [
        "{0} v{1}".format(APP_TITLE, __version__),
        "生成时间：{0}".format(time.strftime("%Y-%m-%d %H:%M:%S")),
        "",
        "服务名：{0}".format(config.display_name),
        "主机名：{0}".format(socket.gethostname()),
        "",
        "访问地址（在本机 AI/浏览器里用）：",
    ]
    if urls:
        lines.extend(["  " + url for url in urls])
    lines.append("  本机调试：http://127.0.0.1:{0}".format(config.port))
    lines.append("")
    lines.append("来源限制：{0}".format(describe_access(config)))
    lines.append("注意：本服务不校验令牌；窗口关闭即停止。")
    lines.append("")
    lines.append("本机快速验证：")
    lines.append("  curl {0}/health".format(target))
    lines.append("  curl -X POST {0}/exec -H \"Content-Type: application/json\" -d '{{\"command\":\"uname -a\"}}'".format(target))
    lines.append("")
    lines.append("在本机 AI（DeepSeek Harness 技能）里登记：")
    lines.append("  python bridge.py targets add <给这台机器起的名字> {0}".format(target))
    lines.append("  python bridge.py probe --target <名字>")
    try:
        with open(path, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path
    except OSError:
        return None


def resolve_urls(config, host, port):
    from bridge.util import usable_lan_ipv4_list

    urls = []
    if host in ("0.0.0.0", "", "::", "[::]"):
        for address in usable_lan_ipv4_list():
            urls.append("http://{0}".format(format_host_port(address, port)))
        if not urls:
            urls.append("http://{0}".format(format_host_port("127.0.0.1", port)))
    elif host in ("127.0.0.1", "localhost", "::1"):
        urls.append("http://{0}".format(format_host_port("127.0.0.1", port)))
    else:
        urls.append("http://{0}".format(format_host_port(host, port)))
    return urls


# ---------------------------------------------------------------------------
# 启动信息 / 状态
# ---------------------------------------------------------------------------


def describe_access(config):
    """把来源限制翻译成一句人话，显示在启动窗口里。"""
    rules = list(config.allowed_clients or [])
    wildcards = ("*", "0.0.0.0/0", "::/0")
    if any(str(rule).strip() in wildcards for rule in rules):
        return "不限制（允许任意 IP；无鉴权，请只在可信网络使用）"
    if rules:
        return "白名单：{0}".format("、".join(rules))
    if config.allow_public:
        return "内网 + 公网（allow_public=true）"
    return "仅内网（10/8、172.16/12、192.168/16、本机）"


def print_banner(config, urls, host, port, color=True, info_path=None):
    lines = [
        ("名称", config.display_name),
        ("版本", "v{0}".format(__version__)),
        ("监听", "http://{0}  （局域网可访问）".format(format_host_port(host, port))),
    ]
    if urls:
        lines.append(("局域网地址", urls[0]))
        for extra in urls[1:3]:
            lines.append(("", extra))
    lines.extend(
        [
            ("来源限制", describe_access(config)),
            ("鉴权", "无"),
            ("配置文件", config.path),
            ("日志", config.log_path),
            ("审计", config.audit_path),
        ]
    )
    footer = [
        "窗口里会实时打印每个请求、命令正文和执行结果",
        "关闭窗口或按 Ctrl+C 即停止服务（没有后台模式）",
    ]
    if info_path:
        footer.append("连接信息已写入：{0}".format(info_path))
    console.banner("{0} v{1}".format(APP_TITLE, __version__), lines, color=color, footer=footer)


def cmd_status(args):
    config = Config.load(args.config, overrides=config_overrides(args))
    pid = read_pid(config)
    runtime = read_json_file(config.runtime_path, default=None) or {}
    if not pid_alive(pid):
        console.console("{0}：未在运行".format(APP_TITLE))
        if os.path.exists(config.runtime_path) or os.path.exists(config.pid_path):
            console.console("（已清理上次异常退出留下的状态文件）")
            clear_runtime(config)
        return EXIT_NOT_RUNNING
    if not _looks_like_ours(pid, config, runtime):
        console.console("{0}：未在运行".format(APP_TITLE))
        console.console("（状态文件里的 PID {0} 已被其它进程占用，已清理，未动该进程）".format(pid))
        clear_runtime(config)
        return EXIT_NOT_RUNNING
    port = runtime.get("port") or config.port
    urls = runtime.get("urls") or resolve_urls(config, "0.0.0.0", port)
    health = _probe_health(port)
    console.console("{0}：正在运行".format(APP_TITLE))
    console.console("  PID      {0}".format(pid))
    console.console("  监听     http://{0}:{1}".format(runtime.get("host") or "0.0.0.0", port))
    console.console("  地址     {0}".format(urls[0] if urls else "-"))
    console.console("  启动于   {0}".format(runtime.get("started_at") or "-"))
    console.console("  健康检查 {0}".format(health))
    console.console("  停止方法 到运行服务的窗口按 Ctrl+C")
    return EXIT_OK


def _looks_like_ours(pid, config, runtime):
    """确认 PID 真的还是我们的桥接器，避免 PID 复用后误判。"""
    port = (runtime or {}).get("port") or config.port
    try:
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", int(port), timeout=2)
        connection.request("GET", "/health")
        response = connection.getresponse()
        body = json.loads(response.read().decode("utf-8", "replace") or "{}")
        connection.close()
        if body.get("service") == SERVICE_NAME:
            return True
    except Exception:  # noqa: BLE001 - 服务没起来就接着看命令行
        pass
    if os.name == "posix":
        try:
            with open("/proc/{0}/cmdline".format(pid), "rb") as stream:
                cmdline = stream.read().decode("utf-8", "replace")
            return "bridge_server.py" in cmdline
        except OSError:
            return False
    return False


def _probe_health(port, timeout=2.0):
    try:
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
        connection.request("GET", "/health")
        response = connection.getresponse()
        body = response.read().decode("utf-8", "replace")
        connection.close()
        if response.status == 200:
            payload = json.loads(body)
            return "HTTP 200 · {0} v{1} · 已运行 {2} 秒".format(
                payload.get("name"), payload.get("version"), int(payload.get("uptime_s") or 0)
            )
        return "HTTP {0}".format(response.status)
    except Exception as exc:  # noqa: BLE001
        return "不可达（{0}）".format(exc)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def run_server(args, config):
    config.init_dirs()
    console.Logger.setup(level=config.log_level, log_file=config.log_path)
    logger = console.get_logger("main")
    for warning in config.warnings:
        logger.warning(warning)

    if config.allow_public:
        logger.warning("allow_public=true：非内网地址也能访问，且没有鉴权，请确认这是你要的")

    app = BridgeApp(config, logger)
    try:
        app.start()
    except ApiError as exc:
        logger.error("%s", exc.message)
        if exc.hint:
            logger.error("提示：%s", exc.hint)
        raise

    urls = resolve_urls(config, app.listen_host, app.listen_port)
    write_runtime(config, app.listen_host, app.listen_port, urls)
    info_path = write_connection_info(config, urls)
    console.console("")
    print_banner(config, urls, app.listen_host, app.listen_port, color=False if args.no_color else None, info_path=info_path)
    console.console("")
    console.console("  等待请求…（每个请求会实时打印在这里）")
    console.console("")
    logger.info("%s v%s 已启动，监听 %s:%s", APP_TITLE, __version__, app.listen_host, app.listen_port)

    finish = threading.Event()

    def _shutdown():
        try:
            app.stop()
        except Exception:  # noqa: BLE001
            logger.exception("停止服务时出错")
        finally:
            clear_runtime(config)
            finish.set()

    def _handle_signal(signum, _frame):
        if finish.is_set():
            return
        console.console("")
        console.console("收到信号 {0}，正在停止…".format(signum))
        thread = threading.Thread(target=_shutdown, name="shutdown")
        thread.daemon = False
        thread.start()

    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        signal_obj = getattr(signal, name, None)
        if signal_obj is not None:
            try:
                signal.signal(signal_obj, _handle_signal)
            except (ValueError, OSError):  # pragma: no cover - 不支持的平台
                pass

    try:
        while not finish.wait(0.3):
            pass
    except KeyboardInterrupt:
        _shutdown()

    clear_runtime(config)
    console.console("已停止。")
    logger.info("%s 已停止", APP_TITLE)
    return EXIT_OK


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        console.console("{0} v{1}".format(APP_TITLE, __version__))
        return EXIT_OK

    try:
        if args.status:
            return cmd_status(args)

        config = Config.load(args.config, overrides=config_overrides(args))

        if args.print_config:
            payload = config.to_dict()
            payload["name_resolved"] = config.display_name
            console.console(json.dumps(payload, ensure_ascii=False, indent=2))
            return EXIT_OK

        return run_server(args, config)
    except KeyboardInterrupt:
        console.console("")
        console.console("已中断。")
        return EXIT_OK
    except ApiError as exc:
        console.console_error("启动失败：{0}".format(exc.message))
        if exc.hint:
            console.console_error("提示：{0}".format(exc.hint))
        _pause_if_interactive(args)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - 双击启动时用户需要看到原因
        console.console_error("启动失败：{0}".format(exc))
        import traceback

        traceback.print_exc()
        _pause_if_interactive(args)
        return EXIT_ERROR


def _pause_if_interactive(args):
    """双击启动时窗口会秒关，这里等一下让用户看清错误。"""
    if not sys.stdin or not getattr(sys.stdin, "isatty", lambda: False)():
        return
    for flag in ("status", "print_config", "version"):
        if getattr(args, flag, False):
            return
    try:
        sys.stderr.write("\n按回车键关闭窗口…")
        sys.stderr.flush()
        sys.stdin.readline()
    except (OSError, KeyboardInterrupt, EOFError):
        pass


if __name__ == "__main__":
    sys.exit(main())
