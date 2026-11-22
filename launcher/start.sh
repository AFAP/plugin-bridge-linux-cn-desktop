#!/bin/sh
# 国产桌面 AI 桥接器 · 前台启动（双击桌面图标走的就是这里）
#
#   sh start.sh                 启动服务，窗口里实时显示收到的请求
#   sh start.sh --port 8768     换端口
#   sh start.sh --help          查看全部参数
#
# 这是一个前台窗口程序：关闭窗口或按 Ctrl+C 即停止服务，没有后台模式。

set -u
DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$DIR" || exit 1

# shellcheck source=/dev/null
. "$DIR/_find_python.sh"

warn_no_terminal

PY=$(find_python) || PY=""
if [ -z "$PY" ]; then
    echo "════════════════════════════════════════════════════════"
    echo " 启动失败：没有找到 Python 3.6 或更高版本"
    echo "════════════════════════════════════════════════════════"
    echo "请先安装 Python（系统自带的通常够用）："
    echo "  Debian 系（UOS / 麒麟桌面）: sudo apt install -y python3"
    echo "  RPM 系（麒麟服务器 / 中标麒麟）: sudo dnf install -y python3"
    echo "安装后重新运行本脚本。"
    pause_on_error 127
    exit 127
fi

"$PY" "$DIR/bridge_server.py" "$@"
code=$?
pause_on_error "$code"
exit "$code"
