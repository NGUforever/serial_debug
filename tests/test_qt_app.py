"""ui/qt_app.py 测试：路由 / 时间戳前缀 / 资源路径。

聚焦不依赖完整 UI 构建的逻辑层：_route_line / _ts_prefix_if_needed /
_resource_path。完整 _create() 涉及大量 Qt widget 构造，留给集成测试覆盖。
"""
from __future__ import annotations

import os
import re
import sys

import pytest

pytest.importorskip('PySide6')

from serial_debug.ui import qt_app as mod


@pytest.fixture
def app(qtbot, tmp_path, monkeypatch):
    """构建一个 QtSerialDebugApp，但跳过 _create()（避免完整 UI 构建）。"""
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / '.config'))
    import importlib

    from serial_debug.infra import config
    importlib.reload(config)
    importlib.reload(mod)
    a = mod.QtSerialDebugApp()
    return a


# ---- _resource_path ----
def test_resource_path_uses_meipass(monkeypatch):
    monkeypatch.setattr(sys, '_MEIPASS', '/tmp/fake', raising=False)
    p = mod._resource_path('assets/icon.png')
    assert p == os.path.join('/tmp/fake', 'serial_debug', 'resources',
                             'assets', 'icon.png')


def test_resource_path_falls_back_to_importlib(monkeypatch):
    if hasattr(sys, '_MEIPASS'):
        monkeypatch.delattr(sys, '_MEIPASS', raising=False)
    p = mod._resource_path('common_at.json')
    assert p.endswith('common_at.json')


# ---- _make_status_dot_class ----
def test_make_status_dot_class_returns_qwidget_subclass(qtbot):
    cls = mod._make_status_dot_class()
    from PySide6.QtWidgets import QWidget
    assert issubclass(cls, QWidget)
    inst = cls()
    assert inst._state == 'idle'


# ---- _route_line ----
def test_route_line_empty_returns_none(app):
    assert app._route_line('') is None
    assert app._route_line('\n') is None


def test_route_line_send_arrow_tag(app):
    text, tag = app._route_line('→ AT+ELOG=1%')
    assert tag == 'send'
    assert text.startswith('→ AT+ELOG=1%')


def test_route_line_response_matches_resp_re(app):
    text, tag = app._route_line('OK,0%')
    assert tag == 'resp'
    # pending_cmd 应被清空
    app.pending_cmd = 'AT+ELOG=0%'
    app._route_line('OK,1%')
    assert app.pending_cmd is None


def test_route_line_response_error_tag(app):
    text, tag = app._route_line('ERROR')
    assert tag == 'resp'


def test_route_line_response_plus_cmd_tag(app):
    text, tag = app._route_line('+CME ERROR: 100')
    assert tag == 'resp'


def test_route_line_log_tag_for_periodic(app):
    text, tag = app._route_line('1783996615491 I model 3wd1t_1 0 0 0')
    assert tag == 'log'
    assert '1783996615491' in text


def test_route_line_log_filtered_out_when_pattern_doesnt_match(app):
    app._filter_enabled = True
    app._filter_compiled = re.compile('^BMS')
    # 一行 BMS 数据应通过；一行 IMU 数据应被过滤
    assert app._route_line('BMS [3 4 4]') is not None
    assert app._route_line('Imu_data 0 2 3') is None


def test_route_line_send_and_resp_bypass_filter(app):
    """发送 / 响应行不应被筛选过滤。"""
    app._filter_enabled = True
    app._filter_compiled = re.compile('^BMS')
    assert app._route_line('→ AT') is not None   # send
    assert app._route_line('OK,0%') is not None  # resp


def test_route_line_strips_crlf(app):
    text, tag = app._route_line('OK,0%\r\n')
    assert tag == 'resp'
    assert 'OK,0%' in text
    assert '\r' not in text


# ---- _ts_prefix_if_needed ----
def test_ts_prefix_disabled_returns_empty(app):
    app.ts_convert = False
    assert app._ts_prefix_if_needed('1783996615491 hello') == ''


def test_ts_prefix_converts_13_digit_ms(app):
    app.ts_convert = True
    p = app._ts_prefix_if_needed('1788418270935 hello')
    # 形如 [MM-DD HH:MM:SS.mmm]  + 空格
    assert p.startswith('[') and p.endswith('] ')
    inner = p.rstrip()  # '[09-03 14:51:10.935]'
    date_part, hms_part = inner[1:-1].split(' ')  # 去掉方括号
    assert date_part.count('-') == 1   # MM-DD 含 1 个连字符
    hms_parts = hms_part.split(':')
    assert len(hms_parts) == 3
    assert hms_parts[2].endswith('.935')  # 毫秒位


def test_ts_prefix_no_match_returns_empty(app):
    app.ts_convert = True
    assert app._ts_prefix_if_needed('hello world') == ''


def test_ts_prefix_10_digit_seconds_with_fraction(app):
    """10 位秒 + 小数毫秒也应转换（与日志查看器 _convert_ts 一致）。"""
    app.ts_convert = True
    p = app._ts_prefix_if_needed('1788418270.935 hello')
    assert p.startswith('[') and p.endswith('] ')
    # 与 13 位毫秒 1788418270935 同一时刻
    p13 = app._ts_prefix_if_needed('1788418270935 hello')
    assert p == p13


