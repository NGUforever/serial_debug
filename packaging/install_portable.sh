#!/usr/bin/env bash
# EDS (Embedded Develop Software) 一键安装/卸载脚本
#
# 用法：
#   bash install.sh              # 安装（用户级，无需 sudo）
#   bash install.sh --uninstall  # 卸载（只删 EDS 自己的文件，不碰其他软件）
#
# 安装内容（全部在用户目录 $HOME/.local 下，可随时干净卸载）：
#   ~/.local/share/eds/            程序本体
#   ~/.local/bin/eds               命令行入口
#   ~/.local/share/applications/eds.desktop   应用菜单入口
#   ~/.local/share/icons/hicolor/.../eds.*    图标
#
#   ~/.local/share/icons/hicolor/.../eds.*    图标
#   ~/.local/share/eds/tools/      串口专驱脚本（CH340/CH343/CMSIS-DAP）
#   ~/.local/bin/eds-drivers       专驱一键安装命令
#
# 专驱说明：Linux 自带 cdc_acm/ch341 通用驱动会把 CH340/CH343 识别成
# /dev/ttyACM* 或 ttyUSB*，通信延迟大且 DAP 调试接口无权限。
# 安装时检测到相关 USB 设备会询问是否安装厂商专驱（需 sudo）；
# 也可随时手动运行 eds-drivers。
#
# 卸载原则：只删除上述 EDS 专属路径；删除前逐一校验目标确实是
# EDS 的文件（内容指纹匹配），不匹配则跳过并报告，绝不误删。
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
INSTALL_DIR="$HOME/.local/share/eds"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_BASE="$HOME/.local/share/icons/hicolor"
CONFIG_DIR="$HOME/.config/serial_debug"

# ---- 串口专驱（CH340/CH343/CMSIS-DAP）----
install_serial_drivers() {
    local tools_dir="$1"
    echo "==> 安装串口厂商专驱（需要 sudo，可能联网下载驱动源码）..."
    echo "    说明：系统自带 cdc_acm/ch341 是通用驱动，CH340/CH343 专驱"
    echo "    能降低延迟并稳定识别；DAP 调试器需要 udev 规则开放权限。"
    local failed=0
    for script in fix_ch340_driver.sh fix_ch343_driver.sh fix_cmsis_dap_vllink.sh; do
        if [ -f "$tools_dir/$script" ]; then
            echo ""
            echo "==> [$script]"
            sudo bash "$tools_dir/$script" || {
                echo "    [$script] 失败（不阻塞 EDS 使用，可稍后手动重跑："
                echo "     sudo bash $tools_dir/$script）"
                failed=1
            }
        fi
    done
    [ "$failed" -eq 0 ] && echo "==> 专驱全部安装完成。" \
        || echo "==> 部分专驱失败，可稍后手动重跑：eds-drivers"
}

detect_wch_dap_devices() {
    # 检测已插的 WCH (1a86) / CMSIS-DAP vllink (1209:6666) 设备
    command -v lsusb >/dev/null 2>&1 || return 1
    lsusb 2>/dev/null | grep -qiE "1a86:|1209:6666"
}

