"""Qt 主程序 - 串口调试助手。

迁移自原 tkinter 版 app.py。功能：
  - 串口连接 / 断开（端口 + 波特率 + 数据位/校验/停止位/流控）
  - 单一日志窗口（发送 / 响应 / 周期日志，按时间顺序，颜色区分）
  - 命令输入 + 发送 + 追加 CRLF / 自动滚动 / 清空
  - 响应检测 + 超时提示 + pending 配对
  - 主题切换（VSCode Dark+ / 浅色，复用 qt_theme）
  - 状态栏：状态点（灰/绿/黄/红）+ 状态文本
  - 菜单栏：工具（数据监视窗口 / AT 命令面板 / 日志查看器 / 刷新端口）
  - 筛选：正则表达式 + 启用开关，仅对周期日志行生效
  - 日志落盘：独立线程写入，不影响收发显示
  - 日志查看器：子进程启动 QtLogViewerWindow

入口：默认即 Qt 主程序（v1.1.0 起 tkinter 兼容路径已移除）
"""
from __future__ import annotations

import os
import queue
import re
import sys
import time
from datetime import datetime, timedelta, timezone

from serial_debug.core.log_parser import _LOG_TS_RE
from serial_debug.core.serial_backend import SerialBackend
from serial_debug.infra import config, themes

RESP_RE = re.compile(r'^(OK[%,]|ERROR|\+)')   # 响应行判定
# 设备时间戳正则复用 core.log_parser._LOG_TS_RE（DRY）：支持 10~13 位秒/毫秒
# + 可选小数毫秒，与日志查看器 _convert_ts 一致，避免两套正则再次分叉。
MAX_LINES = 5000
DRAIN_MS = 30
RESP_TIMEOUT = 2.0
SAVE_DEBOUNCE_MS = 400

# 日志时间戳统一按北京时间（UTC+8）显示。不依赖 tzdata/系统时区数据库——
# 时间戳是 Unix 秒（绝对时间），转北京时间即 +8 偏移。这样 PyInstaller
# 打包版即使无 tzdata（无 Asia/Shanghai 字符串）也能正确显示北京时间，
# 不会 fallback 到 UTC。见 _ts_prefix_if_needed。
BEIJING_TZ = timezone(timedelta(hours=8))


def _resource_path(relative_path: str) -> str:
    """返回包内资源文件绝对路径，兼容 PyInstaller _MEIPASS。"""
    try:
        base_path = sys._MEIPASS  # type: ignore[attr-defined]
        return os.path.join(base_path, 'serial_debug', 'resources',
                           relative_path)
    except AttributeError:
        from importlib.resources import files
        base = files('serial_debug.resources')
        return str(base / relative_path)


def _make_status_dot_class():
    """返回 _StatusDot 类（延迟构造，避免模块导入即 init Qt）。"""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QWidget

    from serial_debug.infra import themes

    class _StatusDot(QWidget):
        """自绘圆形状态点：idle 灰 / ok 绿 / wait 黄 / err 红。"""

        def __init__(self, parent=None):
            super().__init__(parent)
            self._state = 'idle'
            self._theme_resolved = 'dark'
            self.setFixedSize(18, 18)

        def set_state(self, state: str, theme_resolved: str):
            self._state = state
            self._theme_resolved = theme_resolved
            self.update()

        def paintEvent(self, event):
            t = themes.THEMES.get(self._theme_resolved, themes.THEMES['dark'])
            color_map = {
                'idle': t.get('status_idle', t.get('muted', '#888')),
                'ok': t.get('status_ok', '#4ec9b0'),
                'wait': t.get('status_wait', '#dcdcaa'),
                'err': t.get('status_err', '#f48771'),
            }
            color = color_map.get(self._state, color_map['idle'])
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            # 外圈柔和光晕（更淡的同色半透明）
            halo = QColor(color)
            halo.setAlpha(60)
            p.setBrush(halo)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(0, 0, 18, 18)
            # 内圈实心圆点
            p.setBrush(QColor(color))
            p.drawEllipse(4, 4, 10, 10)

    return _StatusDot


