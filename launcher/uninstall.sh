#!/bin/sh
# 国产桌面 AI 桥接器 · 卸载桌面集成
#
#   sh uninstall.sh            移除桌面图标/菜单项（保留配置和日志）
#   sh uninstall.sh --purge    连同 ~/.config/cn-desktop-bridge 一起删除
#
# 程序目录本身不会被删，确认不用了自己删掉即可。
# 服务是前台窗口程序，卸载前请先在运行它的窗口里按 Ctrl+C 停止。

set -u
DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
APP_ID="cn-desktop-bridge"
PURGE=0

for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        -h|--help)
            sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) echo "未知参数：$arg" >&2; exit 1 ;;
    esac
done

# 1. 删桌面集成文件
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTO_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DESKTOP_DIR=""
if command -v xdg-user-dir >/dev/null 2>&1; then
    DESKTOP_DIR=$(xdg-user-dir DESKTOP 2>/dev/null || true)
fi
if [ -z "$DESKTOP_DIR" ] || [ ! -d "$DESKTOP_DIR" ]; then
    for candidate in "$HOME/桌面" "$HOME/Desktop"; do
        if [ -d "$candidate" ]; then DESKTOP_DIR="$candidate"; break; fi
    done
fi

removed=0
for target in "$APPS_DIR/$APP_ID.desktop" "$AUTO_DIR/$APP_ID.desktop" "${DESKTOP_DIR:-/nonexistent}/$APP_ID.desktop"; do
    if [ -f "$target" ]; then
        rm -f "$target" && echo "已删除：$target" && removed=$((removed + 1))
    fi
done

if [ "$removed" -eq 0 ]; then
    echo "没有找到已安装的桌面入口（可能本来就没装）。"
fi

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" 2>/dev/null || true
fi

# 2. 可选：清配置（含审计日志）
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/cn-desktop-bridge"
if [ "$PURGE" = 1 ]; then
    if [ -d "$CONFIG_DIR" ]; then
        rm -rf "$CONFIG_DIR"
        echo "已删除配置与日志：$CONFIG_DIR"
    fi
else
    echo "配置与日志保留在：$CONFIG_DIR（加 --purge 可一并删除）"
fi

echo "完成。程序目录仍在：$DIR"
