#!/bin/sh
# 国产桌面 AI 桥接器 · 公共函数（被 start.sh / install.sh 引用，不单独执行）

# 判断给定路径是不是可用的 Python 3.6+
cn_python_ok() {
    [ -n "${1:-}" ] || return 1
    [ -x "$1" ] || return 1
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1
}

# 找到可用的 Python 3.6+，输出解释器的绝对路径；找不到时返回 1。
#
# 查找顺序：
#   1) 环境变量 CN_BRIDGE_PYTHON（install.sh 会写进桌面图标，用来避开 PATH 差异）
#   2) PATH 里的 python3.x / python3 / python
#   3) 常见安装目录：桌面图标启动的进程不读 ~/.bashrc，PATH 往往比终端里短
#   4) /opt 下的自带安装、conda / anaconda、pyenv 安装
find_python() {
    if [ -n "${CN_BRIDGE_PYTHON:-}" ]; then
        if cn_python_ok "$CN_BRIDGE_PYTHON"; then
            printf '%s\n' "$CN_BRIDGE_PYTHON"
            return 0
        fi
        printf '提示：CN_BRIDGE_PYTHON=%s 不可用（不存在、无执行权限或低于 Python 3.6），继续自动查找。\n' \
            "$CN_BRIDGE_PYTHON" >&2
    fi

    for candidate in python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3.7 python3.6 python3 python; do
        resolved=$(command -v "$candidate" 2>/dev/null) || continue
        if cn_python_ok "$resolved"; then
            printf '%s\n' "$resolved"
            return 0
        fi
    done

    for directory in /usr/local/bin /usr/bin /bin "${HOME:-/root}/.local/bin"; do
        for name in python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3.7 python3.6 python3; do
            if cn_python_ok "$directory/$name"; then
                printf '%s\n' "$directory/$name"
                return 0
            fi
        done
    done

    for path in \
        /opt/python3*/bin/python3 /opt/python*/bin/python3 /usr/local/python3*/bin/python3 \
        /opt/conda/bin/python3 /opt/anaconda3/bin/python3 /opt/miniconda3/bin/python3 \
        "${HOME:-/root}"/anaconda3/bin/python3 "${HOME:-/root}"/miniconda3/bin/python3 \
        "${HOME:-/root}"/miniforge3/bin/python3 "${HOME:-/root}"/mambaforge/bin/python3 \
        "${HOME:-/root}"/.pyenv/versions/*/bin/python3; do
        if cn_python_ok "$path"; then
            printf '%s\n' "$path"
            return 0
        fi
    done

    return 1
}

# 找不到解释器时，把「实际看到了什么」打印出来，方便定位 PATH / 版本问题
report_python_candidates() {
    printf '  当前 PATH=%s\n' "${PATH:-}"
    for candidate in python3 python; do
        resolved=$(command -v "$candidate" 2>/dev/null) || continue
        printf '  %s -> %s（%s）\n' "$candidate" "$resolved" "$("$resolved" -V 2>&1)"
    done
    for path in \
        /usr/local/bin/python3 /usr/local/bin/python3.* /usr/bin/python3 /usr/bin/python3.* \
        /opt/conda/bin/python3 /opt/anaconda3/bin/python3 /opt/miniconda3/bin/python3 \
        "${HOME:-/root}"/anaconda3/bin/python3 "${HOME:-/root}"/miniconda3/bin/python3 \
        "${HOME:-/root}"/miniforge3/bin/python3 "${HOME:-/root}"/mambaforge/bin/python3; do
        [ -x "$path" ] || continue
        printf '  %s（%s）\n' "$path" "$("$path" -V 2>&1)"
    done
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
