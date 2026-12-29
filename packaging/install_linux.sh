#!/bin/bash
# Linux 安装脚本：将 EDS（嵌入式开发集成工具）安装到 ~/.local/bin 并注册桌面菜单
#
# 用法：
#   bash install_linux.sh            # 安装
#   bash install_linux.sh --uninstall  # 卸载
#   bash install_linux.sh --desktop    # 安装 + 创建桌面快捷方式
#
# 安装后：
#   - 可执行文件：~/.local/bin/eds（直接命令行输入 eds 启动）
#   - 应用菜单：自动出现"EDS"图标
#   - 文件管理器：右键 .txt/.log 文件 → 打开方式 → EDS
#     （v1.3.0 起串口调试 + 日志查看器合并为集成工具，txt/log 打开后
#      自动切到"日志查看器"Tab）
#   - 桌面快捷方式：可选（--desktop 参数）
#
# 需要先运行 build_linux.sh 生成 dist/serial_debug/ 目录

set -e

# spec 在 packaging/ 下，仓库根在上一层
PROJECT_DIR=$(cd "$(dirname "$0")/.." && pwd)
cd "$PROJECT_DIR"

ACTION="install"
MAKE_DESKTOP=0
if [ "$1" = "--uninstall" ] || [ "$1" = "-u" ]; then
    ACTION="uninstall"
elif [ "$1" = "--desktop" ]; then
    MAKE_DESKTOP=1
fi

# 安装目录
INSTALL_DIR="$HOME/.local/share/eds"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor"

if [ "$ACTION" = "uninstall" ]; then
    echo "==> 卸载 EDS..."
    rm -rf "$INSTALL_DIR"
    rm -f "$BIN_DIR/eds" "$BIN_DIR/serial_debug" "$BIN_DIR/serial_debug_log"
    rm -f "$APP_DIR/eds.desktop" "$APP_DIR/eds-log-viewer.desktop" "$APP_DIR/serial_debug.desktop" "$APP_DIR/serial_debug_log.desktop"
    # 删除 EDS 图标 + 旧版两类图标（调试助手/日志查看器，升级清理）
    rm -rf "$ICON_DIR/256x256/apps/eds.png" \
           "$ICON_DIR/scalable/apps/eds.svg" \
           "$ICON_DIR/256x256/apps/serial_debug.png" \
           "$ICON_DIR/48x48/apps/serial_debug.png" \
           "$ICON_DIR/scalable/apps/serial_debug.svg" \
           "$ICON_DIR/256x256/apps/serial_debug_log.png" \
           "$ICON_DIR/48x48/apps/serial_debug_log.png" \
           "$ICON_DIR/128x128/apps/serial_debug_log.png" \
           "$ICON_DIR/scalable/apps/serial_debug_log.svg"
    update-desktop-database "$APP_DIR" 2>/dev/null || true
    update-mime-database "$HOME/.local/share/mime" 2>/dev/null || true
    echo "==> 卸载完成"
    exit 0
fi

# 检查构建产物
if [ ! -d "dist/serial_debug" ]; then
    echo "错误：dist/serial_debug/ 不存在，请先运行 bash packaging/build_linux.sh"
    exit 1
fi

# 检测 PySide6/Qt 运行时必需的共享库（缺则自动 sudo apt install）
_check_qt_libs() {
    # libxcb-* / libGL / libEGL / libfontconfig / libdbus
    # 缺任何一个，PySide6 启动崩 "Could not load Qt platform plugin xcb"
    local pkgs=(
        libxcb-xinerama0 libxcb-cursor0 libxcb-icccm4 libxcb-image0
        libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0
        libxcb-xkb1 libxkbcommon-x11-0 libgl1 libegl1 libfontconfig1
        libdbus-1-3
    )
    local missing=()
    for p in "${pkgs[@]}"; do
        if ! dpkg -s "$p" >/dev/null 2>&1; then
            missing+=("$p")
        fi
    done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "==> 检测到缺 PySide6/Qt 运行时库：${missing[*]}"
        echo "    不装会崩 \"Could not load Qt platform plugin xcb\""
        # root 用户直接 apt（容器内 sudo 可能不存在），普通用户用 sudo
        if [ "$(id -u)" = "0" ]; then
            APT="apt"
        else
            APT="sudo apt"
        fi
        echo "==> 自动安装：$APT install ${missing[*]}"
        $APT update -qq
        $APT install -y "${missing[@]}" || {
            echo "    自动安装失败，请手动执行："
            echo "    sudo apt install ${missing[*]}"
            echo "    然后重跑 install_linux.sh"
            exit 1
        }
    fi
}

# 检测 glibc >= 构建基线（双基线策略：正式产物在 ubuntu:22.04 容器构建，
# glibc 2.35；26.04 实机只做安装验证。见 memory/FACT.md 发布强要求）
GLIBC_MAJOR_MIN=2
GLIBC_MINOR_MIN=35
_check_glibc() {
    local ver
    ver=$(ldd --version 2>/dev/null | head -n1 | awk '{print $NF}')
    if [ -z "$ver" ]; then
        echo "    警告：无法检测 glibc 版本"
        return
    fi
    local major minor
    major=$(echo "$ver" | cut -d. -f1)
    minor=$(echo "$ver" | cut -d. -f2)
    if [ "$major" -lt "$GLIBC_MAJOR_MIN" ] || { [ "$major" -eq "$GLIBC_MAJOR_MIN" ] && [ "$minor" -lt "$GLIBC_MINOR_MIN" ]; }; then
        echo "==> 警告：glibc $ver < ${GLIBC_MAJOR_MIN}.${GLIBC_MINOR_MIN}"
        echo "    构建基线是 Ubuntu 22.04 (glibc 2.35)，更低版本系统可能跑不起来"
        echo "    解决：升级系统，或用对应最老目标系统的 docker 容器重新构建"
    fi
}

