#!/bin/sh
# 国产桌面 AI 桥接器 · 安装桌面图标
#
# 用法：
#   sh install.sh        安装桌面图标 + 应用菜单项
#   sh install.sh --help
#
# 不改系统目录、不需要 root：全部装在当前用户目录下。
# 本服务只提供前台窗口模式，不设置开机自启。

set -u
DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
APP_ID="cn-desktop-bridge"
TITLE="国产桌面 AI 桥接器"

for arg in "$@"; do
    case "$arg" in
        -h|--help)
            sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "未知参数：$arg（只支持 --help）" >&2
            exit 1
            ;;
    esac
done

echo "安装目录：$DIR"

# 1. 赋可执行权限（从 U 盘/FAT 分区拷过来的文件默认没有 +x）
chmod +x "$DIR"/*.sh 2>/dev/null || true
chmod +x "$DIR/bridge_server.py" 2>/dev/null || true

# 2. 检查 Python（找到后把绝对路径固定进桌面图标，避免桌面环境的 PATH 与终端不同）
PY=""
# shellcheck source=/dev/null
. "$DIR/_find_python.sh"
if PY=$(find_python); then
    echo "Python  ：$PY（$("$PY" -V 2>&1)）"
    echo "          （这个绝对路径会写进桌面图标，桌面启动时不再依赖 PATH）"
else
    PY=""
    echo "警告：没有找到 Python 3.6+，服务还无法启动。"
    echo "      Debian 系：sudo apt install -y python3"
    echo "      RPM 系  ：sudo dnf install -y python3"
fi

# 3. 生成 .desktop（把绝对路径和解释器都写进去，避免相对路径和 PATH 在不同 DE 下失效）

# 把一个 Exec 参数写成 .desktop 要求的双引号形式：
# 转义 \ " ` $（Exec 层）以及 %（字段代码），并补上 .desktop 值本身的反斜杠转义。
# 这样安装目录或解释器路径里带空格时也不会被拆成多个参数。
desktop_exec_arg() {
    # 单引号里的反引号、美元符号都是 sed 字面量，不是命令替换/变量展开
    # shellcheck disable=SC2016
    printf '"%s"' "$(printf '%s' "$1" | sed \
        -e 's/\\/\\\\\\\\/g' \
        -e 's/"/\\\\"/g' \
        -e 's/`/\\\\`/g' \
        -e 's/\$/\\\\$/g' \
        -e 's/%/%%/g')"
}

render_desktop() {
    target="$1"
    exec_line="/bin/sh $(desktop_exec_arg "$DIR/start.sh")"
    if [ -n "$PY" ]; then
        exec_line="env $(desktop_exec_arg "CN_BRIDGE_PYTHON=$PY") $exec_line"
    fi
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            'Exec=@EXEC@') printf 'Exec=%s\n' "$exec_line" ;;
            'Path=@DIR@') printf 'Path=%s\n' "$DIR" ;;
            'Icon=@ICON@') printf 'Icon=%s\n' "$DIR/icon.svg" ;;
            *) printf '%s\n' "$line" ;;
        esac
    done < "$DIR/cn-desktop-bridge.desktop.in" > "$target"
    chmod 755 "$target" 2>/dev/null || true
}

APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS_DIR"
render_desktop "$APPS_DIR/$APP_ID.desktop"
echo "已写入   ：$APPS_DIR/$APP_ID.desktop"

# 4. 桌面图标（UOS/Kylin 是「桌面」，老版本是 Desktop）
DESKTOP_DIR=""
if command -v xdg-user-dir >/dev/null 2>&1; then
    DESKTOP_DIR=$(xdg-user-dir DESKTOP 2>/dev/null || true)
fi
if [ -z "$DESKTOP_DIR" ] || [ ! -d "$DESKTOP_DIR" ]; then
    for candidate in "$HOME/桌面" "$HOME/Desktop"; do
        if [ -d "$candidate" ]; then DESKTOP_DIR="$candidate"; break; fi
    done
fi
if [ -n "$DESKTOP_DIR" ]; then
    render_desktop "$DESKTOP_DIR/$APP_ID.desktop"
    # DDE/UKUI 需要把图标标记为「可信任」，失败也不影响手动双击
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/$APP_ID.desktop" metadata::trusted true 2>/dev/null || true
    fi
    echo "桌面图标：$DESKTOP_DIR/$APP_ID.desktop"
else
    echo "桌面图标：没找到桌面目录，跳过（可从应用菜单启动）"
fi

# 5. 应用菜单数据库
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" 2>/dev/null || true
fi

# 6. 提示
echo ""
echo "安装完成。下一步："
echo "  1) 双击桌面上的「$TITLE」图标（或在应用菜单里搜「桥接器」）"
echo "  2) 窗口里会显示访问地址，并把每个请求、命令和执行结果实时打印出来"
echo "  3) 不再需要时，在窗口里按 Ctrl+C 或直接关闭窗口"
echo ""
echo "注意：本服务不校验令牌，默认不限制来源 IP；它等于本机的一个 shell，"
echo "      请只在可信网络里打开，用完就关。"
echo ""
if command -v firewall-cmd >/dev/null 2>&1; then
    echo "如果别的机器连不上，放行端口："
    echo "  sudo firewall-cmd --add-port=8767/tcp --permanent && sudo firewall-cmd --reload"
elif command -v ufw >/dev/null 2>&1; then
    echo "如果别的机器连不上，放行端口："
    echo "  sudo ufw allow 8767/tcp"
fi
echo "卸载：sh \"$DIR/uninstall.sh\""