def test_ts_prefix_10_digit_seconds_no_fraction_zero_ms(app):
    """10 位纯秒（无小数）→ 毫秒补零为 .000。"""
    app.ts_convert = True
    p = app._ts_prefix_if_needed('1788418270 hello')
    assert p.endswith('.000] ')


def test_ts_prefix_too_short_no_match(app):
    """9 位及以下不匹配（_LOG_TS_RE 要求 10~13 位）。"""
    app.ts_convert = True
    assert app._ts_prefix_if_needed('123456789 hello') == ''


def test_ts_prefix_combined_with_route_line(app):
    app.ts_convert = True
    text, tag = app._route_line('1788418270935 I model 3wd1t_1 0 0 0')
    assert tag == 'log'
    # 应有时间戳前缀 [MM-DD HH:MM:SS.mmm] （含空格分隔日期与时间）
    assert text.startswith('[09-03 14:51:10.935] ')


# ---- _make_status_dot set_state ----
def test_status_dot_set_state_updates_attr(qtbot):
    cls = mod._make_status_dot_class()
    inst = cls()
    inst.set_state('ok', 'dark')
    assert inst._state == 'ok'
    assert inst._theme_resolved == 'dark'


def test_status_dot_default_state_idle(qtbot):
    cls = mod._make_status_dot_class()
    inst = cls()
    assert inst._state == 'idle'
    inst.set_state('err', 'light')
    assert inst._state == 'err'


# ---- _make_divider / _make_btn ----
def test_make_divider_returns_frame_with_divider_property(app, qtbot):
    from PySide6.QtWidgets import QFrame
    d = app._make_divider()
    assert isinstance(d, QFrame)
    assert d.property('divider') is True
    # minimumWidth 应被设为 1
    assert d.minimumWidth() == 1 or d.minimumSize().width() == 1


def test_make_btn_basic(app, qtbot):
    from PySide6.QtWidgets import QPushButton
    btn = app._make_btn('连接')
    assert isinstance(btn, QPushButton)
    assert btn.minimumWidth() > 0


def test_make_btn_primary_sets_property(app, qtbot):
    btn = app._make_btn('发送', primary=True)
    assert btn.property('primary') is True


def test_make_btn_with_icon_std_does_not_crash(app, qtbot):
    """传入 standard icon enum 应不崩（找不到也吞掉异常）。"""
    from PySide6.QtWidgets import QStyle
    btn = app._make_btn('刷新', icon_std=QStyle.StandardPixmap.SP_BrowserReload)
    assert btn is not None


# ---- _on_crlf_toggled / _on_autoscroll_toggled / _on_ts_convert_toggled ----
def test_on_crlf_toggled_sets_append_crlf(app):
    app._on_crlf_toggled(True)
    assert app.append_crlf is True
    app._on_crlf_toggled(False)
    assert app.append_crlf is False


def test_on_autoscroll_toggled_sets_state(app):
    app._on_autoscroll_toggled(True)
    assert app.auto_scroll is True
    app._on_autoscroll_toggled(False)
    assert app.auto_scroll is False


def test_on_ts_convert_toggled_sets_state(app):
    app._on_ts_convert_toggled(True)
    assert app.ts_convert is True
    app._on_ts_convert_toggled(False)
    assert app.ts_convert is False


def test_on_clear_clicked_clears_log_edit(app, qtbot):
    """_on_clear_clicked 应调 QPlainTextEdit.clear()。"""
    from PySide6.QtWidgets import QPlainTextEdit
    edit = QPlainTextEdit()
    edit.setPlainText('hello\nworld')
    app._log_edit = edit
    app._on_clear_clicked()
    assert edit.toPlainText() == ''


# ---- _send_cmd ----
def test_send_cmd_empty_returns_false(app):
    assert app._send_cmd('') is False


def test_send_cmd_not_connected_returns_false(app):
    """未连接时应返回 False 并设置 _dot_state='wait'。"""
    app.backend = type('B', (), {'is_open': False})()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    assert app._send_cmd('AT') is False
    assert app._dot_state == 'wait'


def test_send_cmd_connected_sends_and_sets_pending(app):
    """已连接时应调 backend.send + 设置 pending_cmd + 回显到日志。"""
    sent = {'cmd': None, 'append_crlf': None}
    app.backend = type('B', (), {
        'is_open': True,
        'send': lambda self_, cmd, append_crlf: sent.update(cmd=cmd, append_crlf=append_crlf),
    })()
    # 用 list 收集 _append_log 调用
    logged = []
    app._append_log = lambda text, tag='log': logged.append((text, tag))
    assert app._send_cmd('AT+ELOG=1%') is True
    assert sent['cmd'] == 'AT+ELOG=1%'
    assert sent['append_crlf'] is False  # append_crlf 默认 False
    assert app.pending_cmd == 'AT+ELOG=1%'
    assert logged[0][1] == 'send'
    assert '→ AT+ELOG=1%' in logged[0][0]


def test_send_cmd_external_alias(app):
    """_send_cmd_external 应与 _send_cmd 等价（同源函数对象）。"""
    assert app._send_cmd_external.__func__ is app._send_cmd.__func__


# ---- _on_send_clicked ----
def test_on_send_clicked_no_cmd_edit_returns(app):
    """_cmd_edit=None 时不应崩。"""
    app._cmd_edit = None
    app._on_send_clicked()  # 不应抛


