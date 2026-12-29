#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus 快捷指令核心引擎（类 macOS 快捷指令的工作流）。

数据文件: ~/.config/augusos/shortcuts/shortcuts.json
每条快捷指令由有序步骤（动作块）构成，支持变量、输入、Shell、系统模式、主题、
帧生成、音量/亮度、打开应用/链接、通知、等待、截屏、锁屏、调用其他快捷指令等。
"""

import copy
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid

import desktop_keys

APP_NAME = "Augus 快捷指令"
CLI_BIN = "/usr/local/bin/augus-shortcuts"
MODE_LABELS = {
    "work": "Work 工作", "game": "Game 游戏", "studio": "Studio 工作站",
    "root": "Root 开发者", "server": "Server 纯命令行",
}
THEME_LABELS = {
    "auto": "自动", "dawn": "晨曦", "day": "晴昼", "dusk": "暮光",
    "night": "深夜", "next": "下一阶段",
}
FRAMEGEN_LABELS = {"on": "开启", "off": "关闭", "toggle": "切换"}
FRAMEGEN_MODE_LABELS = {"quality": "画质优先", "balanced": "均衡", "performance": "性能优先"}
NET_LABELS = {"smart": "智能", "balance": "均衡", "mptcp": "MPTCP", "failover": "故障切换", "turbo": "Turbo"}
ISLAND_LABELS = {"expand": "展开", "collapse": "收起", "toggle": "切换", "show": "显示", "hide": "隐藏"}
SHOT_LABELS = {"tool": "打开截屏工具", "full": "全屏截图并保存", "region": "区域截图并保存"}


class StepError(Exception):
    pass


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------
def config_dir():
    return os.environ.get("AUGUS_SHORTCUTS_DIR") or os.path.expanduser("~/.config/augusos/shortcuts")


def data_file():
    return os.path.join(config_dir(), "shortcuts.json")


def last_run_file():
    return os.path.join(config_dir(), "last-run.json")


def runs_log_file():
    return os.path.join(config_dir(), "runs.log")


def _ensure_dir():
    os.makedirs(config_dir(), exist_ok=True)


def slugify(name):
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-", (name or "").strip()).strip("-").lower()
    return s or "shortcut"


def _uuid():
    return "sc-" + uuid.uuid4().hex[:8]


def builtin_shortcuts():
    return [
        {
            "id": "focus-work", "name": "专注工作", "icon": "◐", "color": "#34d399",
            "description": "切到 Work 省电模式，关闭帧生成并提醒进入专注状态",
            "trigger": {"hotkey": ""},
            "steps": [
                {"type": "mode", "params": {"mode": "work"}},
                {"type": "framegen", "params": {"action": "off"}},
                {"type": "theme", "params": {"theme": "auto"}},
                {"type": "notify", "params": {"title": "专注工作", "message": "已切到 Work 省电模式，帧生成已关闭"}},
            ],
        },
        {
            "id": "game-boost", "name": "游戏加速", "icon": "◈", "color": "#a78bfa",
            "description": "切到 Game 游戏模式并开启帧生成（仅连接电源时可用）",
            "trigger": {"hotkey": ""},
            "steps": [
                {"type": "mode", "params": {"mode": "game"}},
                {"type": "framegen", "params": {"action": "on"}},
                {"type": "framegen_mode", "params": {"mode": "balanced"}},
                {"type": "notify", "params": {"title": "游戏加速", "message": "Game 模式与帧生成已就绪"}},
            ],
        },
        {
            "id": "night-glass", "name": "夜色玻璃", "icon": "◑", "color": "#fb923c",
            "description": "把 Liquid Glass 主题切到暮光阶段",
            "trigger": {"hotkey": ""},
            "steps": [
                {"type": "theme", "params": {"theme": "dusk"}},
                {"type": "notify", "params": {"title": "夜色玻璃", "message": "Liquid Glass 已切到暮光主题"}},
            ],
        },
        {
            "id": "quick-capture", "name": "快速截图", "icon": "◉", "color": "#38bdf8",
            "description": "打开 Xfce 截屏工具，可选全屏、区域或交互模式",
            "trigger": {"hotkey": ""},
            "steps": [
                {"type": "screenshot", "params": {"mode": "tool"}},
            ],
        },
        {
            "id": "hello-input", "name": "问候输入", "icon": "✎", "color": "#f472b6",
            "description": "示例：询问名字 → 生成问候语 → 桌面通知（演示输入与变量）",
            "trigger": {"hotkey": ""},
            "steps": [
                {"type": "input", "params": {"prompt": "请输入你的名字", "save_as": "name"}},
                {"type": "setvar", "params": {"name": "greeting", "value": "你好，{{name}}！欢迎使用 Augus 快捷指令。"}},
                {"type": "notify", "params": {"title": "Augus 快捷指令", "message": "{{greeting}}"}},
            ],
        },
    ]


def _normalize_shortcut(sc):
    sc = copy.deepcopy(sc) if isinstance(sc, dict) else {}
    sc.setdefault("id", _uuid())
    sc["id"] = str(sc.get("id") or _uuid())
    sc["name"] = str(sc.get("name") or "未命名快捷指令")
    sc.setdefault("description", "")
    sc.setdefault("icon", "⌘")
    sc.setdefault("color", "#0A84FF")
    if not isinstance(sc.get("trigger"), dict):
        sc["trigger"] = {}
    sc["trigger"].setdefault("hotkey", "")
    steps = sc.get("steps")
    sc["steps"] = steps if isinstance(steps, list) else []
    return sc


def _default_store():
    return {"version": 1, "shortcuts": [_normalize_shortcut(x) for x in builtin_shortcuts()]}


def load_store(seed=True):
    path = data_file()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("shortcuts"), list):
                raw["shortcuts"] = [_normalize_shortcut(x) for x in raw["shortcuts"]]
                raw.setdefault("version", 1)
                return raw
        except (OSError, ValueError):
            pass
    store = _default_store() if seed else {"version": 1, "shortcuts": []}
    if seed:
        try:
            save_store(store)
        except OSError:
            pass
    return store


def save_store(store):
    _ensure_dir()
    store["version"] = 1
    store["shortcuts"] = [_normalize_shortcut(x) for x in store.get("shortcuts", [])]
    tmp = data_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=1)
    os.replace(tmp, data_file())


def get_shortcuts():
    return load_store()["shortcuts"]


def find_shortcut(ref, shortcuts=None):
    ref = (ref or "").strip()
    items = shortcuts if shortcuts is not None else get_shortcuts()
    for sc in items:
        if sc["id"] == ref:
            return sc
    low = ref.lower()
    for sc in items:
        if sc["name"].strip().lower() == low:
            return sc
    for sc in items:
        if low and low in sc["name"].strip().lower():
            return sc
    return None


def save_shortcut(sc):
    sc = _normalize_shortcut(sc)
    store = load_store()
    items = store["shortcuts"]
    for i, old in enumerate(items):
        if old["id"] == sc["id"]:
            items[i] = sc
            break
    else:
        items.append(sc)
    save_store(store)
    return sc


def delete_shortcut(ref):
    store = load_store()
    sc = find_shortcut(ref, store["shortcuts"])
    if not sc:
        return False
    store["shortcuts"] = [x for x in store["shortcuts"] if x["id"] != sc["id"]]
    save_store(store)
    if sc.get("trigger", {}).get("hotkey"):
        try:
            desktop_keys.remove_binding(sc["trigger"]["hotkey"])
        except Exception:  # noqa: BLE001
            pass
    return True


def seed_builtins(force=False):
    store = load_store(seed=False)
    existing = store.get("shortcuts", [])
    if not existing or force:
        store = _default_store()
        save_store(store)
        return len(store["shortcuts"])
    ids = {x["id"] for x in existing}
    added = 0
    for b in _default_store()["shortcuts"]:
        if b["id"] not in ids:
            existing.append(b)
            added += 1
    if added:
        save_store(store)
    return added


def import_shortcuts(data, replace=False):
    if isinstance(data, str):
        with open(os.path.expanduser(data), encoding="utf-8") as f:
            data = json.load(f)
    incoming = data.get("shortcuts") if isinstance(data, dict) else data
    if not isinstance(incoming, list):
        raise ValueError("导入文件不是快捷指令列表")
    store = load_store()
    base = [] if replace else store["shortcuts"]
    by_id = {x["id"]: x for x in base}
    for raw in incoming:
        if not isinstance(raw, dict):
            continue
        sc = _normalize_shortcut(raw)
        if sc["id"] in by_id:
            # 保留原 ID 覆盖同名条目；若 ID 缺失重复则重新分配
            by_id[sc["id"]] = sc
        else:
            by_id[sc["id"]] = sc
    store["shortcuts"] = list(by_id.values())
    save_store(store)
    return len(store["shortcuts"])


def export_shortcuts(refs=None):
    items = get_shortcuts()
    if refs:
        chosen = []
        for ref in refs:
            sc = find_shortcut(ref, items)
            if sc:
                chosen.append(sc)
        items = chosen
    return {"version": 1, "app": APP_NAME, "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "shortcuts": copy.deepcopy(items)}


# ---------------------------------------------------------------------------
# 步骤定义
# ---------------------------------------------------------------------------
def _f(key, label, kind="text", default="", choices=None, placeholder=""):
    d = {"key": key, "label": label, "kind": kind, "default": default}
    if choices:
        d["choices"] = choices
    if placeholder:
        d["placeholder"] = placeholder
    return d


STEP_TYPES = {
    "mode": {
        "label": "切换系统模式", "icon": "◉", "color": "#0A84FF",
        "fields": [_f("mode", "目标模式", "choice", "work",
                      [(k, v) for k, v in MODE_LABELS.items()])],
    },
    "framegen": {
        "label": "系统级帧生成", "icon": "✦", "color": "#30D158",
        "fields": [_f("action", "操作", "choice", "toggle",
                      [(k, v) for k, v in FRAMEGEN_LABELS.items()])],
    },
    "framegen_mode": {
        "label": "帧生成档位", "icon": "✧", "color": "#30D158",
        "fields": [_f("mode", "档位", "choice", "balanced",
                      [(k, v) for k, v in FRAMEGEN_MODE_LABELS.items()])],
    },
    "theme": {
        "label": "液态玻璃主题", "icon": "◐", "color": "#bf5af2",
        "fields": [_f("theme", "主题阶段", "choice", "auto",
                      [(k, v) for k, v in THEME_LABELS.items()])],
    },
    "net_mode": {
        "label": "多链路网络策略", "icon": "⇄", "color": "#64D2FF",
        "fields": [_f("mode", "网络策略", "choice", "smart",
                      [(k, v) for k, v in NET_LABELS.items()])],
    },
    "island": {
        "label": "灵动岛控制", "icon": "▭", "color": "#64D2FF",
        "fields": [_f("action", "操作", "choice", "toggle",
                      [(k, v) for k, v in ISLAND_LABELS.items()])],
    },
    "open_app": {
        "label": "打开应用 / 命令", "icon": "▸", "color": "#FF9F0A",
        "fields": [_f("command", "应用命令或 .desktop ID", "text", "thunar",
                      placeholder="例如 firefox、thunar、libreoffice --writer 或 应用 .desktop ID")],
    },
    "open_url": {
        "label": "打开网址", "icon": "⌁", "color": "#FF9F0A",
        "fields": [_f("url", "网址", "text", "https://", placeholder="https://example.com")],
    },
    "open_path": {
        "label": "打开文件 / 文件夹", "icon": "▤", "color": "#FF9F0A",
        "fields": [_f("path", "路径", "text", "~/", placeholder="~/Documents 或 /etc/os-release")],
    },
    "shell": {
        "label": "运行 Shell 命令", "icon": ">_", "color": "#8E8E93",
        "fields": [_f("command", "命令（支持 {{变量}}）", "text", "echo hello",
                      placeholder="echo {{name}}"),
                   _f("save_as", "输出保存为变量（可空）", "text", "", placeholder="例如 result")],
    },
    "notify": {
        "label": "发送桌面通知", "icon": "●", "color": "#FFD60A",
        "fields": [_f("title", "标题", "text", "Augus 快捷指令"),
                   _f("message", "内容（支持 {{变量}}）", "text", "已完成", placeholder="{{greeting}}")],
    },
    "input": {
        "label": "询问输入", "icon": "✎", "color": "#f472b6",
        "fields": [_f("prompt", "提示语", "text", "请输入内容"),
                   _f("save_as", "保存为变量", "text", "input", placeholder="例如 name")],
    },
    "setvar": {
        "label": "设置变量", "icon": "＝", "color": "#f472b6",
        "fields": [_f("name", "变量名", "text", "value"),
                   _f("value", "值（支持 {{变量}}）", "text", "")],
    },
    "delay": {
        "label": "等待", "icon": "◷", "color": "#8E8E93",
        "fields": [_f("seconds", "秒数（0-300）", "text", "1")],
    },
    "volume": {
        "label": "设置音量", "icon": "♪", "color": "#FF9F0A",
        "fields": [_f("value", "0-100 或 mute", "text", "50", placeholder="50 或 mute")],
    },
    "brightness": {
        "label": "设置屏幕亮度", "icon": "☀", "color": "#FFD60A",
        "fields": [_f("value", "亮度百分比 1-100", "text", "70")],
    },
    "screenshot": {
        "label": "屏幕截图", "icon": "▣", "color": "#38bdf8",
        "fields": [_f("mode", "方式", "choice", "tool",
                      [(k, v) for k, v in SHOT_LABELS.items()])],
    },
    "lock": {
        "label": "锁定屏幕", "icon": "", "color": "#FF453A",
        "fields": [],
    },
    "shortcut": {
        "label": "运行另一个快捷指令", "icon": "⇢", "color": "#5E5CE6",
        "fields": [_f("target", "快捷指令名称或 ID", "text", "", placeholder="例如 快速截图")],
    },
}


def list_step_types():
    return [{"type": k, "label": v["label"], "icon": v["icon"], "color": v["color"],
             "fields": copy.deepcopy(v["fields"])} for k, v in STEP_TYPES.items()]


def default_step(stype):
    if stype not in STEP_TYPES:
        raise StepError("未知步骤类型: %s" % stype)
    params = {}
    for f in STEP_TYPES[stype]["fields"]:
        params[f["key"]] = f.get("default", "")
    return {"type": stype, "params": params}


def step_param(step, key, default=""):
    params = step.get("params") if isinstance(step.get("params"), dict) else {}
    val = params.get(key, default)
    return default if val is None else val


def summarize_step(step):
    if not isinstance(step, dict):
        return "无效步骤"
    t = step.get("type", "")
    p = step.get("params") if isinstance(step.get("params"), dict) else {}
    if t == "mode":
        return "切换到 %s" % MODE_LABELS.get(p.get("mode"), p.get("mode", "?"))
    if t == "framegen":
        return "%s系统级帧生成" % FRAMEGEN_LABELS.get(p.get("action"), p.get("action", "?"))
    if t == "framegen_mode":
        return "帧生成档位设为 %s" % FRAMEGEN_MODE_LABELS.get(p.get("mode"), p.get("mode", "?"))
    if t == "theme":
        return "主题切到 %s" % THEME_LABELS.get(p.get("theme"), p.get("theme", "?"))
    if t == "net_mode":
        return "网络策略设为 %s" % NET_LABELS.get(p.get("mode"), p.get("mode", "?"))
    if t == "island":
        return "灵动岛:%s" % ISLAND_LABELS.get(p.get("action"), p.get("action", "?"))
    if t == "open_app":
        return "打开应用 %s" % p.get("command", "")
    if t == "open_url":
        return "打开网址 %s" % p.get("url", "")
    if t == "open_path":
        return "打开路径 %s" % p.get("path", "")
    if t == "shell":
        return "运行命令: %s" % p.get("command", "")
    if t == "notify":
        return "通知: %s" % p.get("message", "")
    if t == "input":
        return "询问输入: %s → {{%s}}" % (p.get("prompt", ""), p.get("save_as", "input"))
    if t == "setvar":
        return "设置变量 %s = %s" % (p.get("name", ""), p.get("value", ""))
    if t == "delay":
        return "等待 %s 秒" % p.get("seconds", "1")
    if t == "volume":
        return "音量设为 %s" % p.get("value", "")
    if t == "brightness":
        return "亮度设为 %s%%" % p.get("value", "")
    if t == "screenshot":
        return SHOT_LABELS.get(p.get("mode"), "屏幕截图")
    if t == "lock":
        return "锁定屏幕"
    if t == "shortcut":
        return "运行快捷指令: %s" % p.get("target", "")
    return STEP_TYPES.get(t, {}).get("label", t or "未知步骤")


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------
_PLACEHOLDER = re.compile(r"\{\{\s*([\w.\-]+)\s*\}\}")


def render(template, variables):
    def repl(m):
        k = m.group(1)
        return str(variables.get(k, m.group(0)))
    return _PLACEHOLDER.sub(repl, "" if template is None else str(template))


def _run(cmd, timeout=20, capture=True):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                           stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                           text=True, timeout=timeout)
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def _run_priv(args, timeout=30):
    if os.geteuid() == 0:
        return _run(args, timeout=timeout)
    last = "未找到提权方式（sudo / pkexec）"
    for prefix in (["sudo", "-n"], ["pkexec"]):
        if not shutil.which(prefix[0]):
            continue
        rc, out = _run(prefix + list(args), timeout=timeout)
        if rc == 0:
            return rc, out
        last = out
        if prefix[0] == "pkexec":
            break
    return 1, last


def _spawn(cmd):
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, start_new_session=True)
        return True, "已启动: %s" % " ".join(cmd[:2])
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _clip(text, limit=200):
    text = (text or "").replace("\n", " ⏎ ").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _execute_step(step, variables, input_state, dry_run=False, depth=0):
    stype = step.get("type")
    if stype not in STEP_TYPES:
        raise StepError("未知步骤类型: %s" % stype)
    p = step.get("params") if isinstance(step.get("params"), dict) else {}
    r = lambda key, default="": render(p.get(key, default), variables)  # noqa: E731
    if dry_run:
        return True, "dry-run: %s" % summarize_step(step)

    if stype == "mode":
        mode = r("mode", "work")
        if mode not in MODE_LABELS:
            return False, "未知模式: %s" % mode
        rc, out = _run_priv(["/usr/local/bin/augus-mode", "set", mode])
        return rc == 0, _clip(out or ("已切到 %s" % MODE_LABELS[mode]))
    if stype == "framegen":
        action = r("action", "toggle")
        if action not in FRAMEGEN_LABELS:
            return False, "未知操作: %s" % action
        rc, out = _run_priv(["/usr/local/bin/augus-framegen", action])
        return rc == 0, _clip(out or ("帧生成 %s" % FRAMEGEN_LABELS[action]))
    if stype == "framegen_mode":
        mode = r("mode", "balanced")
        if mode not in FRAMEGEN_MODE_LABELS:
            return False, "未知帧生成档位: %s" % mode
        rc, out = _run_priv(["/usr/local/bin/augus-framegen", "set", mode])
        return rc == 0, _clip(out or ("帧生成档位: %s" % FRAMEGEN_MODE_LABELS[mode]))
    if stype == "theme":
        theme = r("theme", "auto")
        if theme not in THEME_LABELS:
            return False, "未知主题: %s" % theme
        rc, out = _run(["/usr/local/bin/augus", "theme", theme])
        return rc == 0, _clip(out or ("主题: %s" % THEME_LABELS[theme]))
    if stype == "net_mode":
        mode = r("mode", "smart")
        if mode not in NET_LABELS:
            return False, "未知网络策略: %s" % mode
        rc, out = _run(["/usr/local/bin/augus", "net", "mode", mode])
        return rc == 0, _clip(out or ("网络策略: %s" % NET_LABELS[mode]))
    if stype == "island":
        action = r("action", "toggle")
        if action not in ISLAND_LABELS:
            return False, "未知灵动岛操作: %s" % action
        rc, out = _run(["/usr/local/bin/augus-island-ctl", action])
        return rc == 0, _clip(out or ("灵动岛: %s" % ISLAND_LABELS[action]))
    if stype == "open_app":
        target = r("command", "").strip()
        if not target:
            return False, "未填写应用命令"
        if target.lower().startswith(("http://", "https://")):
            cmd = ["xdg-open", target]
        elif target.endswith(".desktop"):
            cmd = ["gtk-launch", target.replace(".desktop", "") if os.path.isabs(target) else target]
        else:
            try:
                cmd = shlex.split(target)
            except ValueError as exc:
                return False, "命令解析失败: %s" % exc
        return _spawn(cmd)
    if stype == "open_url":
        url = r("url", "").strip()
        if not re.match(r"^https?://", url, re.I):
            return False, "网址需要以 http:// 或 https:// 开头"
        return _spawn(["xdg-open", url])
    if stype == "open_path":
        path = os.path.expanduser(r("path", "").strip())
        if not path or not os.path.exists(path):
            return False, "路径不存在: %s" % path
        return _spawn(["xdg-open", path])
    if stype == "shell":
        cmd = r("command", "").strip()
        if not cmd:
            return False, "未填写命令"
        rc, out = _run(["bash", "-lc", cmd], timeout=30)
        save_as = r("save_as", "").strip()
        if rc == 0 and save_as:
            variables[save_as] = out
        return rc == 0, _clip(out or ("退出码 %d" % rc))
    if stype == "notify":
        title = r("title", APP_NAME) or APP_NAME
        message = r("message", "")
        ok_bin = shutil.which("notify-send")
        if ok_bin:
            rc, out = _run(["notify-send", "-a", APP_NAME, "-i", "augusos", title, message], timeout=5)
            return True, "通知已发送" if rc == 0 else "通知失败（%s）" % _clip(out, 80)
        print("[%s] %s: %s" % (APP_NAME, title, message), file=sys.stderr)
        return True, "通知（无 notify-send，已输出到终端）: %s" % _clip(message, 80)
    if stype == "input":
        prompt = r("prompt", "请输入内容")
        save_as = r("save_as", "input").strip() or "input"
        if input_state["idx"] >= len(input_state["values"]):
            raise StepError("步骤需要输入「%s」，但没有提供输入值" % prompt)
        val = str(input_state["values"][input_state["idx"]])
        input_state["idx"] += 1
        variables[save_as] = val
        if save_as != "input":
            variables["input"] = val
        return True, "已输入 → {{%s}}" % save_as
    if stype == "setvar":
        name = r("name", "").strip()
        if not re.match(r"^[A-Za-z_][\w.\-]*$", name):
            return False, "变量名不合法: %s" % name
        variables[name] = r("value", "")
        return True, "%s = %s" % (name, _clip(variables[name], 100))
    if stype == "delay":
        try:
            sec = max(0.0, min(300.0, float(r("seconds", "1"))))
        except ValueError:
            return False, "等待秒数必须是数字"
        time.sleep(sec)
        return True, "已等待 %.1f 秒" % sec
    if stype == "volume":
        val = r("value", "50").strip().lower()
        if val == "mute":
            rc, out = _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"])
            return rc == 0, _clip(out or "已静音")
        try:
            n = max(0, min(100, int(float(val))))
        except ValueError:
            return False, "音量需要 0-100 或 mute"
        rc, out = _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "%d%%" % n])
        return rc == 0, _clip(out or ("音量 %d%%" % n))
    if stype == "brightness":
        try:
            n = max(1, min(100, int(float(r("value", "70")))))
        except ValueError:
            return False, "亮度需要 1-100"
        rc, out = _run(["brightnessctl", "set", "%d%%" % n])
        return rc == 0, _clip(out or ("亮度 %d%%" % n))
    if stype == "screenshot":
        mode = r("mode", "tool")
        if mode == "tool":
            return _spawn(["xfce4-screenshooter"])
        shot_dir = os.path.expanduser("~/Pictures/Screenshots")
        try:
            os.makedirs(shot_dir, exist_ok=True)
        except OSError as exc:
            return False, "无法创建截图目录: %s" % exc
        flag = "-f" if mode == "full" else "-r" if mode == "region" else None
        if flag is None:
            return False, "未知截图方式: %s" % mode
        return _spawn(["xfce4-screenshooter", flag, "-s", shot_dir])
    if stype == "lock":
        return _spawn(["xflock4"])
    if stype == "shortcut":
        target_ref = r("target", "").strip()
        if not target_ref:
            return False, "未填写要运行的快捷指令"
        if depth >= 5:
            return False, "快捷指令嵌套过深（最多 5 层）"
        target = find_shortcut(target_ref)
        if not target:
            return False, "找不到快捷指令: %s" % target_ref
        res = _execute_shortcut(target, input_state, dry_run=False, depth=depth + 1)
        return res.get("ok", False), _clip(res.get("summary") or ("子快捷指令: %s" % target["name"]))
    return False, "未实现的步骤类型: %s" % stype


def count_input_steps(shortcut):
    prompts = []
    for step in shortcut.get("steps", []):
        if isinstance(step, dict) and step.get("type") == "input":
            prompts.append(step_param(step, "prompt", "请输入内容"))
    return prompts


def _execute_shortcut(shortcut, input_state, dry_run=False, depth=0, log_cb=None):
    started = time.time()
    result = {
        "ok": True, "shortcut_id": shortcut["id"], "name": shortcut["name"],
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "started_ts": started, "dry_run": dry_run, "steps": [], "variables": {},
        "summary": "",
    }
    variables = {"input": ""}
    steps = shortcut.get("steps", [])
    if not steps:
        result["ok"] = False
        result["error"] = "该快捷指令没有任何步骤"
        result["summary"] = "失败: 没有任何步骤"
    else:
        for idx, step in enumerate(steps):
            label = summarize_step(step)
            if log_cb:
                log_cb("▶ [%d/%d] %s" % (idx + 1, len(steps), label))
            rec = {"index": idx + 1, "type": step.get("type"), "label": label,
                   "ok": True, "detail": ""}
            try:
                ok, detail = _execute_step(step, variables, input_state, dry_run=dry_run, depth=depth)
            except StepError as exc:
                ok, detail = False, str(exc)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, "内部错误: %s" % exc
            rec["ok"] = bool(ok)
            rec["detail"] = detail
            result["steps"].append(rec)
            if log_cb:
                log_cb("   %s %s" % ("✓" if ok else "✗", detail))
            if not ok:
                result["ok"] = False
                result["error"] = detail
                result["summary"] = "失败于第 %d 步: %s" % (idx + 1, label)
                break
        if result["ok"]:
            result["summary"] = "完成 %d 个步骤" % len(result["steps"])
    result["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    result["duration_ms"] = int((time.time() - started) * 1000)
    result["variables"] = {k: v for k, v in variables.items() if isinstance(v, str)}
    return result


def run_shortcut(shortcut, inputs=None, dry_run=False, log_cb=None):
    """运行快捷指令对象；inputs 为 input 步骤预先收集的值列表。"""
    sc = _normalize_shortcut(shortcut)
    state = {"values": list(inputs or []), "idx": 0}
    result = _execute_shortcut(sc, state, dry_run=dry_run, log_cb=log_cb)
    if not dry_run:
        try:
            _ensure_dir()
            with open(last_run_file(), "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
        except OSError:
            pass
        try:
            _ensure_dir()
            line = {
                "ts": result["started_at"], "shortcut_id": result["shortcut_id"],
                "name": result["name"], "ok": result["ok"], "summary": result["summary"],
                "duration_ms": result["duration_ms"],
            }
            with open(runs_log_file(), "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return result


def run_shortcut_ref(ref, inputs=None, dry_run=False, log_cb=None):
    sc = find_shortcut(ref)
    if not sc:
        return {"ok": False, "error": "找不到快捷指令: %s" % ref,
                "summary": "找不到快捷指令: %s" % ref, "steps": []}
    return run_shortcut(sc, inputs=inputs, dry_run=dry_run, log_cb=log_cb)


def get_last_run():
    try:
        with open(last_run_file(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 全局快捷键绑定
# ---------------------------------------------------------------------------
def shortcut_command(ref):
    sc = find_shortcut(ref) if not isinstance(ref, dict) else ref
    sid = sc["id"] if sc else str(ref)
    return "%s run %s" % (CLI_BIN, shlex.quote(sid))


def bind_hotkey(ref, keyspec):
    """绑定快捷键到快捷指令（写入 Xfce custom shortcuts，支持 xfconf 或 XML 回退）。"""
    sc = find_shortcut(ref)
    if not sc:
        raise ValueError("找不到快捷指令: %s" % ref)
    old = (sc.get("trigger") or {}).get("hotkey") or ""
    keyspec = (keyspec or "").strip()
    if old and old != keyspec:
        try:
            desktop_keys.remove_binding(old)
        except Exception:  # noqa: BLE001
            pass
    sc.setdefault("trigger", {})["hotkey"] = keyspec
    save_shortcut(sc)
    if not keyspec:
        return {"ok": True, "method": "cleared", "hotkey": "", "command": ""}
    cmd = shortcut_command(sc)
    method = desktop_keys.set_binding(keyspec, cmd)
    return {"ok": method != "failed", "method": method, "hotkey": keyspec, "command": cmd}
