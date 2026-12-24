# -*- coding: utf-8 -*-
"""VSCode 已安装主题扫描与导入（v1.4.0）。

扫描 ~/.vscode/extensions 下主题扩展的 package.json + 颜色 JSON，把
workbench 颜色映射为 EDS THEMES 字典（bg/panel_bg/fg/muted/border/
select_bg/btn_*/accent），注册为运行时主题（前缀 "vscode:"），供主题
菜单与"跟随系统默认深/浅主题"设置选择。

映射策略（保守）：主背景/前景/选择色/按钮/边框等可准确对应；语法高亮
tokenColors 对 UI 无用，跳过。转换失败或颜色缺失的主题跳过不注册。
"""
from __future__ import annotations

import json
import os
import re

# VSCode workbench 颜色键 → EDS 主题键。每个 EDS 键给出多个候选
# （按顺序取第一个存在的值）。
_KEYMAP: dict[str, list[str]] = {
    'bg': ['editor.background'],
    'fg': ['editor.foreground', 'foreground'],
    'panel_bg': ['sideBar.background', 'editorWidget.background',
                 'editor.background'],
    'panel_fg': ['sideBar.foreground', 'editorWidget.foreground',
                 'panel.foreground', 'foreground'],
    'muted': ['descriptionForeground', 'editorLineNumber.foreground'],
    'border': ['panel.border', 'editorWidget.border', 'contrastBorder'],
    'select_bg': ['editor.selectionBackground'],
    'btn_bg': ['button.background'],
    'btn_fg': ['button.foreground'],
    'btn_hover': ['button.hoverBackground'],
    'btn_active': ['button.hoverBackground'],
    'btn_primary': ['button.background'],
    'btn_primary_hover': ['button.hoverBackground'],
    'accent': ['focusBorder', 'button.background'],
    'status_idle': ['statusBar.background'],
    'status_err': ['statusBarItem.errorBackground',
                   'statusBar.debuggingBackground'],
    'status_ok': ['statusBar.background'],
    'status_wait': ['statusBar.debuggingBackground'],
}

_EXTENSIONS_DIR = os.path.expanduser('~/.vscode/extensions')
_PREFIX = 'vscode:'

_CACHE: dict[str, dict] | None = None


def _norm_color(val: str) -> str | None:
    """VSCode 颜色（#RGB/#RRGGBB/#RRGGBBAA）→ #RRGGBB。解析失败返回 None。"""
    if not isinstance(val, str):
        return None
    v = val.strip()
    m = re.fullmatch(r'#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?', v)
    if m:
        return f'#{m.group(1).lower()}'
    m = re.fullmatch(r'#([0-9a-fA-F]{3})', v)
    if m:
        r, g, b = m.group(1)
        return f'#{r}{r}{g}{g}{b}{b}'.lower()
    return None


def _load_theme_file(path: str) -> dict:
    """读主题颜色 JSON（支持 JSONC：去注释 + 去尾逗号）。"""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
    except OSError:
        return {}
    # 去 // 行注释与 /* */ 块注释（保守：不处理字符串内的 //，主题 JSON
    # 实际不会在颜色值里出现，误伤概率可忽略）
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    text = re.sub(r'^\s*//.*$', '', text, flags=re.M)
    text = re.sub(r',(\s*[}\]])', r'\1', text)  # 尾逗号
    try:
        return json.loads(text)
    except Exception:
        return {}


def _convert(colors: dict, ui_kind: str) -> dict | None:
    """VSCode colors 字典 → EDS 主题字典。ui_kind: 'dark'/'light'。"""
    t: dict = {}
    for eds_key, candidates in _KEYMAP.items():
        if eds_key == 'btn_fg':
            continue  # EDS THEMES 无此键，映射表内仅 btn_* 现有键
        val = None
        for c in candidates:
            val = _norm_color(colors.get(c, ''))
            if val:
                break
        if val:
            t[eds_key] = val
    # 必备键缺失 → 转换不完整，放弃该主题
    if not all(k in t for k in ('bg', 'fg')):
        return None
    # 缺失键回退（与 EDS 主题结构对齐，QSS builder 依赖全键）
    bg = t.get('bg')
    fg = t.get('fg')
    t.setdefault('panel_bg', bg)
    t.setdefault('panel_fg', fg)
    t.setdefault('muted', fg)
    t.setdefault('border', fg)
    t.setdefault('select_bg', fg)
    t.setdefault('btn_bg', t.get('accent', bg))
    t.setdefault('btn_hover', t['btn_bg'])
    t.setdefault('btn_active', t['btn_bg'])
    t.setdefault('btn_primary', t['btn_bg'])
    t.setdefault('btn_primary_hover', t['btn_hover'])
    t.setdefault('accent', fg)
    t.setdefault('status_idle', bg)
    t.setdefault('status_err', '#c0392b')
    t.setdefault('status_ok', '#27ae60')
    t.setdefault('status_wait', '#f39c12')
    # 日志区/时间戳等语义色（test_all_themes_keys_complete 要求全键）：
    # VSCode 无对应 workbench 键，用编辑器色合理回退
    t.setdefault('cursor', t.get('accent', fg))
    t.setdefault('ts', t.get('muted', fg))
    t.setdefault('send', t.get('accent', fg))
    t.setdefault('resp', fg)
    t.setdefault('note', t.get('muted', fg))
    t.setdefault('log', fg)
    t.setdefault('kind', ui_kind)
    t['kind'] = ui_kind
    return t


def scan_vscode_themes(force: bool = False) -> dict[str, dict]:
    """扫描 VSCode 扩展目录，返回 {显示名: EDS 主题字典}。

    显示名带 "vscode:" 前缀（如 "vscode: One Dark Pro"），避免与内置
    主题冲突。结果进程内缓存；force=True 重新扫描。
    """
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    out: dict[str, dict] = {}
    try:
        exts = sorted(os.listdir(_EXTENSIONS_DIR))
    except OSError:
        _CACHE = out
        return out
    for ext in exts:
        ext_dir = os.path.join(_EXTENSIONS_DIR, ext)
        pkg_path = os.path.join(ext_dir, 'package.json')
        if not os.path.isfile(pkg_path):
            continue
        pkg = _load_theme_file(pkg_path)
        contributes = pkg.get('contributes', {})
        for th in contributes.get('themes', []):
            label = th.get('label') or th.get('id')
            path = th.get('path')
            ui_kind = th.get('uiTheme', 'vs-dark')
            kind = 'light' if ui_kind == 'vs' else 'dark'
            if not label or not path:
                continue
            theme_path = os.path.normpath(os.path.join(ext_dir, path))
            data = _load_theme_file(theme_path)
            colors = data.get('colors', {})
            # include 链：主题 JSON 可 include 基础主题（如默认 Dark+）
            inc = data.get('include')
            if inc:
                base = _load_theme_file(
                    os.path.normpath(os.path.join(os.path.dirname(theme_path),
                                                  inc)))
                merged = dict(base.get('colors', {}))
                merged.update(colors)
                colors = merged
            t = _convert(colors, kind)
            if t is None:
                continue
            out[f'{_PREFIX} {label}'] = t
    _CACHE = out
    return out


def register_vscode_themes(themes_module) -> None:
    """把扫描到的 VSCode 主题注册进 themes.THEMES（运行时，进程内）。

    :param themes_module: serial_debug.infra.themes 模块
    """
    for name, t in scan_vscode_themes().items():
        if name not in themes_module.THEMES:
            themes_module.THEMES[name] = t
            themes_module.THEME_KIND[name] = t.get('kind', 'dark')


__all__ = ['scan_vscode_themes', 'register_vscode_themes']