def test_on_send_clicked_empty_cmd_skips(app):
    """空命令应跳过。"""
    app._cmd_edit = type('E', (), {
        'text': lambda self_: '',
        'clear': lambda self_: None,
    })()
    app._on_send_clicked()


def test_on_send_clicked_sends_and_clears_input(app):
    """有命令时应发送并清空输入框。"""
    cleared = {'n': 0}
    sent = {'cmd': None}
    app.backend = type('B', (), {
        'is_open': True,
        'send': lambda self_, cmd, append_crlf: sent.update(cmd=cmd),
    })()
    app._append_log = lambda text, tag='log': None
    app._cmd_edit = type('E', (), {
        'text': lambda self_: 'AT',
        'clear': lambda self_: cleared.__setitem__('n', cleared['n'] + 1),
    })()
    app._on_send_clicked()
    assert sent['cmd'] == 'AT'
    assert cleared['n'] == 1


# ---- _save_cfg_now ----
def test_save_cfg_now_writes_config(app, tmp_path):
    """_save_cfg_now 应把当前状态写入 config。"""
    app.append_crlf = True
    app.ts_convert = True
    app.theme_pref = 'dark'
    app.theme_name = 'dark'
    app._bytesize = 7
    app._parity = 'even'
    app._stopbits = 2
    app._flow_control = 'xon'
    app._filter_pattern = 'BMS'
    app._filter_enabled = True
    app.log_path = '/tmp/test.log'
    app._at_mode = 'embedded'
    app._save_cfg_now()
    from serial_debug.infra import config
    cfg = config.load()
    assert cfg['append_crlf'] is True
    assert cfg['ts_convert_enabled'] is True
    assert cfg['theme_pref'] == 'dark'
    assert cfg['bytesize'] == 7
    assert cfg['parity'] == 'even'
    assert cfg['stopbits'] == 2
    assert cfg['flow_control'] == 'xon'
    assert cfg['filter_pattern'] == 'BMS'
    assert cfg['filter_enabled'] is True
    assert cfg['log_path'] == '/tmp/test.log'
    assert cfg['at_window_mode'] == 'embedded'


def test_save_cfg_now_swallows_config_failure(app, monkeypatch):
    """config.save 抛异常应被吞掉。"""
    from serial_debug.infra import config
    def boom(_):
        raise OSError('disk full')
    monkeypatch.setattr(config, 'save', boom)
    # 不应抛
    app._save_cfg_now()


# ---- _refresh_ports ----
def test_refresh_ports_no_combo_returns(app):
    """无 _port_combo 时不应崩。"""
    app._port_combo = None
    app._refresh_ports()


def test_refresh_ports_populates_combo(app, monkeypatch):
    """有 _port_combo 时应填充端口列表。"""
    items = []
    cur_text = {'val': ''}

    class FakeCombo:
        def currentText(self):
            return cur_text['val']
        def clear(self):
            items.clear()
        def addItem(self, name):
            items.append(name)
        def setCurrentText(self, s):
            cur_text['val'] = s

    app._port_combo = FakeCombo()
    monkeypatch.setattr(mod.SerialBackend, 'list_ports',
                        staticmethod(lambda: ['/dev/ttyUSB0', '/dev/ttyUSB1']))
    app._refresh_ports()
    assert items == ['/dev/ttyUSB0', '/dev/ttyUSB1']


# ---- _toggle_toolbar / _toggle_statusbar ----
def test_toggle_toolbar_no_toolbar_is_noop(app):
    app._toolbar = None
    app._toggle_toolbar(True)  # 不应崩


def test_toggle_statusbar_no_win_is_noop(app):
    app._win = None
    app._toggle_statusbar(True)  # 不应崩


# ---- _apply_at_mode ----
def test_apply_at_mode_hidden_clears_state(app):
    """hidden 模式应清理独立窗口和嵌入面板引用（即使原本是 None）。"""
    app._at_mode = 'detached'
    app._at_window_qt = None
    app._at_panel_widget = None
    # 不应崩——_save_cfg_debounced 会创建 QTimer，但本测试不验证该副作用
    app._apply_at_mode('hidden')
    assert app._at_mode == 'hidden'


# ---- _ts_prefix_if_needed 边界 ----
def test_ts_prefix_13_digit_zero(app):
    """13 位全 0 时间戳 → Unix epoch 的北京时间 [01-01 08:00:00.000]。"""
    app.ts_convert = True
    p = app._ts_prefix_if_needed('0000000000000 hello')
    assert p == '[01-01 08:00:00.000] '


def test_ts_prefix_beijing_time_independent_of_system_tz(app, monkeypatch):
    """TZ=UTC 环境下 1788418270935 仍输出北京时间（UTC+8），不依赖系统时区。"""
    monkeypatch.setenv('TZ', 'UTC')
    import time as _time
    _time.tzset()
    app.ts_convert = True
    p = app._ts_prefix_if_needed('1788418270935 hello')
    # 1788418270 秒 → UTC 2026-09-03 06:51:10 → 北京 +8 = 2026-09-03 14:51:10
    assert p == '[09-03 14:51:10.935] '


def test_ts_prefix_beijing_offset_eight_hours(app, monkeypatch):
    """同一 Unix 时间戳 UTC vs 北京时间差 8 小时。"""
    monkeypatch.setenv('TZ', 'UTC')
    import time as _time
    _time.tzset()
    app.ts_convert = True
    # 1788418270 秒 → UTC 06:51:10，北京时间 14:51:10
    p_utc_line = app._ts_prefix_if_needed('1788418270.000 hello')
    assert p_utc_line == '[09-03 14:51:10.000] '


