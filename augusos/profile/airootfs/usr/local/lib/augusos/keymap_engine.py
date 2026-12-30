#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— AUGUS 快速使用 / Windows·macOS 快捷键兼容引擎。

通过 Xfce 自定义快捷键（xfconf-query 或 XML 回退）把 Win / Cmd 键位映射到
Augus OS 的原生应用与窗口助手，支持三套方案：Windows 兼容 / macOS 兼容 / Augus 原生。
"""

import copy
import json
import os
import shutil
import subprocess
import time

import desktop_keys

HELPER = "/usr/local/bin/augus-quickuse-helper"
UI_BIN = "/usr/local/bin/augus-quickuse-gui"
SHORTCUTS_BIN = "/usr/local/bin/augus-shortcuts-gui"
APP_NAME = "AUGUS 快速使用"


def config_dir():
    return os.environ.get("AUGUS_QUICKUSE_DIR") or os.path.expanduser("~/.config/augusos/quickuse")


def state_file():
    return os.path.join(config_dir(), "state.json")


def helper_command(action):
    return "%s %s" % (HELPER, action)


def _b(key, keys, title, desc, action, category):
    return {"key": key, "keys": keys, "title": title, "desc": desc,
            "action": action, "category": category, "command": helper_command(action)}


COMMON_BINDINGS = [
    _b("<Super><Shift>k", ["Super", "Shift", "K"], "🧩 打开 Augus 快捷指令",
       "启动类 macOS 快捷指令工作流应用", "shortcuts", "Augus 通用"),
    _b("<Super><Shift>u", ["Super", "Shift", "U"], "⌨️ 打开 AUGUS 快速使用",
       "打开本应用（快捷键兼容中心）", "quickuse", "Augus 通用"),
    _b("<Super><Shift>y", ["Super", "Shift", "Y"], "🗣️ 打开 Augus 语令",
       "中文自然语言系统指令台：预览 → 执行 → 撤销", "lingo", "Augus 通用"),
]

PROFILES = {
    "windows": {
        "label": "Windows 兼容",
        "short_label": "Windows",
        "tagline": "Win 键映射为 Super，系统级快捷键与 Windows 对齐",
        "color": "#0A84FF",
        "bindings": [
            _b("<Super>e", ["Win", "E"], "文件资源管理器", "打开 Thunar 文件管理器", "open-files", "文件与窗口"),
            _b("<Super>d", ["Win", "D"], "显示桌面", "显示桌面 / 还原所有窗口", "show-desktop", "文件与窗口"),
            _b("<Super>r", ["Win", "R"], "运行 / 搜索", "打开 Augus Spotlight（兼容运行框）", "search", "搜索与设置"),
            _b("<Super>s", ["Win", "S"], "搜索", "打开 Augus Spotlight 全局搜索", "search", "搜索与设置"),
            _b("<Super>i", ["Win", "I"], "系统设置", "打开 Augus 设置中心", "settings", "搜索与设置"),
            _b("<Super>a", ["Win", "A"], "控制中心", "打开 Augus Hub 应用库与控制中心", "hub", "搜索与设置"),
            _b("<Super>l", ["Win", "L"], "锁定屏幕", "锁定当前桌面会话", "lock", "系统"),
            _b("<Primary><Shift>Escape", ["Ctrl", "Shift", "Esc"], "任务管理器",
               "打开 Xfce 任务管理器", "task-manager", "系统"),
            _b("<Super>Left", ["Win", "←"], "窗口左半屏", "将当前窗口平铺到左半屏", "window-left", "窗口管理"),
            _b("<Super>Right", ["Win", "→"], "窗口右半屏", "将当前窗口平铺到右半屏", "window-right", "窗口管理"),
            _b("<Super>Up", ["Win", "↑"], "最大化 / 还原", "最大化或还原当前窗口", "window-max", "窗口管理"),
            _b("<Super>Down", ["Win", "↓"], "最小化窗口", "最小化当前窗口", "minimize-window", "窗口管理"),
            _b("<Super>space", ["Win", "Space"], "切换输入法", "fcitx5 中英文输入切换", "toggle-input", "系统"),
            _b("<Super>Tab", ["Win", "Tab"], "任务切换", "打开窗口 / 应用切换器", "app-switcher", "窗口管理"),
        ],
    },
    "macos": {
        "label": "macOS 兼容",
        "short_label": "macOS",
        "tagline": "Cmd 键映射为 Super，系统级快捷键与 macOS 对齐",
        "color": "#bf5af2",
        "bindings": [
            _b("<Super>space", ["⌘", "Space"], "Spotlight 聚焦搜索", "打开 Augus Spotlight 全局搜索", "search", "搜索与设置"),
            _b("<Super>q", ["⌘", "Q"], "关闭当前窗口", "兼容 macOS Cmd+Q：关闭当前窗口", "close-window", "文件与窗口"),
            _b("<Super>w", ["⌘", "W"], "关闭当前窗口", "关闭当前活动窗口", "close-window", "文件与窗口"),
            _b("<Super>m", ["⌘", "M"], "最小化窗口", "最小化当前窗口", "minimize-window", "文件与窗口"),
            _b("<Super>h", ["⌘", "H"], "隐藏 / 最小化", "隐藏或最小化当前窗口", "minimize-window", "文件与窗口"),
            _b("<Super>comma", ["⌘", ","], "系统设置", "打开 Augus 设置中心（兼容 Cmd+,）", "settings", "搜索与设置"),
            _b("<Super><Shift>3", ["⌘", "⇧", "3"], "全屏截图", "全屏截图并保存到 ~/Pictures/Screenshots", "screenshot-full", "截图"),
            _b("<Super><Shift>4", ["⌘", "⇧", "4"], "区域截图", "拖框选择区域并保存截图", "screenshot-region", "截图"),
            _b("<Super><Shift>5", ["⌘", "⇧", "5"], "截图工具", "打开 Xfce 截屏工具面板", "screenshot-tool", "截图"),
            _b("<Super><Primary>q", ["⌘", "⌃", "Q"], "锁定屏幕", "锁定当前桌面会话", "lock", "系统"),
            _b("<Super>Tab", ["⌘", "Tab"], "切换应用", "打开窗口 / 应用切换器", "app-switcher", "窗口管理"),
        ],
    },
    "augus": {
        "label": "Augus 原生",
        "short_label": "Augus",
        "tagline": "Augus OS 默认键位：Spotlight、文件管理、系统设置与快捷指令",
        "color": "#34d399",
        "bindings": [
            _b("<Super>space", ["Super", "Space"], "Augus Spotlight", "全局搜索与计算器", "search", "搜索与设置"),
            _b("<Super>e", ["Super", "E"], "文件管理器", "打开 Thunar 文件管理器", "open-files", "文件与窗口"),
            _b("<Super>i", ["Super", "I"], "系统设置", "打开 Augus 设置中心", "settings", "搜索与设置"),
            _b("<Super>l", ["Super", "L"], "锁定屏幕", "锁定当前桌面会话", "lock", "系统"),
        ],
    },
}

QUICK_ACTIONS = [
    {"action": "open-files", "title": "📁 文件管理器", "icon": "📁", "desc": "打开 Thunar 文件管理器"},
    {"action": "show-desktop", "title": "🖥️ 显示桌面", "icon": "🖥️", "desc": "显示桌面 / 还原窗口"},
    {"action": "search", "title": "🔍 聚焦搜索", "icon": "🔍", "desc": "打开 Augus Spotlight"},
    {"action": "toggle-input", "title": "中 切换输入法", "icon": "中", "desc": "fcitx5 中英文切换"},
    {"action": "settings", "title": "⚙️ Augus 设置", "icon": "⚙️", "desc": "打开 Augus 统一设置中心"},
    {"action": "lingo", "title": "🗣️ Augus 语令", "icon": "🗣️", "desc": "中文自然语言系统指令台"},
    {"action": "frost", "title": "❄️ Augus Frost", "icon": "❄️", "desc": "冰封窗口管理器"},
    {"action": "shift", "title": "⚡ Augus Shift", "icon": "⚡", "desc": "异构任务调度面板"},
    {"action": "remote", "title": "📱 远程桌面", "icon": "📱", "desc": "打开 Augus RemoteDesk 远程桌面"},
    {"action": "task-manager", "title": "📊 任务管理器", "icon": "📊", "desc": "打开 Xfce 任务管理器"},
    {"action": "screenshot-full", "title": "📸 全屏截图", "icon": "📸", "desc": "全屏截图并保存"},
    {"action": "screenshot-region", "title": "🖼️ 区域截图", "icon": "🖼️", "desc": "拖框区域截图"},
    {"action": "screenshot-tool", "title": "✂️ 截图工具", "icon": "✂️", "desc": "打开截屏工具"},
    {"action": "window-left", "title": "⬅️ 左半屏", "icon": "⬅️", "desc": "当前窗口平铺到左半屏"},
    {"action": "window-right", "title": "➡️ 右半屏", "icon": "➡️", "desc": "当前窗口平铺到右半屏"},
    {"action": "window-max", "title": "⤢ 最大化 / 还原", "icon": "⤢", "desc": "最大化或还原当前窗口"},
    {"action": "minimize-window", "title": "➖ 最小化", "icon": "➖", "desc": "最小化当前窗口"},
    {"action": "close-window", "title": "❌ 关闭窗口", "icon": "❌", "desc": "关闭当前窗口"},
    {"action": "app-switcher", "title": "🔄 切换应用", "icon": "🔄", "desc": "打开窗口切换器"},
    {"action": "lock", "title": "🔒 锁定屏幕", "icon": "🔒", "desc": "锁定桌面"},
    {"action": "hub", "title": "🚀 应用库与控制中心", "icon": "🚀", "desc": "打开 Augus Hub"},
    {"action": "shortcuts", "title": "🧩 快捷指令", "icon": "🧩", "desc": "打开 Augus 快捷指令"},
    {"action": "quickuse", "title": "⌨️ 快速使用", "icon": "⌨️", "desc": "打开 AUGUS 快速使用"},
]


def effective_bindings(profile):
    if profile not in PROFILES:
        return []
    result = [copy.deepcopy(b) for b in PROFILES[profile]["bindings"]]
    have = {b["key"] for b in result}
    for b in COMMON_BINDINGS:
        if b["key"] not in have:
            result.append(copy.deepcopy(b))
            have.add(b["key"])
    return result


def all_managed_keys():
    keys = set()
    for name in PROFILES:
        for b in effective_bindings(name):
            keys.add(b["key"])
    return keys


def _ensure_dir():
    os.makedirs(config_dir(), exist_ok=True)


def load_state():
    try:
        with open(state_file(), encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, dict):
                return raw
    except (OSError, ValueError):
        pass
    return {"profile": "augus", "configured": False}


def save_state(state):
    _ensure_dir()
    tmp = state_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, state_file())


def current_profile():
    p = load_state().get("profile", "augus")
    return p if p in PROFILES else "augus"


def apply_profile(profile):
    if profile not in PROFILES:
        raise ValueError("未知快捷键方案: %s（可选: %s）" % (profile, " / ".join(PROFILES)))
    for key in sorted(all_managed_keys()):
        try:
            desktop_keys.remove_binding(key)
        except Exception:  # noqa: BLE001
            pass
    methods = set()
    failed = 0
    applied = 0
    for b in effective_bindings(profile):
        method = desktop_keys.set_binding(b["key"], b["command"])
        methods.add(method)
        if method == "failed":
            failed += 1
        else:
            applied += 1
    if "xfconf" in methods:
        method = "xfconf"
    elif "xml" in methods:
        method = "xml"
    else:
        method = "failed"
    state = {
        "profile": profile,
        "configured": failed == 0 and applied > 0,
        "applied": applied,
        "failed": failed,
        "method": method,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_state(state)
    return state


def status(include_bindings=False):
    st = load_state()
    prof = st.get("profile", "augus")
    if prof not in PROFILES:
        prof = "augus"
    info = {
        "profile": prof,
        "label": PROFILES[prof]["label"],
        "tagline": PROFILES[prof]["tagline"],
        "configured": bool(st.get("configured")),
        "method": st.get("method", ""),
        "updated_at": st.get("updated_at", ""),
        "profiles": [{"id": k, "label": v["label"], "short_label": v["short_label"],
                      "tagline": v["tagline"], "color": v["color"],
                      "count": len(effective_bindings(k))} for k, v in PROFILES.items()],
        "binding_count": len(effective_bindings(prof)),
        "bindings": effective_bindings(prof) if include_bindings else [],
        "actions": QUICK_ACTIONS,
    }
    return info


def run_action(action, timeout=12):
    """直接触发一个快捷使用动作（调用 helper，供 GUI/CLI 使用）。"""
    if not action or any(ch.isspace() for ch in action):
        return 1, "无效动作名"
    if not shutil.which(HELPER) and not os.path.exists(HELPER):
        return 1, "找不到快捷键助手: %s" % HELPER
    try:
        p = subprocess.run([HELPER, action], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=timeout)
        out = ((p.stdout or "") + (p.stderr or "")).strip()
        return p.returncode, out
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)