class QtSerialDebugApp:
    """Qt 主程序（包装类，UI 在 _create() 延迟构建）。"""

    def __init__(self, theme_name: str = 'auto',
                 open_files: list[str] | None = None):
        # open_files：命令行/文件关联传入的日志文件路径，
        # _create() 完成后加载到嵌入的日志查看器 Tab 并自动切换过去
        # （v1.3.0 EDS 集成入口，`eds --view f1.log f2.txt`）。
        self._pending_open_files = list(open_files or [])
        # theme_name 参数可以是模式（auto/light/dark）或具体主题名。
        # 启动时读 config 的 theme_pref，解析为具体主题名存 self.theme_name。
        self.theme_pref = (theme_name if theme_name in ('auto', 'light', 'dark')
                           else themes.load_pref())
        if theme_name in themes.THEMES:
            # 传入具体主题名（如命令行指定）直接用
            self.theme_name = theme_name
        else:
            self.theme_name = themes.resolve(self.theme_pref)
        self._app = None
        self._win = None
        # 日志查看器集成模式（v1.3.0）：默认值在 __init__ 给出，
        # _create() 里按 config 实际构建；测试 fixture 跳过 _create() 时也安全
        self._log_embedded: bool = bool(config.load().get('log_embedded', True))
        self._central_tabs = None
        self._log_viewer_win = None
        # 配置
        self.cfg = config.load()
        self._theme_name_resolved = self.theme_name
        # 串口后端
        self.backend = SerialBackend(on_status=self._on_backend_status)
        # 状态
        self.pending_cmd: str | None = None
        self.pending_ts: float = 0.0
        self.auto_scroll: bool = True
        self._scroll_suppress: bool = False
        self.append_crlf: bool = bool(self.cfg.get('append_crlf', False))
        self.ts_convert: bool = bool(self.cfg.get('ts_convert_enabled', False))
        # 原始数据显示模式：串口收到的行原样追加，不解析 LOG_TS / 不识别响应 / 不过滤
        # 场景：开机阶段固件用 printf 打印纯文本日志，无 13 位 ms 时间戳，
        # 解析模式会把这种行误判成普通 log 但无时间戳前缀，可读性差。
        # 开启 raw 模式后 _drain 把 rx_queue 的 ('line', text) 直接 _append_log。
        self.raw_display: bool = bool(self.cfg.get('raw_display_enabled', False))
        # 串口参数
        try:
            self._bytesize = int(self.cfg.get('bytesize', 8))
        except Exception:
            self._bytesize = 8
        self._parity = self.cfg.get('parity', 'none')
        try:
            self._stopbits = int(self.cfg.get('stopbits', 1))
        except Exception:
            self._stopbits = 1
        self._flow_control = self.cfg.get('flow_control', 'none')
        # UI 元素
        self._log_edit = None        # QPlainTextEdit
        self._cmd_edit = None        # QLineEdit
        self._port_combo = None
        self._baud_combo = None
        self._status_lbl = None
        self._status_dot = None      # QLabel 显示圆点
        self._connect_btn = None
        self._drain_timer = None
        self._save_timer = None
        # 状态点状态：idle / ok / wait / err
        self._dot_state: str = 'idle'
        self._connected_label: str = '未连接'
        # 子窗口引用（避免被 GC）
        self._at_window_qt = None
        # 连接按钮图标缓存（_create 内填充）
        self._connect_icon = None
        self._disconnect_icon = None
        # 工具栏引用（视图菜单显隐用）
        self._toolbar = None
        # AT 命令面板嵌入/独立/隐藏
        self._at_mode: str = self.cfg.get('at_window_mode', 'embedded')
        self._at_panel_qt = None     # AtCmdPanelQt 实例（嵌入或独立）
        self._at_panel_widget = None # 嵌入时的 QWidget
        self._main_splitter = None   # QSplitter（日志 | AT 面板）
        # 筛选（Stage 4.4）
        self._filter_pattern: str = self.cfg.get('filter_pattern', '') or ''
        self._filter_enabled: bool = bool(self.cfg.get('filter_enabled', False))
        self._filter_compiled: re.Pattern | None = None
        try:
            if self._filter_pattern:
                self._filter_compiled = re.compile(self._filter_pattern)
        except re.error:
            self._filter_compiled = None
        self._filter_edit = None     # QLineEdit
        self._filter_cb = None       # QCheckBox
        # 日志落盘（Stage 4.4）
        self.log_writer = None       # LogWriter 实例
        self.log_path: str = self.cfg.get('log_path', '') or ''
        self._log_btn = None         # QPushButton（切换落盘 / 停止）
        self._log_status = None     # QLabel

    # ---- 后端回调（在工作线程触发）----------------------------------
    def _on_backend_status(self, level: str, msg: str):
        """SerialBackend 在工作线程调用，无需特殊处理（drain 会拉队列）。"""
        pass

    # ---- UI 构建 -----------------------------------------------------
    def _create(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import (
            QApplication,
            QCheckBox,
            QComboBox,
            QFrame,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMainWindow,
            QPlainTextEdit,
            QPushButton,
            QSizePolicy,
            QToolBar,
            QVBoxLayout,
            QWidget,
        )

        from serial_debug.ui import qt_theme

        app = QApplication.instance() or QApplication(sys.argv)
        # 显式设置 applicationName/displayName/desktopFileName，配合 desktop
        # file 让 GNOME dock 正确归类为 EDS（Embedded Develop Software）。
        # v1.3.0 起"串口调试助手 + 日志查看器"合并为集成工具 EDS。
        app.setApplicationName('eds')
        app.setApplicationDisplayName('EDS')
        try:
            app.setDesktopFileName('eds')
        except Exception:
            pass
        qt_theme.apply_qss(app, self.theme_name)
        self._app = app

        win = QMainWindow()
        win.setWindowTitle('EDS - 嵌入式开发集成工具')
        try:
            geo = self.cfg.get('geometry') or '1100x680'
            parts = geo.split('x')
            if len(parts) == 2:
                win.resize(int(parts[0]), int(parts[1]))
            else:
                win.resize(1100, 680)
        except Exception:
            win.resize(1100, 680)
        win.setMinimumSize(820, 500)
        # 图标（EDS 统一图标：芯片 + 正弦波）
        try:
            icon_path = _resource_path(
                os.path.join('assets', 'icon_eds-256.png'))
            if os.path.exists(icon_path):
                win.setWindowIcon(QIcon(icon_path))
        except Exception:
            pass

        # 顶栏：端口 / 波特率 / 连接 / 状态点 / 主题切换
        from PySide6.QtCore import QSize
        tb = QToolBar('串口')
        tb.setMovable(False)
        tb.setIconSize(QSize(16, 16))
        win.addToolBar(tb)
        self._toolbar = tb

        # 组1：连接组
        tb.addWidget(QLabel('端口'))
        self._port_combo = QComboBox()
        self._port_combo.setEditable(True)
        self._port_combo.setMinimumWidth(180)
        for p in SerialBackend.list_ports():
            self._port_combo.addItem(p)
        cur_port = self.cfg.get('port', '')
        if cur_port:
            self._port_combo.setCurrentText(cur_port)
        tb.addWidget(self._port_combo)

        tb.addWidget(QLabel('波特率'))
        self._baud_combo = QComboBox()
        self._baud_combo.setEditable(True)
        for b in ('9600', '19200', '38400', '57600', '115200', '230400',
                  '460800', '921600'):
            self._baud_combo.addItem(b)
        try:
            cur_baud = str(self.cfg.get('baudrate', 115200))
        except Exception:
            cur_baud = '115200'
        self._baud_combo.setCurrentText(cur_baud)
        tb.addWidget(self._baud_combo)

        def _toggle_connect():
            if self.backend.is_open:
                self._do_disconnect()
            else:
                self._do_connect()
        self._connect_btn = QPushButton('连接')
        self._connect_btn.setProperty('primary', True)
        # 连接按钮图标：用 SP_MediaPlay（连接）/ SP_MediaStop（断开）
        try:
            from PySide6.QtWidgets import QStyle
            self._connect_icon = win.style().standardIcon(
                QStyle.SP_MediaPlay)
            self._disconnect_icon = win.style().standardIcon(
                QStyle.SP_MediaStop)
            self._connect_btn.setIcon(self._connect_icon)
        except Exception:
            self._connect_icon = None
            self._disconnect_icon = None
        self._connect_btn.clicked.connect(_toggle_connect)
        tb.addWidget(self._connect_btn)

        # 分组2：状态点 + 文本
        tb.addSeparator()
        StatusDot = _make_status_dot_class()
        self._status_dot = StatusDot()
        self._status_dot.setToolTip('连接状态')
        tb.addWidget(self._status_dot)

        self._status_lbl = QLabel('未连接')
        self._status_lbl.setMinimumWidth(120)
        tb.addWidget(self._status_lbl)

        # 弹簧把主题按钮推到最右
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        # 组3：主题切换（工具栏按钮：在当前深浅的两个默认主题间切换；
        # 完整选择见视图菜单「主题」子菜单）
        def _toggle_theme():
            cur_kind = themes.THEME_KIND.get(self.theme_name, 'dark')
            new_kind = 'light' if cur_kind == 'dark' else 'dark'
            new_theme = themes.load_specific(new_kind)
            self._apply_theme(new_theme, pref=new_kind)
        btn_theme = QPushButton('切换主题')
        try:
            from PySide6.QtWidgets import QStyle
            btn_theme.setIcon(win.style().standardIcon(
                QStyle.SP_DialogResetButton))
        except Exception:
            pass
        btn_theme.clicked.connect(_toggle_theme)
        tb.addWidget(btn_theme)

        # 中央：日志显示
        self._log_edit = QPlainTextEdit()
        self._log_edit.setReadOnly(True)
        # 等宽字体 + 行高 + 不换行（横向滚动）
        from PySide6.QtGui import QFont
        mono = QFont(qt_theme.QT_MONO_FAMILY, qt_theme.QT_MONO_SIZE)
        self._log_edit.setFont(mono)
        self._log_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        # 滚动条跟随
        sb = self._log_edit.verticalScrollBar()
        sb.valueChanged.connect(self._on_scroll)

        # 欢迎提示
        self._append_log('EDS (Qt) 就绪\n', tag='note')
        self._append_log('请选择端口并点击「连接」开始调试\n\n', tag='note')

        # 底栏：卡片容器 + 流式布局（功能组按需换行）
        # 同一功能组（命令/选项/筛选/落盘/清空）作为一个不可分割的
        # QWidget，QFlowLayout 在一行排不下时整组换行，保证按钮
        # 文字不被截断、同功能不被切到多行。
        bottom = QFrame()
        bottom.setProperty('card', True)
        from PySide6.QtWidgets import QStyle

        from .qt_flow_layout import QFlowLayout
        bl = QFlowLayout(bottom, margin=10, h_spacing=12, v_spacing=6)

        # 组 1：命令 + 发送（命令输入框要装较多字符，给足 minimumWidth）
        g1 = QWidget()
        g1l = QHBoxLayout(g1)
        g1l.setContentsMargins(0, 0, 0, 0)
        g1l.setSpacing(6)
        g1l.addWidget(QLabel('命令:'))
        self._cmd_edit = QLineEdit()
        self._cmd_edit.setPlaceholderText('输入命令，回车发送')
        self._cmd_edit.setMinimumWidth(180)
        self._cmd_edit.returnPressed.connect(self._on_send_clicked)
        g1l.addWidget(self._cmd_edit, 1)
        btn_send = self._make_btn('发送', icon_std=QStyle.SP_ArrowRight,
                                  primary=True)
        btn_send.clicked.connect(self._on_send_clicked)
        g1l.addWidget(btn_send)
        bl.addWidget(g1)

        bl.addWidget(self._make_divider())

        # 组 2：选项（CRLF / 自动滚动 / 时间戳 / 原始模式）四个 checkbox 一起
        g2 = QWidget()
        g2l = QHBoxLayout(g2)
        g2l.setContentsMargins(0, 0, 0, 0)
        g2l.setSpacing(8)
        cb_crlf = QCheckBox('追加 CRLF')
        cb_crlf.setChecked(self.append_crlf)
        cb_crlf.stateChanged.connect(self._on_crlf_toggled)
        g2l.addWidget(cb_crlf)
        cb_autoscroll = QCheckBox('自动滚动')
        cb_autoscroll.setChecked(self.auto_scroll)
        cb_autoscroll.stateChanged.connect(self._on_autoscroll_toggled)
        g2l.addWidget(cb_autoscroll)
        cb_ts = QCheckBox('时间戳转换')
        cb_ts.setChecked(self.ts_convert)
        cb_ts.stateChanged.connect(self._on_ts_convert_toggled)
        g2l.addWidget(cb_ts)
        # 原始数据显示模式：开机 printf 日志等无 LOG_TS 的纯文本，
        # 串口收到什么就显示什么，不解析时间戳/不识别响应/不过滤。
        self._cb_raw = QCheckBox('原始模式')
        self._cb_raw.setChecked(self.raw_display)
        self._cb_raw.setToolTip(
            '原始模式：串口收到的行原样显示，不解析时间戳/不识别响应/不过滤。\n'
            '适用场景：开机阶段固件 printf 打印的纯文本日志，无 13 位 ms 时间戳。')
        self._cb_raw.stateChanged.connect(self._on_raw_display_toggled)
        g2l.addWidget(self._cb_raw)
        bl.addWidget(g2)

        bl.addWidget(self._make_divider())

        # 组 3：筛选（输入框可能装多个关键字，给足 minimumWidth）
        g3 = QWidget()
        g3l = QHBoxLayout(g3)
        g3l.setContentsMargins(0, 0, 0, 0)
        g3l.setSpacing(6)
        g3l.addWidget(QLabel('筛选:'))
        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText('正则表达式')
        self._filter_edit.setText(self._filter_pattern)
        self._filter_edit.setMinimumWidth(180)
        self._filter_edit.returnPressed.connect(self._on_filter_committed)
        self._filter_edit.editingFinished.connect(self._on_filter_committed)
        g3l.addWidget(self._filter_edit, 1)
        self._filter_cb = QCheckBox('启用')
        self._filter_cb.setChecked(self._filter_enabled)
        self._filter_cb.stateChanged.connect(self._on_filter_enable_toggled)
        g3l.addWidget(self._filter_cb)
        bl.addWidget(g3)

        bl.addWidget(self._make_divider())

        # 组 4：落盘 + 状态
        g4 = QWidget()
        g4l = QHBoxLayout(g4)
        g4l.setContentsMargins(0, 0, 0, 0)
        g4l.setSpacing(6)
        self._log_btn = self._make_btn('日志落盘…',
                                       icon_std=QStyle.SP_DialogSaveButton)
        self._log_btn.clicked.connect(self._on_log_btn_clicked)
        g4l.addWidget(self._log_btn)
        self._log_status = QLabel('未落盘')
        self._log_status.setMinimumWidth(100)
        g4l.addWidget(self._log_status)
        bl.addWidget(g4)

        bl.addWidget(self._make_divider())

        # 组 5：清空（靠右独立）
        g5 = QWidget()
        g5l = QHBoxLayout(g5)
        g5l.setContentsMargins(0, 0, 0, 0)
        g5l.setSpacing(0)
        btn_clear = self._make_btn('清空',
                                   icon_std=QStyle.SP_DialogDiscardButton)
        btn_clear.clicked.connect(self._on_clear_clicked)
        g5l.addWidget(btn_clear)
        bl.addWidget(g5)

        # 把底栏挂到主窗口下方
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.setSpacing(6)
        lv.addWidget(self._log_edit, 1)
        lv.addWidget(bottom)

        # 主 Splitter：左侧日志 + 右侧 AT 面板（嵌入时）
        from PySide6.QtWidgets import QSplitter
        self._main_splitter = QSplitter()
        # 禁止折叠到 0：拖动时子窗口至少保留 minimumWidth，
        # 避免 QTableWidget 动态 minimumSizeHint 导致宽度跳变。
        self._main_splitter.setChildrenCollapsible(False)
        self._main_splitter.addWidget(left)

        # 集成模式：日志查看器作为 Tab 嵌入主窗口（v1.3.0）。
        # QTabWidget 两个页：串口调试（原 splitter）+ 日志查看器（整窗嵌入）。
        # QMainWindow 本身是 QWidget，嵌入后其菜单/工具栏/状态栏/全部功能保留。
        # 独立窗口模式仍可用（_open_log_viewer detached 子进程）。
        self._log_embedded = bool(self.cfg.get('log_embedded', True))
        from PySide6.QtWidgets import QTabWidget
        if self._log_embedded:
            try:
                from serial_debug.ui.qt_log_viewer_window import QtLogViewerWindow
                tabs = QTabWidget()
                tabs.setDocumentMode(True)
                tabs.addTab(self._main_splitter, '串口调试')
                lv = QtLogViewerWindow(theme_name=self.theme_name)
                self._log_viewer_win = lv
                tabs.addTab(lv, '日志查看器')
                self._central_tabs = tabs
                win.setCentralWidget(tabs)
                # 筛选/搜索 DockWidget 转挂主窗口（非顶层 QMainWindow 不渲染
                # dock，见 _rehost_log_docks 注释），保证嵌入后筛选功能可用
                self._rehost_log_docks(win)
            except Exception as e:
                sys.stderr.write(f'日志查看器嵌入失败，退回独立模式: {e}\n')
                self._log_embedded = False
                self._central_tabs = None
                self._log_viewer_win = None
                win.setCentralWidget(self._main_splitter)
        else:
            win.setCentralWidget(self._main_splitter)

        # 按配置恢复 AT 面板模式
        self._apply_at_mode(self._at_mode)

        # 菜单栏
        self._build_menubar(win)
        # 同步日志查看器模式菜单勾选（集成 Tab / 独立窗口）
        self._sync_log_mode_actions()

        # 状态栏：永久显示串口参数
        sb_widget = win.statusBar()
        sb_widget.showMessage('就绪')
        self._sb_params_lbl = QLabel(self._serial_params_str())
        sb_widget.addPermanentWidget(self._sb_params_lbl)

        # 关闭事件
        def _close_event(event):
            # 集成模式下先关嵌入的日志查看器（释放后台搜索/筛选线程）
            if self._log_viewer_win is not None:
                try:
                    self._log_viewer_win.close()
                except Exception:
                    pass
                self._log_viewer_win = None
            self._save_cfg_now()
            try:
                if self.log_writer is not None:
                    self.log_writer.stop()
                    self.log_writer = None
            except Exception:
                pass
            try:
                self.backend.close()
            except Exception:
                pass
            event.accept()
        win.closeEvent = _close_event

        self._win = win
        # 恢复窗口几何
        try:
            from PySide6.QtCore import QByteArray
            geo_hex = self.cfg.get('qt_main_geometry', '')
            if geo_hex:
                ba = QByteArray.fromHex(bytes(geo_hex, 'ascii'))
                win.restoreGeometry(ba)
        except Exception:
            pass
        # 应用主题色到日志区
        self._apply_theme_to_log()
        # 文件关联启动（eds --view <files>）：加载进嵌入日志查看器并切 Tab
        if self._pending_open_files:
            QTimer.singleShot(0, self._open_pending_files)
        # 启动 drain timer
        self._drain_timer = QTimer()
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start(DRAIN_MS)
        # 启动主题变化检测（config 联动 + 跟随系统实时跟随）
        self._start_theme_watch()
        return win

    def _build_menubar(self, win):
        from PySide6.QtGui import QAction, QIcon
        from PySide6.QtWidgets import QStyle
        mb = win.menuBar()
        style = win.style()

        def _icon(sp):
            try:
                return style.standardIcon(sp)
            except Exception:
                return QIcon()

        # 工具菜单
        m_tools = mb.addMenu('工具')
        act_qt_monitor = QAction(_icon(QStyle.SP_ComputerIcon),
                                  '数据监视窗口…', win)
        act_qt_monitor.setShortcut('Ctrl+M')
        act_qt_monitor.triggered.connect(self._open_qt_monitor)
        m_tools.addAction(act_qt_monitor)
        act_at = QAction(_icon(QStyle.SP_FileDialogListView),
                         'AT 命令面板…', win)
        act_at.setShortcut('Ctrl+T')
        act_at.triggered.connect(self._open_at_window)
        m_tools.addAction(act_at)
        act_logview = QAction(_icon(QStyle.SP_DialogOpenButton),
                               '打开日志查看器…', win)
        act_logview.setShortcut('Ctrl+L')
        act_logview.triggered.connect(self._open_log_viewer)
        m_tools.addAction(act_logview)
        m_tools.addSeparator()
        self._sync_log_mode_actions()
        act_refresh_ports = QAction(_icon(QStyle.SP_BrowserReload),
                                     '刷新端口列表', win)
        act_refresh_ports.triggered.connect(self._refresh_ports)
        m_tools.addAction(act_refresh_ports)

        # 视图菜单（只放布局/显隐/主题类；打开功能类入口统一在工具菜单）
        m_view = mb.addMenu('视图')
        # AT 命令面板显示模式（布局语义：嵌入/独立/隐藏）
        from PySide6.QtWidgets import QMenu
        at_mode_menu = QMenu('AT 命令面板', win)
        self._act_at_embedded = at_mode_menu.addAction('嵌入侧栏')
        self._act_at_embedded.setCheckable(True)
        self._act_at_embedded.triggered.connect(lambda: self._apply_at_mode('embedded'))
        self._act_at_detached = at_mode_menu.addAction('独立窗口')
        self._act_at_detached.setCheckable(True)
        self._act_at_detached.triggered.connect(lambda: self._apply_at_mode('detached'))
        self._act_at_hidden = at_mode_menu.addAction('隐藏')
        self._act_at_hidden.setCheckable(True)
        self._act_at_hidden.triggered.connect(lambda: self._apply_at_mode('hidden'))
        m_view.addMenu(at_mode_menu)
        # 日志查看器显示模式（布局语义：集成 Tab / 独立窗口）
        log_mode_menu = QMenu('日志查看器', win)
        self._act_log_embedded = log_mode_menu.addAction('集成 Tab')
        self._act_log_embedded.setCheckable(True)
        self._act_log_embedded.triggered.connect(
            lambda: self._apply_log_mode('embedded'))
        self._act_log_detached = log_mode_menu.addAction('独立窗口')
        self._act_log_detached.setCheckable(True)
        self._act_log_detached.triggered.connect(
            lambda: self._apply_log_mode('detached'))
        m_view.addMenu(log_mode_menu)
        m_view.addSeparator()
        m_view.addSeparator()
        # 工具栏显隐
        self._act_toolbar = QAction('工具栏', win)
        self._act_toolbar.setCheckable(True)
        self._act_toolbar.setChecked(True)
        self._act_toolbar.triggered.connect(self._toggle_toolbar)
        m_view.addAction(self._act_toolbar)
        # 状态栏显隐
        self._act_statusbar = QAction('状态栏', win)
        self._act_statusbar.setCheckable(True)
        self._act_statusbar.setChecked(True)
        self._act_statusbar.triggered.connect(self._toggle_statusbar)
        m_view.addAction(self._act_statusbar)
        m_view.addSeparator()
        # 主题子菜单（任务3：模式组 + 主题组）
        self._build_theme_menu(m_view, win)

        # 设置菜单（v1.4.0）：跟随系统时的默认深/浅主题
        m_settings = mb.addMenu('设置')
        a_prefs = m_settings.addAction('跟随系统默认主题…')
        a_prefs.triggered.connect(self._open_theme_prefs_dialog)

        # 帮助菜单
        m_help = mb.addMenu('帮助')
        act_about = QAction(_icon(QStyle.SP_MessageBoxInformation),
                             '关于…', win)
        act_about.triggered.connect(self._show_about)
        m_help.addAction(act_about)

    def _serial_params_str(self) -> str:
        bs = {8: '8', 7: '7', 6: '6', 5: '5'}.get(self._bytesize, '8')
        par = self._parity.upper()[0] if self._parity else 'N'
        sb = {1: '1', 2: '2', 1.5: '1.5'}.get(self._stopbits, '1')
        fc = 'RTS/CTS' if self._flow_control == 'rtscts' else 'None'
        return f'{bs}{par}{sb}  流控: {fc}'

    @staticmethod
    def _make_divider():
        """底栏分组用的竖直分隔条。"""
        from PySide6.QtWidgets import QFrame
        line = QFrame()
        line.setProperty('divider', True)
        line.setFixedWidth(1)
        return line

    def _make_btn(self, text, icon_std=None, primary=False):
        """创建带 minimumWidth 的 QPushButton。

        底栏空间不够时 layout 会压缩 widget 到 minimumSizeHint，
        QPushButton 默认 minimumSizeHint 不含完整文字宽度，会被截断。
        这里按 文字宽度 + 图标宽度 + padding 算出 minimumWidth，
        让 layout 优先压缩 stretch=1 的 QLineEdit 而不是按钮。
        """
        from PySide6.QtWidgets import QApplication, QPushButton
        btn = QPushButton(text)
        if primary:
            btn.setProperty('primary', True)
        if icon_std is not None:
            try:
                style = (self._win.style() if self._win
                         else QApplication.style())
                btn.setIcon(style.standardIcon(icon_std))
            except Exception:
                pass
        fm = btn.fontMetrics()
        text_w = fm.horizontalAdvance(text)
        icon_w = 22 if icon_std is not None else 0
        # padding：按钮左右内边距 + 留一点呼吸空间
        btn.setMinimumWidth(text_w + icon_w + 24)
        return btn

    # ---- 串口连接 -----------------------------------------------------
    def _do_connect(self):
        port = self._port_combo.currentText().strip()
        baud = int(self._baud_combo.currentText() or '115200')
        if not port:
            self._status_lbl.setText('请选择端口')
            return
        # 串口参数
        import serial as pyserial
        bs_map = {8: pyserial.EIGHTBITS, 7: pyserial.SEVENBITS,
                  6: pyserial.SIXBITS, 5: pyserial.FIVEBITS}
        par_map = {'none': pyserial.PARITY_NONE, 'even': pyserial.PARITY_EVEN,
                   'odd': pyserial.PARITY_ODD, 'mark': pyserial.PARITY_MARK,
                   'space': pyserial.PARITY_SPACE}
        sb_map = {1: pyserial.STOPBITS_ONE, 2: pyserial.STOPBITS_TWO,
                  1.5: pyserial.STOPBITS_ONE_POINT_FIVE}
        ok = self.backend.open(
            port=port, baudrate=baud,
            bytesize=bs_map.get(self._bytesize, pyserial.EIGHTBITS),
            parity=par_map.get(self._parity, pyserial.PARITY_NONE),
            stopbits=sb_map.get(self._stopbits, pyserial.STOPBITS_ONE),
            rtscts=(self._flow_control == 'rtscts'))
        if ok:
            self._connect_btn.setText('断开')
            if self._disconnect_icon is not None:
                self._connect_btn.setIcon(self._disconnect_icon)
            self._connected_label = f'已连接 {port} @ {baud}'
            self._dot_state = 'ok'
            self._update_status()
        else:
            self._dot_state = 'err'
            self._update_status()

    def _do_disconnect(self):
        self.backend.close()
        self._connect_btn.setText('连接')
        if self._connect_icon is not None:
            self._connect_btn.setIcon(self._connect_icon)
        self._connected_label = '已断开'
        self._dot_state = 'idle'
        self._update_status()

    def _refresh_ports(self):
        if self._port_combo is None:
            return
        cur = self._port_combo.currentText()
        self._port_combo.clear()
        for p in SerialBackend.list_ports():
            self._port_combo.addItem(p)
        if cur:
            self._port_combo.setCurrentText(cur)

    def _toggle_toolbar(self, checked):
        if self._toolbar is not None:
            self._toolbar.setVisible(checked)

    def _toggle_statusbar(self, checked):
        if self._win is not None:
            self._win.statusBar().setVisible(checked)

    # ---- AT 面板模式切换（嵌入 / 独立 / 隐藏）-----------------------
    def _apply_at_mode(self, mode: str):
        """切换 AT 命令面板呈现模式：embedded / detached / hidden。"""
        self._at_mode = mode
        # 更新菜单勾选
        if hasattr(self, '_act_at_embedded') and self._act_at_embedded is not None:
            self._act_at_embedded.setChecked(mode == 'embedded')
            self._act_at_detached.setChecked(mode == 'detached')
            self._act_at_hidden.setChecked(mode == 'hidden')
        # 关闭旧独立窗口
        if mode != 'detached' and self._at_window_qt is not None:
            try:
                dlg = self._at_window_qt._dlg
                if dlg is not None:
                    dlg.close()
                self._at_window_qt.panel._widget = None
            except Exception:
                pass
            self._at_window_qt = None
        # 移除旧嵌入面板。
        # 注意：QSplitter 没有 removeWidget 方法（原实现误用导致
        # AttributeError 被 except 吞掉，旧 widget 留在 splitter 内，
        # 重复切换后新面板宽 0 不显示）。正确做法：setParent(None)
        # 同步从 splitter 摘除，再 deleteLater 销毁。
        if self._at_panel_widget is not None:
            try:
                self._at_panel_widget.setParent(None)
                self._at_panel_widget.deleteLater()
            except Exception:
                pass
            self._at_panel_widget = None
            self._at_panel_qt = None

        if mode == 'embedded':
            self._build_at_embedded()
        elif mode == 'detached':
            self._open_at_window()
        # hidden: 什么都不做

        self._save_cfg_debounced()

    def _build_at_embedded(self):
        """在主 Splitter 右侧嵌入 AT 命令面板。"""
        if self._main_splitter is None:
            return
        from serial_debug.ui.qt_at_cmd_window import AtCmdPanelQt
        initial = self.cfg.get('at_commands', [])
        # 首次启动(at_commands 为空)时自动加载内置默认 AT 命令列表
        if not initial:
            try:
                from serial_debug.resources import common_at as _ca
                import json as _json
                _path = os.path.join(os.path.dirname(_ca.__file__), 'common_at.json')
                with open(_path, encoding='utf-8') as _f:
                    _data = _json.load(_f)
                if isinstance(_data, list):
                    initial = _data
                    self.cfg['at_commands'] = initial
                    config.save(self.cfg)
            except Exception:
                pass

        def _on_change(cmds: list):
            try:
                self.cfg['at_commands'] = cmds
                config.save(self.cfg)
            except Exception:
                pass

        self._at_panel_qt = AtCmdPanelQt(
            send_callback=self._send_cmd_external,
            initial_cmds=initial,
            on_change=_on_change)
        self._at_panel_widget = self._at_panel_qt._build(parent=self._main_splitter)
        self._main_splitter.addWidget(self._at_panel_widget)
        # 设置 splitter 初始比例：日志 70% : AT 30%
        total = self._main_splitter.width() or 1000
        self._main_splitter.setSizes([int(total * 0.7), int(total * 0.3)])

    # ---- 发送 / 日志显示 ---------------------------------------------
    def _on_send_clicked(self):
        if self._cmd_edit is None:
            return
        cmd = self._cmd_edit.text()
        if not cmd:
            return
        if not self._send_cmd(cmd):
            return
        self._cmd_edit.clear()

    def _send_cmd(self, cmd: str) -> bool:
        """发送一条命令到串口。返回 True=已发送，False=未连接。

        同时把命令回显到日志（带 → 前缀和时间戳转换），设置 pending_cmd
        等待响应。供命令输入框和 AT 命令面板共用。
        """
        if not cmd:
            return False
        if not self.backend.is_open:
            if self._status_lbl is not None:
                self._status_lbl.setText('未连接，无法发送')
            self._dot_state = 'wait'
            self._update_status()
            return False
        self._append_log(f'{self._ts_prefix_if_needed(cmd)}→ {cmd}\n',
                         tag='send')
        self.pending_cmd = cmd
        self.pending_ts = time.time()
        self.backend.send(cmd, append_crlf=self.append_crlf)
        return True

    # 别名供 AT 命令面板调用（语义更明确）
    _send_cmd_external = _send_cmd

    def _on_clear_clicked(self):
        if self._log_edit is not None:
            self._log_edit.clear()

    def _on_crlf_toggled(self, state):
        self.append_crlf = bool(state)
        self._save_cfg_debounced()

    def _on_autoscroll_toggled(self, state):
        self.auto_scroll = bool(state)

    def _on_ts_convert_toggled(self, state):
        self.ts_convert = bool(state)
        self._save_cfg_debounced()

    def _on_raw_display_toggled(self, state):
        """切换原始数据显示模式。

        开启：_drain 把 rx_queue 的 ('line', text) 直接 _append_log(text, 'log')，
        不走 _route_line（不解析 LOG_TS、不识别响应、不过滤）。
        关闭：恢复解析模式，所有行重走 _route_line。
        落盘 log_writer 在两种模式下都正常工作。
        """
        prev = self.raw_display
        self.raw_display = bool(state)
        self._save_cfg_debounced()
        # 给用户一条提示，避免误以为没生效
        if prev != self.raw_display and self._log_edit is not None:
            tag = 'note'
            msg = ('[原始模式开启] 串口收到的行原样显示，不解析时间戳/不识别响应\n'
                   if self.raw_display
                   else '[原始模式关闭] 恢复解析模式（时间戳转换 + 响应识别 + 筛选）\n')
            try:
                self._append_log(msg, tag=tag)
            except Exception:
                # 提示失败不影响功能，记一下
                from serial_debug.infra.error_log import log_exc
                log_exc('debug', f'{__file__}:_on_raw_display_toggled append tip failed', None)

    def _on_scroll(self, val):
        """用户上滚时关闭自动滚动（参照 tkinter 版 _check_scroll）。

        注意：只在用户上滚时关闭 auto_scroll，不在滚到底时自动开启。
        开启 auto_scroll 由用户 checkbox 或 _append_log 末尾的 setValue 触发。
        """
        if self._log_edit is None:
            return
        if self._scroll_suppress:
            return
        sb = self._log_edit.verticalScrollBar()
        # 用户上滚（距底部远）→关闭自动滚动
        if sb.maximum() - val > sb.singleStep() * 3:
            self.auto_scroll = False

    # ---- drain（QTimer 替代 root.after）------------------------------
    def _drain(self):
        batch: list[tuple[str, str]] = []
        raw_batch: list[str] = []  # 原始模式：纯文本，不走 _route_line
        status_update = None
        error_msg = None
        closed = False
        had_pending = self.pending_cmd is not None
        raw_mode = self.raw_display
        try:
            while True:
                kind, payload = self.backend.rx_queue.get_nowait()
                if kind == 'line':
                    if raw_mode:
                        # 原始模式：串口收到的行原样追加，不解析 / 不识别响应 / 不过滤
                        # 仍走 log_writer 落盘，确保开机日志可追溯
                        raw_batch.append(payload)
                    else:
                        r = self._route_line(payload)
                        if r is not None:
                            batch.append(r)
                elif kind == 'status':
                    status_update = payload
                elif kind == 'error':
                    error_msg = payload
                elif kind == 'closed':
                    closed = True
        except queue.Empty:
            pass
        except Exception as e:
            # 教训 5：裸 except Exception: pass 会吞 NameError 等故障现场
            from serial_debug.infra.error_log import log_exc
            log_exc('warning', f'{__file__}:_drain loop failed', e)

        if batch:
            self._append_batch(batch)
        if raw_batch:
            self._append_raw_batch(raw_batch)

        if error_msg is not None:
            self._status_lbl.setText(error_msg)
            self._dot_state = 'err'
        elif status_update is not None:
            level, msg = status_update
            self._status_lbl.setText(msg)
            self._dot_state = 'ok' if level == 'info' else 'err'
            self._connected_label = msg
        if closed:
            self._connect_btn.setText('连接')
            if self._connect_icon is not None:
                self._connect_btn.setIcon(self._connect_icon)
            self._connected_label = '连接已断开'
            self._status_lbl.setText(self._connected_label)
            self._dot_state = 'idle'

        # 响应超时检查
        if self.pending_cmd and (time.time() - self.pending_ts) > RESP_TIMEOUT:
            self._append_log('         ← (无响应)\n', tag='note')
            self.pending_cmd = None

        # 等待响应状态
        if self.pending_cmd and not closed:
            elapsed_ms = int((time.time() - self.pending_ts) * 1000)
            self._status_lbl.setText(f'等待响应中... {elapsed_ms}ms')
            self._dot_state = 'wait'
        elif had_pending and not self.pending_cmd and not closed:
            self._status_lbl.setText(self._connected_label)
            self._dot_state = 'ok' if self.backend.is_open else 'idle'

        self._update_status()

    def _route_line(self, line: str) -> tuple[str, str] | None:
        """行路由：判定响应/日志，配对 pending_cmd，加时间戳前缀。"""
        line = line.rstrip('\r\n')
        if not line:
            return None
        # 时间戳前缀
        prefix = self._ts_prefix_if_needed(line)
        # 响应判定
        if RESP_RE.match(line):
            tag = 'resp'
            self.pending_cmd = None
        elif line.startswith('→'):
            tag = 'send'
        else:
            tag = 'log'
            # 筛选：只对周期日志行生效；发送/响应行始终显示
            if (self._filter_enabled
                    and self._filter_compiled is not None
                    and not self._filter_compiled.search(line)):
                return None
        return (f'{prefix}{line}\n', tag)

    def _ts_prefix_if_needed(self, line: str) -> str:
        """行首时间戳转可读时间前缀（如果开启 ts_convert 且匹配）。

        复用 core.log_parser._LOG_TS_RE 与日志查看器 _convert_ts 的算法（DRY）：
        - 13 位毫秒时间戳（如 1788418270935）：整数即毫秒
        - 10~12 位秒级时间戳（如 1788418270 或 1788418270.935）：
          整数即秒，可选小数部分作毫秒（取前 3 位，不足补零）
        输出 [MM-DD HH:MM:SS.mmm] 前缀（含日期，北京时间 UTC+8），
        不依赖系统时区/tzdata（见 BEIJING_TZ 注释）。
        """
        if not self.ts_convert:
            return ''
        m = _LOG_TS_RE.match(line)
        if not m:
            return ''
        digits = m.group(1)
        frac = m.group(2)
        try:
            num = int(digits)
        except ValueError:
            return ''
        if len(digits) == 13:
            # 13 位毫秒时间戳：整数本身即毫秒
            seconds = num // 1000
            ms = num % 1000
        else:
            # 10~12 位秒级时间戳：小数部分即毫秒（取前 3 位，不足补零）
            seconds = num
            ms = int(frac[:3].ljust(3, '0')) if frac else 0
        dt = datetime.fromtimestamp(seconds, tz=BEIJING_TZ)
        return dt.strftime('[%m-%d %H:%M:%S.') + f'{ms:03d}] '

    def _append_batch(self, batch: list[tuple[str, str]]):
        for text, tag in batch:
            self._append_log(text, tag)

    def _append_raw_batch(self, raw_batch: list[str]) -> None:
        """原始模式：把串口收到的行原样追加到日志区。

        - 不走 _route_line：无时间戳前缀、无响应分类、无筛选
        - 仍走 log_writer 落盘（_append_log 内部已处理）
        - 用 core.raw_renderer.format_raw_line 归一化行尾与控制字符
        - tag 一律 'log'：原始模式下响应/日志同色，保持"收到什么显示什么"
        """
        from serial_debug.core.raw_renderer import format_raw_line
        for line in raw_batch:
            try:
                text = format_raw_line(line)
            except Exception as e:
                # format_raw_line 不会主动抛，但调用方传非 str 时防御
                from serial_debug.infra.error_log import log_exc
                log_exc('debug', f'{__file__}:_append_raw_batch format failed line={line!r}', e)
                text = (line if isinstance(line, str) else str(line)) + '\n'
            self._append_log(text, tag='log')

    def _append_log(self, text: str, tag: str = 'log'):
        """追加一段日志，按 tag 着色。

        参照 tkinter 版 _append 的逻辑：
          1. insert 到文档末尾
          2. _trim() 从顶部删除旧行
          3. auto_scroll 时滚到底部
        """
        if self.log_writer is not None:
            try:
                self.log_writer.put(text)
            except Exception:
                pass
        if self._log_edit is None:
            return
        from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
        t = themes.THEMES.get(self._theme_name_resolved,
                              themes.THEMES['dark'])
        color_map = {
            'send': t.get('accent', '#569cd6'),
            'resp': t.get('log_resp', '#4ec9b0'),
            'log': t.get('fg', '#cccccc'),
            'note': t.get('muted', '#888888'),
            'error': t.get('status_err', '#f48771'),
        }
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color_map.get(tag, color_map['log'])))
        doc = self._log_edit.document()
        # 1. 在文档末尾追加文本（用独立 cursor，不依赖 widget 的 cursor 位置）
        cursor = QTextCursor(doc)
        try:
            cursor.movePosition(QTextCursor.MoveOperation.End)
        except AttributeError:
            cursor.movePosition(QTextCursor.End)
        cursor.insertText(text, fmt)
        # 2. 限制行数：从顶部一次性删除旧行（参照 tkinter _trim）
        if doc.blockCount() > MAX_LINES:
            excess = doc.blockCount() - MAX_LINES
            self._scroll_suppress = True
            try:
                trim_cursor = QTextCursor(doc)
                # 选中从文档开头到第 excess 行末尾
                block = doc.firstBlock()
                for _ in range(excess - 1):
                    block = block.next()
                trim_cursor.setPosition(doc.firstBlock().position())
                trim_cursor.setPosition(block.position() + block.length(),
                                        QTextCursor.MoveMode.KeepAnchor)
                trim_cursor.removeSelectedText()
            finally:
                self._scroll_suppress = False
        # 3. auto_scroll 时滚到底部
        if self.auto_scroll:
            self._scroll_suppress = True
            try:
                self._log_edit.verticalScrollBar().setValue(
                    self._log_edit.verticalScrollBar().maximum())
            finally:
                self._scroll_suppress = False

    def _update_status(self):
        if self._status_dot is None:
            return
        try:
            self._status_dot.set_state(self._dot_state,
                                      self._theme_name_resolved)
        except Exception:
            pass

    def _apply_theme_to_log(self):
        """主题切换后重新着色日志区背景。"""
        if self._log_edit is None:
            return
        t = themes.THEMES.get(self._theme_name_resolved,
                              themes.THEMES['dark'])
        self._log_edit.setStyleSheet(
            f'background-color: {t.get("panel_bg", t.get("bg", "#1e1e1e"))};'
            f'color: {t.get("fg", "#cccccc")};')
        self._update_status()

    # ---- 主题菜单（任务3）----
    def _apply_theme(self, theme_name: str, pref: str | None = None):
        """应用具体主题 + 可选更新模式，持久化到 config。

        :param theme_name: 具体主题名（dark/monokai/solarized_dark/...）
        :param pref: 新模式 auto/light/dark；None 表示不改模式
        """
        self.theme_name = theme_name
        self._theme_name_resolved = theme_name
        if pref is not None:
            self.theme_pref = pref
        # 持久化：模式 + 对应深浅的 specific
        try:
            themes.save_pref(self.theme_pref)
            kind = themes.THEME_KIND.get(theme_name)
            if kind:
                themes.save_specific(kind, theme_name)
        except Exception:
            pass
        from serial_debug.ui import qt_theme
        qt_theme.apply_qss(self._app, theme_name)
        self._apply_theme_to_log()
        # 同步嵌入的日志查看器窗口：它的筛选面板/Tab 编辑器/高亮色
        # 基于 lv._theme 自绘，不通知的话客户区会停留在旧浅色
        # （全局 QSS 只能覆盖普通控件，盖不住这些 setStyleSheet 的局部样式）。
        if self._log_viewer_win is not None:
            try:
                self._log_viewer_win.apply_theme(theme_name)
            except Exception:
                pass
        self._save_cfg_debounced()
        # 同步菜单勾选
        self._sync_theme_menu()

    def _start_theme_watch(self):
        """启动 5 秒轮询：检测 config 主题变化 + 跟随系统深浅变化。

        - config 变化：跨进程联动（子进程也会读 config 跟随，但主程序自身
          需主动检测，因为主程序不收外部信号）
        - 跟随系统实时跟随：pref='auto' 时检测 detect_system_theme() 变化，
          系统切深浅即重新 resolve+apply（QSS 不会自动跟随系统，需主动 apply）。
          apply 后写 config 让子进程跟随（pref 仍是 'auto' 不改，子进程各自检测）。
        """
        from PySide6.QtCore import QTimer
        # 记住上次检测到的系统深浅，避免无变化时重复 apply
        self._last_system_kind = self._detect_system_kind()
        self._theme_watch_timer = QTimer(self._win)
        self._theme_watch_timer.setInterval(5000)
        self._theme_watch_timer.timeout.connect(self._check_theme_changed)
        self._theme_watch_timer.start()
        # Qt 原生深浅变化信号（v1.4.1）：桌面切深浅时 styleHints 发
        # colorSchemeChanged，无需等 5 秒轮询。offscreen 等平台给 Unknown
        # 时不连接（信号不触发也无害，轮询兜底）。
        try:
            from PySide6.QtCore import Qt as _Qt
            sh = self._app.styleHints()
            if sh.colorScheme() != _Qt.ColorScheme.Unknown:
                sh.colorSchemeChanged.connect(self._on_scheme_changed)
        except Exception:
            pass

    def _detect_system_kind(self) -> str | None:
        """检测系统深浅：优先 Qt styleHints（桌面原生，v1.4.1），失败回退
        gsettings（themes.detect_system_theme）。都失败返回 None。"""
        try:
            from PySide6.QtCore import Qt as _Qt
            scheme = self._app.styleHints().colorScheme()
            if scheme == _Qt.ColorScheme.Dark:
                return 'dark'
            if scheme == _Qt.ColorScheme.Light:
                return 'light'
        except Exception:
            pass
        try:
            return themes.detect_system_theme()
        except Exception:
            return None

    def _on_scheme_changed(self, scheme):
        """styleHints.colorSchemeChanged 回调：实时跟随系统深浅（auto 模式）。"""
        try:
            cfg_pref = self.theme_pref
            if cfg_pref != 'auto':
                return
            kind = 'dark' if scheme.name == 'Dark' else (
                'light' if scheme.name == 'Light' else None)
            if kind is None or kind == self._last_system_kind:
                return
            self._last_system_kind = kind
            new_theme = themes.load_specific(kind)
            if new_theme != self.theme_name:
                self._apply_theme(new_theme, pref='auto')
        except Exception as e:
            from serial_debug.infra.error_log import log_exc
            log_exc('warning', 'qt_app: _on_scheme_changed failed', e)

    def _check_theme_changed(self):
        """检查 config 主题 + 系统深浅变化，必要时 apply。

        - 检测 config.theme_pref 变化（跨进程：子进程/外部改 config 时主程序跟随）
        - pref='auto' 时额外检测 detect_system_theme() 变化（跟随系统实时跟随）
        - apply 走完整 _apply_theme 链路（QSS + 日志区 + 菜单 + 持久化）
        """
        from serial_debug.infra import config
        from serial_debug.infra.error_log import log_exc
        try:
            cfg = config.load()
            pref = cfg.get('theme_pref', 'auto')
            expected = themes.resolve(pref)
            # 1) config/pref 变化（跨进程联动）
            if expected != self.theme_name:
                self._apply_theme(expected, pref=pref)
                # apply 后刷新系统深浅记忆，避免下一轮误判
                try:
                    self._last_system_kind = themes.detect_system_theme()
                except Exception as e:
                    log_exc('debug', 'qt_app: refresh _last_system_kind failed', e)
                return
            # 2) 跟随系统模式：系统深浅变化时重新 resolve+apply
            if pref == 'auto':
                sys_kind = self._detect_system_kind()
                if sys_kind is not None and sys_kind != self._last_system_kind:
                    self._last_system_kind = sys_kind
                    new_theme = themes.resolve('auto')
                    if new_theme != self.theme_name:
                        # pref 保持 'auto'，只 apply 具体主题；_apply_theme 会
                        # 持久化 specific，子进程读 config 也会各自检测系统跟随
                        self._apply_theme(new_theme, pref='auto')
        except Exception as e:
            log_exc('warning', 'qt_app: _check_theme_changed failed', e)

    def _on_theme_pref_selected(self, pref: str):
        """模式组选择：跟随系统/浅色/深色 → 解析具体主题应用。"""
        specific = themes.resolve(pref)
        self._apply_theme(specific, pref=pref)

    def _on_theme_specific_selected(self, theme_name: str):
        """主题组选择：具体主题 → 应用，并更新对应深浅的 specific。"""
        kind = themes.THEME_KIND.get(theme_name)
        if kind is None:
            return
        # 选主题即用户意图明确：选浅色主题 → 浅色模式，选深色主题 → 深色
        # 模式（含 auto 模式下，否则用户在系统深色时选浅色主题没反应）。
        # 仅当所选主题 kind 与当前模式不一致时才改模式。
        new_pref = self.theme_pref
        if self.theme_pref != kind:
            new_pref = kind
        self._apply_theme(theme_name, pref=new_pref)

    def _build_theme_menu(self, parent_menu, parent_widget):
        """在 parent_menu 下加「主题」子菜单，含模式组 + 主题组。

        :param parent_menu: 父 QMenu（如 m_view）
        :param parent_widget: menu 的 parent（self._win）
        :return: 创建的 QMenu（供外部引用）
        """
        from PySide6.QtGui import QActionGroup
        m_theme = parent_menu.addMenu('主题')

        # 模式组：跟随系统 / 浅色 / 深色
        mode_grp = QActionGroup(m_theme)
        mode_grp.setExclusive(True)
        self._theme_mode_actions = {}
        for pref, label in (('auto', '跟随系统'),
                            ('light', '浅色'),
                            ('dark', '深色')):
            act = m_theme.addAction(label)
            act.setCheckable(True)
            act.setActionGroup(mode_grp)
            act.triggered.connect(lambda _checked=False, p=pref:
                                   self._on_theme_pref_selected(p))
            self._theme_mode_actions[pref] = act
        m_theme.addSeparator()

        # 主题组：内置 6 套 + VSCode 导入主题（若有）
        theme_grp = QActionGroup(m_theme)
        theme_grp.setExclusive(True)
        self._theme_specific_actions = {}
        for name, label in themes.THEME_DISPLAY:
            act = m_theme.addAction(label)
            act.setCheckable(True)
            act.setActionGroup(theme_grp)
            act.triggered.connect(lambda _checked=False, n=name:
                                   self._on_theme_specific_selected(n))
            self._theme_specific_actions[name] = act
        # VSCode 已安装主题（v1.4.0）：运行时注册，菜单追加在分隔线后
        try:
            from serial_debug.ui import vscode_themes
            vscode_themes.register_vscode_themes(themes)
            vs_names = [n for n in themes.THEMES if n.startswith('vscode:')]
            if vs_names:
                m_theme.addSeparator()
                for name in vs_names:
                    act = m_theme.addAction(name)
                    act.setCheckable(True)
                    act.setActionGroup(theme_grp)
                    act.triggered.connect(
                        lambda _checked=False, n=name:
                            self._on_theme_specific_selected(n))
                    self._theme_specific_actions[name] = act
        except Exception:
            pass
        self._sync_theme_menu()
        return m_theme

    def _open_theme_prefs_dialog(self):
        """设置对话框：跟随系统模式下的默认深色/浅色主题（v1.4.0）。

        对应 config 的 theme_specific_dark / theme_specific_light；
        下拉含内置主题 + VSCode 导入主题（按深浅分组过滤）。
        """
        from PySide6.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox,
            QDialogButtonBox, QLabel)

        # 确保已注册 VSCode 主题（可能用户从未开过主题菜单）
        try:
            from serial_debug.ui import vscode_themes
            vscode_themes.register_vscode_themes(themes)
        except Exception:
            pass

        dlg = QDialog(self._win)
        dlg.setWindowTitle('跟随系统默认主题')
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(
            '选择"跟随系统"模式下，系统深色/浅色时各自使用的主题。\n'
            '在主题菜单里直接选某个主题也会更新对应深浅的默认。'))
        form = QFormLayout()
        combos = {}
        for kind, label in (('dark', '系统深色时使用'),
                            ('light', '系统浅色时使用')):
            combo = QComboBox()
            names = [n for n, t in themes.THEMES.items()
                     if t.get('kind', themes.THEME_KIND.get(n)) == kind]
            # 内置主题在前（THEME_DISPLAY 顺序），VSCode 在后
            order = [n for n, _ in themes.THEME_DISPLAY if n in names]
            order += sorted(n for n in names if n not in order)
            for n in order:
                combo.addItem(n)
            cur = themes.load_specific(kind)
            if cur in order:
                combo.setCurrentText(cur)
            combos[kind] = combo
            form.addRow(label, combo)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        if dlg.exec() != QDialog.Accepted:
            return
        for kind, combo in combos.items():
            themes.save_specific(kind, combo.currentText())
        # 立即按当前模式重解析应用（auto 时马上看到效果；fixed 模式不影响）
        try:
            self._apply_theme(themes.resolve(self.theme_pref),
                              pref=self.theme_pref)
        except Exception:
            pass

    def _sync_theme_menu(self):
        """根据当前 theme_pref + theme_name 同步菜单勾选。"""
        pref = getattr(self, 'theme_pref', 'auto')
        name = getattr(self, 'theme_name', 'dark')
        for p, act in getattr(self, '_theme_mode_actions', {}).items():
            act.setChecked(p == pref)
        for n, act in getattr(self, '_theme_specific_actions', {}).items():
            act.setChecked(n == name)

    # ---- 菜单动作 -----------------------------------------------------
    def _open_qt_monitor(self):
        """启动数据监视窗口子进程（避免双事件循环冲突）。

        用 sys.executable + 环境变量 SERIAL_DEBUG_QT_PILOT=1 走 main()
        里的 QtMonitorWindow 路径。

        命令构造按 sys.frozen 区分：
          - 打包版（PyInstaller，sys.frozen=True）：sys.executable 是二进制
            自身，启动它会跑 main()，读环境变量走对应路径，不能再加 -m
            （bootloader 不识别 -m）。
          - 源码版（uv run python -m serial_debug，sys.frozen=False）：
            sys.executable 是 .venv/bin/python3，必须加 -m serial_debug 才会
            跑 main()；裸 python3 启动后不读环境变量、瞬间退出，子窗口打不开。
        """
        import subprocess
        env = dict(os.environ)
        env['SERIAL_DEBUG_QT_PILOT'] = '1'
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable]
        else:
            cmd = [sys.executable, '-m', 'serial_debug']
        try:
            subprocess.Popen(cmd, env=env)
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self._win, '启动失败', str(e))

    def _open_at_window(self):
        """打开 AT 命令面板（独立非模态窗口）。"""
        # 如果已有独立窗口，直接激活
        if self._at_window_qt is not None:
            try:
                dlg = self._at_window_qt._dlg
                if dlg is not None and dlg.isVisible():
                    dlg.activateWindow()
                    dlg.raise_()
                    return
            except Exception:
                pass
        from serial_debug.ui.qt_at_cmd_window import AtCmdWindowQt
        initial = self.cfg.get('at_commands', [])
        # 首次启动(at_commands 为空)时自动加载内置默认 AT 命令列表
        if not initial:
            try:
                from serial_debug.resources import common_at as _ca
                import json as _json
                _path = os.path.join(os.path.dirname(_ca.__file__), 'common_at.json')
                with open(_path, encoding='utf-8') as _f:
                    _data = _json.load(_f)
                if isinstance(_data, list):
                    initial = _data
                    self.cfg['at_commands'] = initial
                    config.save(self.cfg)
            except Exception:
                pass

        def _on_change(cmds: list):
            try:
                self.cfg['at_commands'] = cmds
                config.save(self.cfg)
            except Exception:
                pass

        self._at_window_qt = AtCmdWindowQt(
            send_callback=self._send_cmd_external,
            initial_cmds=initial,
            on_change=_on_change)
        dlg = self._at_window_qt._build(parent=self._win)
        # 恢复几何
        try:
            from PySide6.QtCore import QByteArray
            geo_hex = self.cfg.get('qt_at_geometry', '')
            if geo_hex:
                ba = QByteArray.fromHex(bytes(geo_hex, 'ascii'))
                dlg.restoreGeometry(ba)
        except Exception:
            pass
        # 关闭时保存几何
        def _on_close(event):
            try:
                self.cfg['qt_at_geometry'] = dlg.saveGeometry().data().hex()
                config.save(self.cfg)
            except Exception:
                pass
            event.accept()
        dlg.closeEvent = _on_close
        dlg.show()

    # ---- 筛选 / 日志落盘 / 日志查看器（Stage 4.3-4.4）----------------
    def _on_filter_enable_toggled(self, state):
        self._filter_enabled = bool(state)
        self._save_cfg_debounced()

    def _on_filter_committed(self):
        """用户在筛选框回车或失焦：重新编译正则。"""
        if self._filter_edit is None:
            return
        pat = self._filter_edit.text().strip()
        self._filter_pattern = pat
        if pat:
            try:
                self._filter_compiled = re.compile(pat)
            except re.error as e:
                self._filter_compiled = None
                if self._status_lbl is not None:
                    self._status_lbl.setText(f'筛选正则错误: {e}')
        else:
            self._filter_compiled = None
        self._save_cfg_debounced()

    def _on_log_btn_clicked(self):
        if self.log_writer is not None:
            self._stop_log_writer()
        else:
            self._start_log_writer()

    def _start_log_writer(self):
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        from serial_debug.core.log_writer import LogWriter
        # 默认目录：上次保存路径所在目录，否则用户家目录
        if self.log_path:
            default_path = self.log_path
        else:
            default_path = os.path.expanduser('~/serial_debug.log')
        path, _ = QFileDialog.getSaveFileName(
            self._win, '选择日志落盘文件', default_path,
            '所有文件 (*);;日志与文本 (*.txt *.log *.md *.csv *.json)')
        if not path:
            return
        lw = LogWriter(path)
        if not lw.start():
            QMessageBox.critical(self._win, '日志落盘失败',
                                 lw.error or '无法打开文件')
            return
        self.log_writer = lw
        self.log_path = path
        if self._log_btn is not None:
            self._log_btn.setText('停止落盘')
        if self._log_status is not None:
            self._log_status.setText(f'落盘中: {os.path.basename(path)}')
        self._save_cfg_debounced()

    def _stop_log_writer(self):
        if self.log_writer is None:
            return
        try:
            self.log_writer.stop()
        except Exception:
            pass
        self.log_writer = None
        if self._log_btn is not None:
            self._log_btn.setText('日志落盘…')
        if self._log_status is not None:
            self._log_status.setText('已停止')

    # ---- 日志查看器集成模式（v1.3.0）-----------------------------------
    def _apply_log_mode(self, mode: str):
        """切换日志查看器模式：embedded（集成 Tab）/ detached（独立窗口）。

        embedded：中央 QTabWidget 显示两页（若当前是独立模式则现场构建）。
        detached：移除日志 Tab，恢复 splitter 为中央控件，日志查看器
        走子进程独立启动。选择持久化到 config['log_embedded']。
        """
        want_embedded = (mode == 'embedded')
        if want_embedded == self._log_embedded:
            self._sync_log_mode_actions()
            return
        win = self._win
        if win is None:
            return
        if want_embedded:
            try:
                from PySide6.QtWidgets import QTabWidget
                from serial_debug.ui.qt_log_viewer_window import QtLogViewerWindow
                tabs = QTabWidget()
                tabs.setDocumentMode(True)
                tabs.addTab(self._main_splitter, '串口调试')
                lv = QtLogViewerWindow(theme_name=self.theme_name)
                self._log_viewer_win = lv
                tabs.addTab(lv, '日志查看器')
                self._central_tabs = tabs
                win.setCentralWidget(tabs)
                self._log_embedded = True
                # 筛选/搜索 DockWidget 属于日志窗口（QMainWindow），非顶层
                # 嵌入时 Qt 不渲染它们 → 与独立窗口功能不一致。转挂到主
                # 窗口（Qt 会 re-parent），筛选面板出现在主窗口右侧，功能
                # 与独立日志查看器完全相同。独立模式时归还（见 else 分支）。
                self._rehost_log_docks(win)
            except Exception as e:
                sys.stderr.write(f'日志查看器嵌入失败: {e}\n')
        else:
            # 切独立：先把 DockWidget 还给日志窗口，再关闭嵌入实例
            # （释放后台线程），最后还原中央控件
            if self._log_viewer_win is not None:
                self._rehost_log_docks(self._log_viewer_win)
                try:
                    self._log_viewer_win.close()
                except Exception:
                    pass
                self._log_viewer_win = None
            self._central_tabs = None
            win.setCentralWidget(self._main_splitter)
            self._log_embedded = False
        self._sync_log_mode_actions()
        cfg = config.load()
        cfg['log_embedded'] = self._log_embedded
        try:
            config.save(cfg)
        except Exception:
            pass

    def _rehost_log_docks(self, host):
        """把日志查看器的筛选/搜索 DockWidget 重挂到 host（QMainWindow）。

        嵌入模式：host=主窗口（dock 在主窗口右侧/顶部显示，功能同独立窗口）；
        独立模式：host=日志窗口自身（还原归属）。QMainWindow.addDockWidget
        会自动 re-parent dock，无需手动 setParent。
        """
        lv = self._log_viewer_win
        if lv is None or host is None:
            return
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QMainWindow
        if not isinstance(host, QMainWindow):
            return
        for panel, area in (
                (getattr(lv, '_filter_panel', None), Qt.RightDockWidgetArea),
                (getattr(lv, '_global_search', None), Qt.TopDockWidgetArea)):
            if panel is None:
                continue
            try:
                host.addDockWidget(area, panel)
            except Exception:
                pass

    def _sync_log_mode_actions(self):
        """同步视图菜单里日志查看器模式的勾选状态。"""
        if getattr(self, '_act_log_embedded', None) is None:
            return
        self._act_log_embedded.setChecked(self._log_embedded)
        self._act_log_detached.setChecked(not self._log_embedded)

    def _switch_to_log_tab(self):
        """集成模式下切到日志查看器 Tab；返回是否成功。"""
        if (self._central_tabs is not None
                and self._log_viewer_win is not None):
            idx = self._central_tabs.indexOf(self._log_viewer_win)
            if idx >= 0:
                self._central_tabs.setCurrentIndex(idx)
                return True
        return False

    def _open_pending_files(self):
        """文件关联启动：把待打开文件加载到嵌入日志查看器并切 Tab。

        集成模式：直接 open_file + 切 Tab；独立模式（log_embedded=False
        或嵌入构建失败）：沿用原子进程路径，把文件交给独立日志查看器。
        """
        files = self._pending_open_files
        self._pending_open_files = []
        if not files:
            return
        # 文件关联启动默认走集成日志查看器（Tab 内打开，筛选/数据监视等功能
        # 与独立窗口一致）。独立模式下现场切到 embedded 再打开；仅当切换失败
        # （嵌入构建异常）才退回子进程独立窗口路径。
        if not self._log_embedded:
            self._apply_log_mode('embedded')
        if self._log_embedded and self._log_viewer_win is not None:
            for p in files:
                try:
                    self._log_viewer_win.open_file(p)
                except Exception as e:
                    sys.stderr.write(f'打开文件失败 {p}: {e}\n')
            self._switch_to_log_tab()
        else:
            # 嵌入失败兜底：子进程独立日志查看器
            import subprocess
            env = dict(os.environ)
            env['SERIAL_DEBUG_LOG_VIEWER'] = '1'
            if getattr(sys, 'frozen', False):
                cmd = [sys.executable, *files]
            else:
                cmd = [sys.executable, '-m', 'serial_debug',
                       '--view', *files]
            try:
                subprocess.Popen(cmd, env=env)
            except Exception as e:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.critical(self._win, '打开文件失败', str(e))

    def _open_log_viewer(self):
        """打开日志查看器：集成模式下切 Tab，独立模式子进程启动（单实例）。

        用 QLocalSocket 检查是否已有日志查看器实例在运行：
          - 已有实例：发送 IPC 消息激活已有实例（不启动新进程）
          - 无实例：subprocess.Popen 启动新进程

        用 sys.executable + 环境变量 SERIAL_DEBUG_LOG_VIEWER=1 走 main()
        里的 _run_log_viewer_only([]) 路径，子进程内启动 QtLogViewerWindow
        （PySide6 + QPlainTextEdit + QTabWidget），与主程序 Qt 路径一致。

        命令构造按 sys.frozen 区分（同 _open_qt_monitor）：
          - 打包版（PyInstaller，sys.frozen=True）：sys.executable 是二进制
            自身，启动它会跑 main()，读环境变量走对应路径，不能再加 -m
            （bootloader 不识别 -m）。
          - 源码版（sys.frozen=False）：sys.executable 是解释器，必须加
            -m serial_debug 才会跑 main()，否则裸解释器瞬间退出子窗口打不开。
        """
        # 先检查是否已有实例在运行
        # 集成模式：日志查看器已嵌入主窗口 Tab，直接切换，不启动子进程
        if self._log_embedded and self._switch_to_log_tab():
            return
        try:
            from PySide6.QtNetwork import QLocalSocket
            _IPC_NAME = 'serial_debug_log_single_instance'
            sock = QLocalSocket()
            sock.connectToServer(_IPC_NAME)
            if sock.waitForConnected(300):
                # 已有实例：发送空消息激活窗口，不启动新进程
                sock.write(b'\n')
                sock.flush()
                sock.waitForBytesWritten(1000)
                sock.disconnectFromServer()
                return
            sock.close()
        except Exception:
            pass  # IPC 检查失败时降级为启动新进程（兼容无 QtNetwork 环境）
        # 无已有实例：启动新进程
        import subprocess
        env = dict(os.environ)
        env['SERIAL_DEBUG_LOG_VIEWER'] = '1'
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable]
        else:
            cmd = [sys.executable, '-m', 'serial_debug']
        try:
            subprocess.Popen(cmd, env=env)
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self._win, '启动失败', str(e))

    def _show_about(self):
        """关于对话框（v1.4.0）：版本号 + 可折叠的技术栈 / release note。

        release note 按版本从 CHANGELOG.md 解析（打包版读 _internal，
        源码版读仓库根目录），每个版本一个可展开/收起的小节，默认
        只展开当前版本。
        """
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel,
                                       QScrollArea, QWidget, QToolButton)
        from serial_debug import __version__

        dlg = QDialog(self._win)
        dlg.setWindowTitle('关于 EDS')
        dlg.resize(640, 560)
        lay = QVBoxLayout(dlg)

        head = QLabel(f'<h2>EDS</h2><p>嵌入式开发集成工具&nbsp;&nbsp;'
                      f'<b>v{__version__}</b></p>')
        head.setTextFormat(Qt.RichText)
        lay.addWidget(head)

        def _make_section(title: str, body_widget) -> QWidget:
            """折叠小节：QToolButton 箭头 + 可隐藏内容。"""
            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            btn = QToolButton()
            btn.setText(title)
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            btn.setArrowType(Qt.RightArrow)
            btn.setStyleSheet('QToolButton { border: none; font-weight: bold; }')
            body = body_widget
            body.setVisible(False)
            def _toggle(checked):
                body.setVisible(checked)
                btn.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
            btn.toggled.connect(_toggle)
            v.addWidget(btn)
            v.addWidget(body)
            return box

        # 技术栈（可折叠）
        try:
            import PySide6
            stack_text = (f'PySide6: {PySide6.__version__}\n'
                          f'Python: {sys.version.split()[0]}')
        except Exception as e:
            stack_text = f'版本获取失败: {e}'
        from PySide6.QtWidgets import QTextEdit
        stack_body = QTextEdit()
        stack_body.setPlainText(stack_text)
        stack_body.setReadOnly(True)
        stack_body.setMaximumHeight(80)
        stack_body.setFrameShape(QTextEdit.NoFrame)
        lay.addWidget(_make_section('技术栈', stack_body))

        # Release notes（可折叠，每版本一节，当前版本默认展开）
        lay.addWidget(QLabel('<b>版本说明（点击展开）</b>'))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        iv = QVBoxLayout(inner)
        iv.setContentsMargins(0, 0, 0, 0)
        notes = self._load_release_notes()
        if not notes:
            iv.addWidget(QLabel('未找到 CHANGELOG.md，无法显示版本说明。'))
        for ver, date, text in notes:
            body = QTextEdit()
            body.setPlainText(text)
            body.setReadOnly(True)
            body.setFrameShape(QTextEdit.NoFrame)
            # 按内容粗略设高（行数 × 行高，封顶 300）
            n_lines = text.count('\n') + 1
            body.setFixedHeight(min(60 + n_lines * 20, 300))
            title = f'v{ver}（{date}）'
            if ver == __version__:
                title += '　← 当前版本'
            sec = _make_section(title, body)
            iv.addWidget(sec)
            if ver == __version__:
                # 默认展开当前版本
                body.setVisible(True)
                sec.findChild(QToolButton).setChecked(True)
                sec.findChild(QToolButton).setArrowType(Qt.DownArrow)
        iv.addStretch(1)
        inner.setLayout(iv)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        dlg.exec()

    @staticmethod
    def _load_release_notes() -> list[tuple[str, str, str]]:
        """解析 CHANGELOG.md → [(version, date, text), ...]。

        打包版：sys._MEIPASS / _internal 下；源码版：仓库根目录。
        解析失败返回 []（对话框显示占位文案）。
        """
        import os
        import re as _re
        candidates = []
        base = getattr(sys, '_MEIPASS', None)
        if base:
            candidates.append(os.path.join(base, 'CHANGELOG.md'))
        # src/serial_debug/ui/qt_app.py → 上 4 级为仓库根
        here = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        candidates.append(os.path.join(here, 'CHANGELOG.md'))
        text = None
        for c in candidates:
            try:
                with open(c, encoding='utf-8') as f:
                    text = f.read()
                break
            except OSError:
                continue
        if not text:
            return []
        # 按 "## [x.y.z] — date" 分段（Keep a Changelog 格式）
        pat = _re.compile(r'^## \[([0-9][0-9.]*)\]\s*[—-]+\s*(\S+)',
                          _re.M)
        matches = list(pat.finditer(text))
        out = []
        for i, m in enumerate(matches):
            ver, date = m.group(1), m.group(2)
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[m.end():end].strip()
            out.append((ver, date, body))
        return out

    # ---- 配置持久化 ---------------------------------------------------
    def _save_cfg_debounced(self):
        from PySide6.QtCore import QTimer
        if self._save_timer is None:
            self._save_timer = QTimer()
            self._save_timer.setSingleShot(True)
            self._save_timer.timeout.connect(self._save_cfg_now)
        self._save_timer.start(SAVE_DEBOUNCE_MS)

    def _save_cfg_now(self):
        try:
            cfg = config.load()
            if self._port_combo is not None:
                cfg['port'] = self._port_combo.currentText()
            if self._baud_combo is not None:
                try:
                    cfg['baudrate'] = int(self._baud_combo.currentText())
                except Exception:
                    pass
            cfg['append_crlf'] = self.append_crlf
            cfg['ts_convert_enabled'] = self.ts_convert
            cfg['raw_display_enabled'] = self.raw_display
            cfg['theme_pref'] = self.theme_pref
            cfg['bytesize'] = self._bytesize
            cfg['parity'] = self._parity
            cfg['stopbits'] = self._stopbits
            cfg['flow_control'] = self._flow_control
            cfg['filter_pattern'] = self._filter_pattern
            cfg['filter_enabled'] = self._filter_enabled
            cfg['log_path'] = self.log_path
            cfg['at_window_mode'] = self._at_mode
            if self._win is not None:
                cfg['geometry'] = f'{self._win.width()}x{self._win.height()}'
                try:
                    cfg['qt_main_geometry'] = self._win.saveGeometry().data().hex()
                except Exception:
                    pass
            config.save(cfg)
        except Exception:
            pass

    def run(self):
        win = self._create()
        win.show()
        return self._app.exec()


def main():
    app = QtSerialDebugApp()
    sys.exit(app.run())


if __name__ == '__main__':
    main()