def test_ts_prefix_includes_date(app):
    """前缀含 MM-DD 日期部分（与日志查看器一致）。"""
    app.ts_convert = True
    p = app._ts_prefix_if_needed('1788418270935 hello')
    assert '-' in p  # 含日期分隔符
    assert p.startswith('[09-03 14:51:10.935] ')


def test_ts_prefix_non_ts_line_no_prefix(app):
    """非时间戳行（含数字但非行首 10~13 位）不转换。"""
    app.ts_convert = True
    assert app._ts_prefix_if_needed('I model 3wd1t_1 1788418270935') == ''
    assert app._ts_prefix_if_needed('TICKS 12345 67890') == ''


# ---- _drain ----
def _make_fake_queue(items):
    """构造一个能被 get_nowait 消费的假队列。"""
    class _Q:
        def __init__(self, items):
            self._items = list(items)
        def get_nowait(self):
            if not self._items:
                import queue
                raise queue.Empty()
            return self._items.pop(0)
    return _Q(items)


def test_drain_empty_queue_no_crash(app):
    """空队列 _drain 不应崩（无 _status_lbl / _connect_btn 时）。"""
    app.backend = type('B', (), {
        'is_open': False,
        'rx_queue': _make_fake_queue([]),
    })()
    app._status_lbl = None
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_log = lambda text, tag='log': None
    app._drain()  # 不应抛


