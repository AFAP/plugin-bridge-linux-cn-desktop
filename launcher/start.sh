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
    report_python_candidates
    echo ""
    echo "已检查：PATH 里的 python3.x / python3 / python，以及 /usr/local/bin、"
    echo "        /usr/bin、~/.local/bin、/opt/python*/bin、conda/anaconda、~/.pyenv/versions/*/bin"
    echo ""
    echo "三种处理办法（任选其一）："
    echo "  1) 直接用解释器的绝对路径启动（最省事，立刻可用）："
    echo "       CN_BRIDGE_PYTHON=/usr/bin/python3 sh start.sh"
    echo "  2) 装上系统 Python 3，再重新运行本脚本："
    echo "  Debian 系（UOS / 麒麟桌面）: sudo apt install -y python3"
    echo "  RPM 系（麒麟服务器 / 中标麒麟）: sudo dnf install -y python3"
    echo "  3) 如果 python3 只在 ~/.bashrc 的 PATH 里（如 ~/anaconda3/bin、/opt 下自编译）："
    echo "     桌面图标读不到 ~/.bashrc，重新执行一次 sh install.sh，"
    echo "     它会把找到的解释器绝对路径写进桌面图标。"
    pause_on_error 127
    exit 127
fi

# 不同来源的 python3 版本和预装库差别很大，先把实际使用的解释器打出来
printf '使用解释器：%s（%s）\n' "$PY" "$("$PY" -V 2>&1)"

"$PY" "$DIR/bridge_server.py" "$@"
code=$?
pause_on_error "$code"
exit "$code"