# ---- 工具函数：安全删除（内容校验，防止变量为空/路径被改后误删） ----
_safe_rm_file() {
    # $1=文件路径  $2=期望内容片段（grep -q 用）；为空则只删 eds 相关命名的文件
    local f="$1" expect="$2"
    [ -e "$f" ] || return 0
    if [ -n "$expect" ]; then
        if ! grep -q "$expect" "$f" 2>/dev/null; then
            echo "    跳过 $f（内容不是 EDS 的，不动它）"
            return 0
        fi
    fi
    rm -f "$f" && echo "    已删 $f"
}
_safe_rm_dir() {
    # 只删指定目录，且目录路径必须以 $HOME/ 开头（双保险）
    local d="$1"
    case "$d" in
        "$HOME"/*) rm -rf "$d" && echo "    已删 $d" ;;
        *) echo "    拒绝删除非用户目录：$d" ;;
    esac
}

# ---- 卸载 ----
if [ "$1" = "--uninstall" ]; then
    echo "==> 卸载 EDS（只删 EDS 专属文件，不影响系统和其他软件）..."

    # 1. 程序本体（EDS 专属目录，整删）
    if [ -d "$INSTALL_DIR" ]; then
        _safe_rm_dir "$INSTALL_DIR"
    else
        echo "    $INSTALL_DIR 不存在（本就未安装）"
    fi

    # 2. 命令行入口（校验内容确实是调用 EDS 的启动器）
    _safe_rm_file "$BIN_DIR/eds" "share/eds/serial_debug"
    # 专驱一键命令（校验指向 EDS tools 目录）
    _safe_rm_file "$BIN_DIR/eds-drivers" "share/eds/tools"

    # 3. 应用菜单入口（校验 Name=EDS）
    _safe_rm_file "$APP_DIR/eds.desktop" "Name=EDS"
    _safe_rm_file "$APP_DIR/eds-log-viewer.desktop" "Name=EDS 日志查看器"

    # 4. 图标（按 eds 命名删，不匹配其他名字）
    rm -f "$ICON_BASE/256x256/apps/eds.png" 2>/dev/null || true
    rm -f "$ICON_BASE/scalable/apps/eds.svg" 2>/dev/null || true

    # 5. 刷新缓存（命令不存在则跳过，不报错）
    command -v update-desktop-database >/dev/null && \
        update-desktop-database "$APP_DIR" 2>/dev/null || true
    command -v gtk-update-icon-cache >/dev/null && \
        gtk-update-icon-cache -f -t "$ICON_BASE" 2>/dev/null || true

    # 6. 残留自检
    echo "==> 残留自检："
    LEFT=0
    for f in "$BIN_DIR/eds" "$APP_DIR/eds.desktop" "$APP_DIR/eds-log-viewer.desktop" \
             "$ICON_BASE/256x256/apps/eds.png" "$ICON_BASE/scalable/apps/eds.svg"; do
        [ -e "$f" ] && { echo "    残留：$f"; LEFT=1; }
    done
    [ -d "$INSTALL_DIR" ] && { echo "    残留：$INSTALL_DIR"; LEFT=1; }
    [ "$LEFT" -eq 0 ] && echo "    无残留，卸载干净。"

    # 7. 用户配置说明（默认保留——重装后配置/AT 命令列表还在）
    if [ -d "$CONFIG_DIR" ]; then
        echo ""
        echo "==> 用户配置已保留：$CONFIG_DIR（含主题/AT 命令列表/几何布局）"
        echo "    如确认不再使用，可手动删除：rm -rf $CONFIG_DIR"
    fi
    echo "==> 卸载完成。"
    exit 0
fi

# --drivers：只装串口专驱（跳过 EDS 安装）
if [ "$1" = "--drivers" ]; then
    install_serial_drivers "$SRC_DIR/tools"
    exit 0
fi

# ================= 安装 =================

# ---- 1. 复制软件 ----
if [ ! -x "$SRC_DIR/serial_debug" ]; then
    echo "错误：当前目录找不到 serial_debug，请先解压 tar.gz 并 cd 进 serial_debug 目录再运行本脚本。"
    exit 1
fi
echo "==> 安装 EDS 到 $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR"
rm -rf "$INSTALL_DIR"/* 2>/dev/null || true
cp -r "$SRC_DIR"/. "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR/serial_debug" "$INSTALL_DIR/run.sh" 2>/dev/null || true
chmod +x "$INSTALL_DIR"/tools/*.sh 2>/dev/null || true

# ---- 2. 命令行入口 ----
echo "==> 注册命令 eds ..."
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/eds" << EOF
#!/bin/bash
exec "$INSTALL_DIR/serial_debug" "\$@"
EOF
chmod +x "$BIN_DIR/eds"
# 专驱一键命令：随时手动重装 CH340/CH343/DAP 驱动
cat > "$BIN_DIR/eds-drivers" << EOF
#!/bin/bash
bash "$INSTALL_DIR/tools/_run_drivers.sh"
EOF
chmod +x "$BIN_DIR/eds-drivers"
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) NEED_PATH=1 ;;
esac

# ---- 3. 应用菜单图标（软件中心可见）----
echo "==> 注册应用菜单..."
mkdir -p "$APP_DIR" "$ICON_BASE/256x256/apps" "$ICON_BASE/scalable/apps"
if [ -f "$INSTALL_DIR/_internal/serial_debug/resources/assets/icon_eds-256.png" ]; then
    cp "$INSTALL_DIR/_internal/serial_debug/resources/assets/icon_eds-256.png" \
       "$ICON_BASE/256x256/apps/eds.png"
fi
if [ -f "$INSTALL_DIR/_internal/serial_debug/resources/assets/icon_eds.svg" ]; then
    cp "$INSTALL_DIR/_internal/serial_debug/resources/assets/icon_eds.svg" \
       "$ICON_BASE/scalable/apps/eds.svg"
fi
cat > "$APP_DIR/eds.desktop" << EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=EDS
GenericName=Embedded Develop Software
Comment=嵌入式开发集成工具：串口调试 / AT 命令 / 数据曲线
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
Exec=$BIN_DIR/eds --log-view %F
Icon=eds
Terminal=false
Categories=Development;Utility;
Keywords=log;viewer;filter;monitor;eds;
StartupNotify=false
StartupWMClass=eds
MimeType=text/plain;text/x-log;text/x-readme;application/octet-stream;text/*;
EOF

# ---- 4. 刷新系统缓存 ----
command -v update-desktop-database >/dev/null && \
    update-desktop-database "$APP_DIR" 2>/dev/null || true
command -v update-mime-database >/dev/null && \
    update-mime-database "$HOME/.local/share/mime" 2>/dev/null || true
if command -v xdg-mime >/dev/null 2>&1; then
    xdg-mime default eds-log-viewer.desktop text/x-log 2>/dev/null || true
    xdg-mime default eds-log-viewer.desktop text/x-readme 2>/dev/null || true
fi
command -v gtk-update-icon-cache >/dev/null && \
    gtk-update-icon-cache -f -t "$ICON_BASE" 2>/dev/null || true

# ---- 5. Qt 运行时库检测（缺则自动安装；Qt 6.5+ 必需 libxcb-cursor0）----
if command -v dpkg >/dev/null 2>&1; then
    # Ubuntu/Debian：按包名精确检测
    PKGS=(libxcb-xinerama0 libxcb-cursor0 libxcb-icccm4 libxcb-image0
          libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0
          libxcb-xkb1 libxkbcommon-x11-0 libgl1 libegl1 libfontconfig1
          libdbus-1-3)
    MISSING_PKGS=()
    for p in "${PKGS[@]}"; do
        dpkg -s "$p" >/dev/null 2>&1 || MISSING_PKGS+=("$p")
    done
    if [ ${#MISSING_PKGS[@]} -gt 0 ]; then
        echo ""
        echo "==> 检测到缺 Qt 运行时库：${MISSING_PKGS[*]}"
        echo "    不装会崩 \"Could not load Qt platform plugin xcb\"，正在自动安装..."
        if [ "$(id -u)" = "0" ]; then APT="apt"; else APT="sudo apt"; fi
        if $APT update -qq && $APT install -y "${MISSING_PKGS[@]}"; then
            echo "    运行时库安装完成。"
        else
            echo ""
            echo "    自动安装失败（可能需要输入密码或无网络），请手动执行："
            echo "    sudo apt install ${MISSING_PKGS[*]}"
            echo "    然后再运行 eds。"
        fi
    fi
else
    # 非 Debian 系：退回库文件名检测，仅提示
    MISSING=""
    for lib in libxcb-xinerama libxcb-cursor libxcb-icccm libxcb-image \
               libxcb-keysyms libxcb-randr libxcb-render-util libxkbcommon-x11; do
        ldconfig -p 2>/dev/null | grep -q "$lib" || MISSING="$MISSING $lib"
    done
    if [ -n "$MISSING" ]; then
        echo ""
        echo "==> 提示：缺少 Qt 运行时库（首次运行可能报 xcb 插件错误），请用系统包管理器安装。"
    fi
fi

# ---- 完成 ----
echo ""
echo "=============================================="
echo "  EDS 安装完成！"
echo "=============================================="
echo "  1. 应用菜单搜索「EDS」直接打开"
echo "  2. 命令行：eds   （或 eds --view 文件.log）"
echo "  3. 右键 .txt/.log 文件 → 打开方式 → EDS"
if [ -n "$NEED_PATH" ]; then
    echo ""
    echo "  注意：$BIN_DIR 不在 PATH 中，请将下行加入 ~/.bashrc 后重开终端："
    echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
echo ""
echo "  卸载：bash $SRC_DIR/install.sh --uninstall"
echo "  详细说明见同目录 README.md"
echo "=============================================="

# ---- 6. 串口专驱：检测到相关设备时询问是否安装 ----
if detect_wch_dap_devices; then
    echo ""
    echo "==> 检测到 CH340/CH343 或 CMSIS-DAP 调试器已插入。"
    echo "    Linux 自带 cdc_acm/ch341 通用驱动会把设备识别为 /dev/ttyACM*，"
    echo "    通信延迟大、DAP 调试接口无权限。建议安装厂商专驱（需 sudo，"
    echo "    可能联网下载驱动源码编译）。"
    printf "    现在安装专驱吗？[y/N]: "
    if [ -t 0 ]; then
        read -r ANS
    else
        ANS="n"
    fi
    if [ "$ANS" = "y" ] || [ "$ANS" = "Y" ]; then
        install_serial_drivers "$INSTALL_DIR/tools"
    else
        echo "    跳过。随时可装：eds-drivers（命令）或"
        echo "    sudo bash $INSTALL_DIR/tools/fix_ch343_driver.sh 等"
    fi
else
    echo ""
    echo "  串口专驱：未检测到 CH340/CH343/DAP 设备。插上设备后运行"
    echo "  eds-drivers 可安装厂商专驱（延迟更低、DAP 权限正常）。"
fi
