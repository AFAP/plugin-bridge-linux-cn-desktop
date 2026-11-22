#!/bin/sh
# 国产桌面 AI 桥接器 · 公共函数（被 start.sh / stop.sh 引用，不单独执行）

# 找到可用的 Python 3.6+，输出解释器路径；找不到时输出空。
find_python() {
    for candidate in python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3.7 python3.6 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1; then
            if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then
                command -v "$candidate"
                return 0
            fi
        fi
    done
    return 1
}

# 没有终端可用时的提示（双击 .sh 但文件管理器没开终端的情况）
warn_no_terminal() {
    if [ ! -t 1 ]; then
        echo "提示：当前没有可交互的终端，输出不会显示。"
        echo "      建议双击桌面上的「国产桌面 AI 桥接器」图标，或在终端里执行：sh $0"
    fi
}

# 出错时停一下，让双击启动的用户能看清原因
pause_on_error() {
    code="$1"
    shift
    if [ "$code" -ne 0 ] && [ -t 0 ] && [ "${CN_BRIDGE_NO_PAUSE:-0}" != "1" ]; then
        printf '\n程序异常退出（退出码 %s）。按回车键关闭窗口…' "$code"
        read -r _answer 2>/dev/null || true
    fi
}