echo "==> 检测运行时依赖..."
_check_qt_libs
_check_glibc

echo "==> 安装 EDS 到 $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR"
cp -r dist/serial_debug/* "$INSTALL_DIR/"

# 1. 命令行启动脚本到 ~/.local/bin
echo "==> 注册命令 eds 到 PATH..."
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/eds" << EOF
#!/bin/bash
exec "$INSTALL_DIR/serial_debug" "\$@"
EOF
chmod +x "$BIN_DIR/eds"
# 兼容旧命令名（升级用户旧脚本/别名）：serial_debug 指向 eds
ln -sf eds "$BIN_DIR/serial_debug" 2>/dev/null || true
echo "  命令路径: $BIN_DIR/eds（serial_debug 兼容链接）"

# 2. 安装图标：EDS 单一图标 + 清理旧版图标
echo "==> 安装图标..."
mkdir -p "$ICON_DIR/256x256/apps" "$ICON_DIR/scalable/apps"
_ASSETS="$PROJECT_DIR/src/serial_debug/resources/assets"
cp "$_ASSETS/icon_eds-256.png" "$ICON_DIR/256x256/apps/eds.png"
cp "$_ASSETS/icon_eds.svg"     "$ICON_DIR/scalable/apps/eds.svg"
# 旧版图标清理（升级安装）
rm -f "$ICON_DIR/256x256/apps/serial_debug.png" \
      "$ICON_DIR/48x48/apps/serial_debug.png" \
      "$ICON_DIR/scalable/apps/serial_debug.svg" \
      "$ICON_DIR/256x256/apps/serial_debug_log.png" \
      "$ICON_DIR/48x48/apps/serial_debug_log.png" \
      "$ICON_DIR/128x128/apps/serial_debug_log.png" \
      "$ICON_DIR/scalable/apps/serial_debug_log.svg"

# 3. 注册应用菜单和日志文件关联。
echo "==> 注册到应用菜单..."
mkdir -p "$APP_DIR"

# 主入口始终启动串口调试助手；日志文件由单独的 Viewer desktop 项处理。
cat > "$APP_DIR/eds.desktop" << EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=EDS
GenericName=Embedded Develop Software
Comment=嵌入式开发集成工具：串口调试 / AT 命令 / 数据曲线
Comment[zh_CN]=嵌入式开发集成工具：串口调试 / AT 命令 / 数据曲线
Exec=$BIN_DIR/eds
Icon=eds
Terminal=false
Categories=Development;Utility;
Keywords=serial;uart;AT;debug;eds;ch343;
StartupNotify=false
StartupWMClass=eds
EOF

cat > "$APP_DIR/eds-log-viewer.desktop" << EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=EDS 日志查看器
GenericName=EDS Log Viewer
Comment=使用 EDS 查看、筛选和监视日志文件
Comment[zh_CN]=使用 EDS 查看、筛选和监视日志文件
Exec=$BIN_DIR/eds --log-view %F
Icon=eds
Terminal=false
Categories=Development;Utility;
Keywords=log;viewer;filter;monitor;eds;
StartupNotify=false
StartupWMClass=eds
MimeType=text/plain;text/x-log;text/x-readme;application/octet-stream;text/*;
EOF

# 旧版 desktop 文件清理（升级安装）
rm -f "$APP_DIR/serial_debug.desktop" "$APP_DIR/serial_debug_log.desktop"

update-desktop-database "$APP_DIR" 2>/dev/null || true
update-mime-database "$HOME/.local/share/mime" 2>/dev/null || true
# 仅把日志 MIME 默认交给日志查看器，不劫持普通 .txt 的默认编辑器。
if command -v xdg-mime >/dev/null 2>&1; then
    xdg-mime default eds-log-viewer.desktop text/x-log 2>/dev/null || true
    xdg-mime default eds-log-viewer.desktop text/x-readme 2>/dev/null || true
fi

# 4. 可选：桌面快捷方式
if [ $MAKE_DESKTOP -eq 1 ]; then
    echo "==> 创建桌面快捷方式..."
    cp "$APP_DIR/eds.desktop" "$HOME/Desktop/eds.desktop"
    chmod +x "$HOME/Desktop/eds.desktop"
fi

echo ""
echo "==> 安装完成！"
echo ""
echo "使用方式："
echo "  1. 命令行：eds（或 eds --view xxx.log 直接打开日志）"
echo "  2. 应用菜单：搜索 EDS"
echo "  3. 文件管理器：右键 .txt/.log 文件 → 打开方式 → EDS（自动进日志查看器 Tab）"
echo "  4. 桌面快捷方式（如安装时加了 --desktop）"
echo ""
echo "PATH 检查（~/.local/bin 应在 PATH 中）："
echo "  echo \$PATH | grep -o '\.local/bin' && echo 'PATH OK' || echo '请将 export PATH=\$HOME/.local/bin:\$PATH 加入 ~/.bashrc'"
