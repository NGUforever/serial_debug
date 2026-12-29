"""应用配置持久化。

存到平台适配的配置目录：
  Linux:   ~/.config/serial_debug/config.json
  macOS:   ~/Library/Application Support/serial_debug/config.json
  Windows: %LOCALAPPDATA%/serial_debug/config.json

包含：
  port, baudrate, append_crlf, auto_scroll, log_path, theme_pref,
  at_commands, filter_pattern, filter_enabled, ts_convert_enabled,
  at_window_mode, geometry, at_geometry
"""
from __future__ import annotations

import json
import os
import sys
import threading


def _config_dir() -> str:
    """返回平台适配的配置目录。"""
    home = os.path.expanduser('~')
    if sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA',
                              os.path.join(home, 'AppData', 'Local'))
        return os.path.join(base, 'serial_debug')
    if sys.platform == 'darwin':
        return os.path.join(home, 'Library', 'Application Support',
                            'serial_debug')
    xdg = os.environ.get('XDG_CONFIG_HOME',
                         os.path.join(home, '.config'))
    return os.path.join(xdg, 'serial_debug')


CONFIG_DIR = _config_dir()
CONFIG_FILE = os.path.join(CONFIG_DIR, 'config.json')

# 默认值，新装机或首次启动用
DEFAULTS = {
    'port': '',
    'baudrate': 921600,
    'append_crlf': False,
    'auto_scroll': True,
    'log_path': '',
    'theme_pref': 'auto',
    'theme_specific_light': 'light',    # 浅色模式下具体主题（6 选 1）
    'theme_specific_dark': 'dark',      # 深色模式下具体主题（6 选 1）
    'at_commands': [],
    'filter_pattern': '',
    'filter_enabled': False,
    'ts_convert_enabled': False,
    'show_at_interactive': True,
    'at_window_mode': 'embedded',   # detached / embedded / hidden
    'geometry': '1100x680',
    'at_geometry': '720x520',
    'font_size': 10,
    # 串口参数
    'bytesize': 8,
    'parity': 'none',     # none / even / odd
    'stopbits': 1,        # 1 / 2
    'flow_control': 'none',   # none / rtscts
    # 监视窗口变量（电机 / BMS / IMU）
    'motor_vars': [],
    'bms_vars': [],
    'imu_vars': [],
    'motor_plots': [],
    'bms_plots': [],
    'imu_plots': [],
    'motor_monitor_geometry': '',
    'bms_monitor_geometry': '',
    'imu_monitor_geometry': '',
    'motor_monitor_mode': 'detached',   # detached / embedded / hidden
    'bms_monitor_mode': 'detached',
    'imu_monitor_mode': 'detached',
    # EDS 默认只启动串口调试助手；日志查看器由工具菜单或文件关联独立打开。
    'log_embedded': False,
    'log_view_last_dir': '',            # 日志查看窗口上次打开目录
    # 监视窗口视图状态（所有 motor/bms/imu 共用，下次打开恢复）
    'monitor_view_toolbar': True,       # 工具栏显隐
    'monitor_view_status': True,        # 状态文本显隐
    'monitor_view_varlist': True,       # 左侧变量列表显隐
    'monitor_mode': '曲线',              # 曲线 / 数据
    'monitor_hover_mode': 'current',    # current / all
    # 日志查看器视图状态
    'log_view_show_toolbar': True,      # 日志查看器工具栏显隐
    'log_view_geometry': '1400x800',    # 日志查看器窗口几何
    'log_view_filter_result_max': 500000,  # 筛选结果行数上限（可配置，默认 50 万）
    'log_view_filter_unlimited': False,    # 筛选结果行数无限制（True 时忽略 spinbox 上限）
    # Qt 监视窗口（Stage 1：多 plot 子图 + 配置持久化）
    'qt_monitor_plots': [],            # list[dict]：每个 plot 的配置
    'qt_monitor_geometry': '',          # 窗口几何（'WxH+X+Y'）
    'qt_monitor_view_toolbar': True,   # 工具栏显隐
    # Qt 监视窗口 Stage 2：变量列表侧栏
    'qt_monitor_vars': [],            # list[dict]：每变量元数据（color/label/y_min/max/warn_min/max）
    'qt_monitor_sidebar_visible': True, # 侧栏显隐
    'qt_monitor_sidebar_width': 260,   # 侧栏宽度（QSplitter 持久化）
    # 数据监视窗口 file dialog 上次目录（分别记忆，避免来回切目录）
    'qt_monitor_last_log_dir': '',       # 打开日志文件
    'qt_monitor_last_import_cfg_dir': '',# 导入曲线图配置
    'qt_monitor_last_export_cfg_dir': '',# 导出曲线图配置
    'qt_monitor_last_csv_dir': '',      # 导出 CSV
    # Qt 主程序
    'qt_main_geometry': '',            # 窗口几何（hex）
    'qt_at_geometry': '',              # AT 面板独立窗口几何（hex）
    # 原始数据显示模式（开机 printf 日志等无 LOG_TS 的纯文本）
    # True：串口收到的行原样追加到日志区，不解析 LOG_TS、不识别响应、不过滤
    # False：正常解析模式（_route_line 走时间戳前缀/响应分类/正则筛选）
    'raw_display_enabled': False,
}


def load() -> dict:
    """读配置，合并默认值；读失败返回 DEFAULTS 副本。"""
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                if k in cfg:
                    cfg[k] = v
    except Exception:
        pass
    return cfg


_save_lock = threading.Lock()


def save(cfg: dict) -> None:
    """原子写配置（临时文件 + rename）。非阻塞，失败静默。"""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        # 只存 DEFAULTS 里已有的字段，避免脏数据
        cleaned = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS}
        tmp = CONFIG_FILE + '.tmp'
        with _save_lock:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(cleaned, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_FILE)
    except Exception:
        pass