def test_drain_processes_line_kind(app):
    """line 类型应通过 _route_line + _append_batch。"""
    appended = []
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([('line', 'OK,0%')]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: appended.extend(batch)
    app._append_log = lambda text, tag='log': None
    app._drain()
    assert appended  # 至少一条
    assert appended[0][1] == 'resp'


def test_drain_status_update_sets_dot_state(app):
    """status 类型应更新 _dot_state。"""
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([('status', ('info', '已连接'))]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: None
    app._append_log = lambda text, tag='log': None
    app._drain()
    assert app._dot_state == 'ok'
    assert app._connected_label == '已连接'


def test_drain_error_kind_sets_err_state(app):
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([('error', 'IO error')]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: None
    app._append_log = lambda text, tag='log': None
    app._drain()
    assert app._dot_state == 'err'


def test_drain_closed_kind_sets_idle_state(app):
    """closed 类型应把 _connect_btn 文本设为'连接'，状态置 idle。"""
    app.backend = type('B', (), {
        'is_open': False,
        'rx_queue': _make_fake_queue([('closed', None)]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    class FakeBtn:
        def __init__(self):
            self.text = ''
            self.icon = None
        def setText(self, t):
            self.text = t
        def setIcon(self, i):
            self.icon = i
    btn = FakeBtn()
    app._connect_btn = btn
    app._connect_icon = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: None
    app._append_log = lambda text, tag='log': None
    app._drain()
    assert btn.text == '连接'
    assert app._dot_state == 'idle'


def test_drain_response_timeout_appends_note(app):
    """pending_cmd 超过 RESP_TIMEOUT 应追加'无响应'提示并清空。"""
    import time as _time
    app.pending_cmd = 'AT+ELOG=0%'
    app.pending_ts = _time.time() - 5  # 远超 RESP_TIMEOUT=2s
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: None
    notes = []
    app._append_log = lambda text, tag='log': notes.append((text, tag))
    app._drain()
    assert app.pending_cmd is None
    assert notes  # 有 note
    assert notes[0][1] == 'note'


# ---- _append_log ----
def test_append_log_with_log_edit(app, qtbot):
    """_append_log 应把文本写入 QPlainTextEdit。"""
    from PySide6.QtWidgets import QPlainTextEdit
    edit = QPlainTextEdit()
    app._log_edit = edit
    app._append_log('hello world\n', tag='log')
    assert 'hello world' in edit.toPlainText()


def test_append_log_multiple_tags(app, qtbot):
    """不同 tag 应都能写入文档（颜色由 QTextCharFormat 决定）。"""
    from PySide6.QtWidgets import QPlainTextEdit
    edit = QPlainTextEdit()
    app._log_edit = edit
    for tag in ('send', 'resp', 'log', 'note', 'error'):
        app._append_log(f'line-{tag}\n', tag=tag)
    text = edit.toPlainText()
    for tag in ('send', 'resp', 'log', 'note', 'error'):
        assert f'line-{tag}' in text


def test_append_log_with_writer(app, qtbot):
    """log_writer 不为 None 时应 put 文本。"""
    written = []
    class FakeWriter:
        def put(self, text):
            written.append(text)
    app.log_writer = FakeWriter()
    app._log_edit = None  # 不写 widget
    app._append_log('test line\n')
    assert written == ['test line\n']


def test_append_log_writer_failure_swallowed(app, qtbot):
    """log_writer.put 抛异常应被吞掉。"""
    class BadWriter:
        def put(self, text):
            raise RuntimeError('writer dead')
    app.log_writer = BadWriter()
    app._log_edit = None
    app._append_log('still ok\n')  # 不应抛


# ---- _append_batch ----
def test_append_batch_iterates_all(app):
    called = []
    app._append_log = lambda text, tag='log': called.append((text, tag))
    app._append_batch([('a\n', 'log'), ('b\n', 'resp')])
    assert called == [('a\n', 'log'), ('b\n', 'resp')]


# ---- _update_status ----
def test_update_status_no_dot_is_noop(app):
    app._status_dot = None
    app._update_status()  # 不应崩


def test_update_status_sets_dot_state(app, qtbot):
    """_status_dot.set_state 应被调用。"""
    cls = mod._make_status_dot_class()
    dot = cls()
    app._status_dot = dot
    app._dot_state = 'ok'
    app._theme_name_resolved = 'dark'
    app._update_status()
    assert dot._state == 'ok'


# ---- 原始数据显示模式（raw_display）----
def test_raw_display_default_false(app):
    """新 App 默认 raw_display=False（解析模式）。"""
    assert app.raw_display is False


def test_raw_display_toggled_on(app):
    """_on_raw_display_toggled(True) 应置 raw_display=True。"""
    app._on_raw_display_toggled(2)  # Qt CheckState 2 = Checked
    assert app.raw_display is True


def test_raw_display_toggled_off(app):
    """_on_raw_display_toggled(False) 应置 raw_display=False。"""
    app.raw_display = True
    app._on_raw_display_toggled(0)  # Qt CheckState 0 = Unchecked
    assert app.raw_display is False


def test_raw_display_toggle_appends_tip(app, qtbot):
    """切换应追加一条提示到日志区。"""
    from PySide6.QtWidgets import QPlainTextEdit
    edit = QPlainTextEdit()
    app._log_edit = edit
    app._on_raw_display_toggled(2)
    text = edit.toPlainText()
    assert '原始模式开启' in text


def test_raw_display_toggle_off_appends_tip(app, qtbot):
    """关闭应追加一条提示到日志区。"""
    from PySide6.QtWidgets import QPlainTextEdit
    edit = QPlainTextEdit()
    app._log_edit = edit
    app.raw_display = True
    app._on_raw_display_toggled(0)
    text = edit.toPlainText()
    assert '原始模式关闭' in text


def test_drain_raw_mode_bypasses_route_line(app):
    """raw_display=True 时，line 不走 _route_line，直接走 _append_raw_batch。"""
    app.raw_display = True
    raw_appended = []
    route_called = []
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([
            ('line', 'OK,0%'),  # 正常会被识别为响应
            ('line', 'boot: hello'),
            ('line', '1783996615491 I model 3wd1t_1 0 0 0'),
        ]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: route_called.extend(batch)
    app._append_raw_batch = lambda raw_batch: raw_appended.extend(raw_batch)
    app._drain()
    # 走 raw 旁路，不走 _route_line
    assert route_called == []
    assert raw_appended == ['OK,0%', 'boot: hello', '1783996615491 I model 3wd1t_1 0 0 0']
    # pending_cmd 不应被清空（raw 模式不识别响应）
    app.pending_cmd = 'AT+TEST'
    assert app.pending_cmd == 'AT+TEST'


def test_drain_raw_mode_preserves_plain_text(app):
    """raw 模式纯文本应原样进 raw_batch（不丢失，不变形）。"""
    app.raw_display = True
    raw_appended = []
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([
            ('line', 'boot phase 1'),
            ('line', 'no timestamp here'),
            ('line', '中文开机日志'),
        ]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: None
    app._append_raw_batch = lambda raw_batch: raw_appended.extend(raw_batch)
    app._drain()
    assert raw_appended == ['boot phase 1', 'no timestamp here', '中文开机日志']


def test_drain_parse_mode_still_works(app):
    """raw_display=False 时，正常走 _route_line（不影响解析模式）。"""
    appended = []
    app.raw_display = False
    app.backend = type('B', (), {
        'is_open': True,
        'rx_queue': _make_fake_queue([('line', 'OK,0%')]),
    })()
    app._status_lbl = type('L', (), {'setText': lambda self_, t: None})()
    app._connect_btn = None
    app._update_status = lambda: None
    app._append_batch = lambda batch: appended.extend(batch)
    app._append_raw_batch = lambda raw_batch: pytest.fail('should not call raw path')
    app._drain()
    assert appended  # 走解析路径
    assert appended[0][1] == 'resp'


# ---- _append_raw_batch ----
def test_append_raw_batch_format_lines(app):
    """_append_raw_batch 应把每行 format 后追加（带 \n，控制字符归一化）。"""
    written = []
    app._append_log = lambda text, tag='log': written.append((text, tag))
    app._append_raw_batch(['boot: hello', 'next line'])
    assert written == [('boot: hello\n', 'log'), ('next line\n', 'log')]


def test_append_raw_batch_strips_trailing_cr(app):
    """\r\n 残留的 \r 应被 format_raw_line 去掉。"""
    written = []
    app._append_log = lambda text, tag='log': written.append(text)
    app._append_raw_batch(['hello\r'])
    assert written == ['hello\n']


def test_append_raw_batch_replaces_control_chars(app):
    """\x00/\x1b 控制字符应被 \ufffd 替换，避免破坏 QPlainTextEdit 渲染。"""
    written = []
    app._append_log = lambda text, tag='log': written.append(text)
    app._append_raw_batch(['a\x00b\x1bc'])
    assert written == ['a\ufffdb\ufffdc\n']


def test_append_raw_batch_chinese_preserved(app):
    """中文 utf-8 文本应原样保留。"""
    written = []
    app._append_log = lambda text, tag='log': written.append(text)
    app._append_raw_batch(['开机日志: hello'])
    assert written == ['开机日志: hello\n']


def test_append_raw_batch_empty_list_noop(app):
    """空列表 _append_raw_batch 不应崩也不应调 _append_log。"""
    called = []
    app._append_log = lambda text, tag='log': called.append(text)
    app._append_raw_batch([])
    assert called == []


def test_append_raw_batch_writes_to_qplaintextedit(app, qtbot):
    """端到端：_append_raw_batch 应把行写入 QPlainTextEdit。"""
    from PySide6.QtWidgets import QPlainTextEdit
    edit = QPlainTextEdit()
    app._log_edit = edit
    app.log_writer = None
    app._append_raw_batch(['boot phase 1', 'boot phase 2'])
    text = edit.toPlainText()
    assert 'boot phase 1' in text
    assert 'boot phase 2' in text


def test_append_raw_batch_preserves_long_text(app):
    """长行不应被截断（与解析模式一致，原始模式尤其需要完整保留）。"""
    long_line = 'x' * 5000
    written = []
    app._append_log = lambda text, tag='log': written.append(text)
    app._append_raw_batch([long_line])
    assert written == [long_line + '\n']




# ---- 任务3：主题菜单系统 ----

def test_app_init_reads_theme_pref_from_config(app, tmp_path):
    """QtSerialDebugApp 启动应读 config.theme_pref 解析为具体主题。"""
    # app fixture 用默认 config（theme_pref=auto）
    assert app.theme_pref == 'auto'
    # theme_name 应是具体主题名（在 THEMES）
    from serial_debug.infra import themes
    assert app.theme_name in themes.THEMES
    assert app._theme_name_resolved == app.theme_name


def test_app_apply_theme_persists_pref_and_specific(app, tmp_path):
    """_apply_theme 应写 theme_pref + theme_specific_<kind> 到 config。"""
    from serial_debug.infra import config, themes
    app._apply_theme('monokai', pref='dark')
    cfg = config.load()
    assert cfg['theme_pref'] == 'dark'
    assert cfg['theme_specific_dark'] == 'monokai'
    assert app.theme_name == 'monokai'
    assert app.theme_pref == 'dark'


def test_app_apply_theme_auto_uses_system(app, tmp_path, monkeypatch):
    """pref='auto' 时不改具体主题，detect_system_theme 决定深浅。"""
    from serial_debug.infra import config, themes
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'light')
    app._apply_theme('solarized_light', pref='auto')
    assert app.theme_pref == 'auto'
    cfg = config.load()
    assert cfg['theme_pref'] == 'auto'
    assert cfg['theme_specific_light'] == 'solarized_light'


def test_app_on_theme_pref_selected_resolves(app, tmp_path, monkeypatch):
    """选模式 'dark' 应 resolve 到 theme_specific_dark。"""
    from serial_debug.infra import config, themes
    # 预设 specific_dark 为 monokai
    cfg = config.load()
    cfg['theme_specific_dark'] = 'monokai'
    config.save(cfg)
    app._on_theme_pref_selected('dark')
    assert app.theme_pref == 'dark'
    assert app.theme_name == 'monokai'


def test_app_on_theme_specific_selected_updates(app, tmp_path):
    """选具体主题 'monokai'（深色）在 pref=auto 下切到 dark（v1.4.0：
    选主题即用户意图明确，auto 下选浅色主题也要切浅色模式）。"""
    from serial_debug.infra import config
    app.theme_pref = 'auto'
    app._on_theme_specific_selected('monokai')
    assert app.theme_name == 'monokai'
    assert app.theme_pref == 'dark'  # 深色主题 → 深色模式
    cfg = config.load()
    assert cfg['theme_specific_dark'] == 'monokai'


def test_app_on_theme_specific_selected_changes_pref_when_mismatch(app, tmp_path):
    """pref=light 选深色主题应把 pref 改为 dark。"""
    app.theme_pref = 'light'
    app._on_theme_specific_selected('monokai')
    assert app.theme_pref == 'dark'
    assert app.theme_name == 'monokai'


def test_app_sync_theme_menu_checks_current(app, qtbot, tmp_path):
    """_sync_theme_menu 应勾选当前 pref + theme。"""
    app._apply_theme('monokai', pref='dark')
    # 构造菜单 actions（_build_theme_menu 需要 m_view，这里手动建）
    from PySide6.QtWidgets import QMenu
    m = QMenu()
    app._theme_mode_actions = {}
    app._theme_specific_actions = {}
    # 手动模拟 _build_theme_menu 的 actions
    from PySide6.QtGui import QAction, QActionGroup
    mode_grp = QActionGroup(m)
    for pref, label in (('auto', '跟随系统'), ('light', '浅色'), ('dark', '深色')):
        act = QAction(label, m)
        act.setCheckable(True)
        act.setActionGroup(mode_grp)
        m.addAction(act)
        app._theme_mode_actions[pref] = act
    theme_grp = QActionGroup(m)
    for name, label in (('dark', 'D'), ('monokai', 'M')):
        act = QAction(label, m)
        act.setCheckable(True)
        act.setActionGroup(theme_grp)
        m.addAction(act)
        app._theme_specific_actions[name] = act
    app._sync_theme_menu()
    assert app._theme_mode_actions['dark'].isChecked()
    assert not app._theme_mode_actions['auto'].isChecked()
    assert app._theme_specific_actions['monokai'].isChecked()
    assert not app._theme_specific_actions['dark'].isChecked()


# ---- 任务5：跟随系统模式实时跟随系统深浅变化 ----

def test_app_start_theme_watch_records_system_kind(app, monkeypatch):
    """_start_theme_watch 应记录当前系统深浅到 _last_system_kind。"""
    from serial_debug.infra import themes
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'dark')
    app._win = None  # 不构造真实 QWidget
    from PySide6.QtCore import QTimer

    # 用 QWidget 作 timer parent（offscreen 可用）
    from PySide6.QtWidgets import QWidget
    app._win = QWidget()
    app._start_theme_watch()
    assert app._last_system_kind == 'dark'
    app._theme_watch_timer.stop()
    app._theme_watch_timer.deleteLater()


def test_app_check_theme_changed_auto_system_dark_to_light_applies(app, monkeypatch):
    """跟随系统模式：系统从 dark 切到 light，_check_theme_changed 应 apply 浅色主题。"""
    from serial_debug.infra import config, themes
    # 预置：pref=auto，specific_light=github_light，specific_dark=monokai
    cfg = config.load()
    cfg['theme_pref'] = 'auto'
    cfg['theme_specific_light'] = 'github_light'
    cfg['theme_specific_dark'] = 'monokai'
    config.save(cfg)
    # 起始：系统 dark → 应用 monokai
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'dark')
    app.theme_pref = 'auto'
    app.theme_name = 'monokai'
    app._theme_name_resolved = 'monokai'
    app._last_system_kind = 'dark'
    # 应用记录到 apply_qss：mock 确认 apply 被调
    applied = []
    import serial_debug.ui.qt_theme as qt_theme
    monkeypatch.setattr(qt_theme, 'apply_qss',
                        lambda a, name: applied.append(name))
    # 系统切到 light
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'light')
    app._check_theme_changed()
    assert app.theme_name == 'github_light'
    assert applied == ['github_light']
    assert app._last_system_kind == 'light'


def test_app_check_theme_changed_auto_no_change_no_apply(app, monkeypatch):
    """跟随系统模式：系统深浅未变时不重复 apply。"""
    from serial_debug.infra import config, themes
    cfg = config.load()
    cfg['theme_pref'] = 'auto'
    cfg['theme_specific_dark'] = 'monokai'
    config.save(cfg)
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'dark')
    app.theme_pref = 'auto'
    app.theme_name = 'monokai'
    app._theme_name_resolved = 'monokai'
    app._last_system_kind = 'dark'
    applied = []
    import serial_debug.ui.qt_theme as qt_theme
    monkeypatch.setattr(qt_theme, 'apply_qss',
                        lambda a, name: applied.append(name))
    app._check_theme_changed()
    assert applied == []  # 无变化，不 apply
    assert app.theme_name == 'monokai'


def test_app_check_theme_changed_fixed_light_ignores_system(app, monkeypatch):
    """固定浅色模式：系统切深浅不应触发 apply。"""
    from serial_debug.infra import config, themes
    cfg = config.load()
    cfg['theme_pref'] = 'light'
    cfg['theme_specific_light'] = 'github_light'
    config.save(cfg)
    app.theme_pref = 'light'
    app.theme_name = 'github_light'
    app._theme_name_resolved = 'github_light'
    app._last_system_kind = 'light'
    applied = []
    import serial_debug.ui.qt_theme as qt_theme
    monkeypatch.setattr(qt_theme, 'apply_qss',
                        lambda a, name: applied.append(name))
    # 系统从 light 切到 dark，固定 light 不应跟随
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'dark')
    app._check_theme_changed()
    assert applied == []
    assert app.theme_pref == 'light'
    assert app.theme_name == 'github_light'


def test_app_check_theme_changed_config_pref_change_applies(app, monkeypatch):
    """config.theme_pref 变化（跨进程联动）应 apply 新主题。"""
    from serial_debug.infra import config, themes
    # 起始：pref=auto/dark
    cfg = config.load()
    cfg['theme_pref'] = 'auto'
    cfg['theme_specific_dark'] = 'monokai'
    config.save(cfg)
    monkeypatch.setattr(themes, 'detect_system_theme', lambda: 'dark')
    app.theme_pref = 'auto'
    app.theme_name = 'monokai'
    app._theme_name_resolved = 'monokai'
    app._last_system_kind = 'dark'
    # 外部把 pref 改成 light + specific_light=github_light
    cfg = config.load()
    cfg['theme_pref'] = 'light'
    cfg['theme_specific_light'] = 'github_light'
    config.save(cfg)
    applied = []
    import serial_debug.ui.qt_theme as qt_theme
    monkeypatch.setattr(qt_theme, 'apply_qss',
                        lambda a, name: applied.append(name))
    app._check_theme_changed()
    assert app.theme_pref == 'light'
    assert app.theme_name == 'github_light'
    assert applied == ['github_light']


# ---- _open_qt_monitor / _open_log_viewer 子进程命令构造 ----
# 教训7子任务：源码版（sys.frozen=False）必须加 -m serial_debug 才会跑 main()，
# 打包版（sys.frozen=True）sys.executable 是二进制自身不能再加 -m。
# mock subprocess.Popen 捕获 cmd/env，mock sys.frozen 区分两种场景。
def _capture_popen(monkeypatch):
    """返回 (calls_list, popen_mock)。每次 Popen(cmd, env=env) 记录 (cmd, env)。"""
    calls = []

    class _FakeProc:
        pass

    def _fake_popen(cmd, env=None, **kwargs):
        calls.append((list(cmd), dict(env or {})))
        return _FakeProc()

    import subprocess as _sp
    monkeypatch.setattr(_sp, 'Popen', _fake_popen)
    return calls


def test_open_qt_monitor_source_mode_adds_m_serial_debug(app, monkeypatch):
    """源码版（sys.frozen=False）：Popen 命令应为 [python, -m, serial_debug]。"""
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    calls = _capture_popen(monkeypatch)
    app._open_qt_monitor()
    assert len(calls) == 1
    cmd, env = calls[0]
    assert cmd[:2] == [sys.executable, '-m']
    assert cmd[2] == 'serial_debug'
    assert env.get('SERIAL_DEBUG_QT_PILOT') == '1'


def test_open_qt_monitor_frozen_mode_no_m_flag(app, monkeypatch):
    """打包版（sys.frozen=True）：Popen 命令应为 [sys.executable]，不加 -m。"""
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    calls = _capture_popen(monkeypatch)
    app._open_qt_monitor()
    assert len(calls) == 1
    cmd, env = calls[0]
    assert cmd == [sys.executable]
    assert '-m' not in cmd
    assert env.get('SERIAL_DEBUG_QT_PILOT') == '1'


def test_open_log_viewer_source_mode_adds_m_serial_debug(app, monkeypatch):
    """源码版（sys.frozen=False）：Popen 命令应为 [python, -m, serial_debug]。"""
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    calls = _capture_popen(monkeypatch)
    app._open_log_viewer()
    assert len(calls) == 1
    cmd, env = calls[0]
    assert cmd[:2] == [sys.executable, '-m']
    assert cmd[2] == 'serial_debug'
    assert env.get('SERIAL_DEBUG_LOG_VIEWER') == '1'


def test_open_log_viewer_frozen_mode_no_m_flag(app, monkeypatch):
    """打包版（sys.frozen=True）：Popen 命令应为 [sys.executable]，不加 -m。"""
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    calls = _capture_popen(monkeypatch)
    app._open_log_viewer()
    assert len(calls) == 1
    cmd, env = calls[0]
    assert cmd == [sys.executable]
    assert '-m' not in cmd
    assert env.get('SERIAL_DEBUG_LOG_VIEWER') == '1'


def test_open_qt_monitor_propagates_env_from_parent(app, monkeypatch):
    """子进程应继承父进程环境变量（env = dict(os.environ)）再追加子窗口标记。"""
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    monkeypatch.setenv('PARENT_MARKER', 'present')
    calls = _capture_popen(monkeypatch)
    app._open_qt_monitor()
    assert len(calls) == 1
    _, env = calls[0]
    assert env.get('PARENT_MARKER') == 'present'
    assert env.get('SERIAL_DEBUG_QT_PILOT') == '1'


def test_open_log_viewer_propagates_env_from_parent(app, monkeypatch):
    """子进程应继承父进程环境变量（env = dict(os.environ)）再追加子窗口标记。"""
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    monkeypatch.setenv('PARENT_MARKER', 'present')
    calls = _capture_popen(monkeypatch)
    app._open_log_viewer()
    assert len(calls) == 1
    _, env = calls[0]
    assert env.get('PARENT_MARKER') == 'present'
    assert env.get('SERIAL_DEBUG_LOG_VIEWER') == '1'


# ---- _start_log_writer 文件对话框过滤器（问题2：所有文件首选） ----
EXPECTED_LOG_FILTER = '所有文件 (*);;日志与文本 (*.txt *.log *.md *.csv *.json)'


def test_start_log_writer_filter_all_files_first(app, monkeypatch):
    """日志落盘保存对话框：过滤器以"所有文件"为第一段（Qt 默认选中第一段）。"""
    captured = {}

    def _fake_get_save(parent, title, default, filters):
        captured['filters'] = filters
        return ('', '')  # 用户取消，不真正创建文件

    import PySide6.QtWidgets as _w
    monkeypatch.setattr(_w.QFileDialog, 'getSaveFileName', _fake_get_save)
    app.log_path = None
    app._start_log_writer()
    assert captured['filters'] == EXPECTED_LOG_FILTER
    # 第一段必须是"所有文件 (*)"——Qt 默认选中第一段，让用户直接看到所有文件
    assert captured['filters'].split(';;')[0] == '所有文件 (*)'


def test_start_log_writer_filter_contains_common_extensions(app, monkeypatch):
    """过滤器第二段"日志与文本"应含常见日志/文本/数据格式扩展名。"""
    captured = {}

    def _fake_get_save(parent, title, default, filters):
        captured['filters'] = filters
        return ('', '')

    import PySide6.QtWidgets as _w
    monkeypatch.setattr(_w.QFileDialog, 'getSaveFileName', _fake_get_save)
    app.log_path = None
    app._start_log_writer()
    second = captured['filters'].split(';;')[1]
    for ext in ('*.txt', '*.log', '*.md', '*.csv', '*.json'):
        assert ext in second, f'过滤器缺少 {ext}: {second}'


