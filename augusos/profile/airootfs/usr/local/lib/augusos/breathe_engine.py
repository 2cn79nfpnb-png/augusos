#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus Breathe 呼吸引擎（V1.0.0 原型）。

定位：一个白盒、可编辑、可撤销的系统自适应引擎。
  · 普通模式（Work/Game/Studio/Server）：只读诊断 + 生成可编辑提案，不修改系统；
  · Root 模式：允许执行提案中的白名单动作，执行前自动快照，执行后验证，失败/无改善回滚；
  · 所有配置、提示词、规则、提案都是用户可编辑的 JSON / Markdown 文件；
  · 硬规则：系统修改只允许在 Root 模式下进行（不受用户配置关闭）。

边界：本原型不实现任意“GPU 模拟 CPU”或无人监督的内核重写；AI 规划器是可选后端，
未配置 AI 或调用失败时回退到本地规则分析器；`command.run` 仅允许破坏性风险并在执行时
要求显式 --allow-destructive。
"""
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

VERSION = "V1.0.0"
HERE = os.path.dirname(os.path.realpath(__file__))
REPO_DEFAULTS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "etc", "augusos", "breathe"))
LOCAL_BIN = os.path.normpath(os.path.join(HERE, "..", "..", "bin"))
HARD_MODE = "root"
RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "destructive": 3}
ALLOWED_RISK = tuple(RISK_ORDER)
ALLOWED_ACTIONS = (
    "theme.set", "sysctl.set", "file.write", "service.set", "package.set",
    "mode.power", "memory.drop_caches", "command.run",
)
THEME_MODES = ("light", "dark", "auto", "night")
SERVICE_RE = re.compile(r"^[A-Za-z0-9_.@-]+\.service$")
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]+$")
SYSCTL_KEY_RE = re.compile(r"^(vm|net|kernel|fs|dev|sunrpc)\.[A-Za-z0-9_.-]+$")
SYSCTL_VAL_RE = re.compile(r"^[A-Za-z0-9 _.+-]+$")
UNIT_RE = re.compile(r"^[A-Za-z0-9_.@:-]+$")

DEFAULT_CONFIG = {
    "enabled": True, "planner": "auto", "require_root_mode": True,
    "auto_verify": True, "keep_snapshots": 50, "keep_proposals": 80,
    "ai_timeout": 45, "locked_fields": [],
}
DEFAULT_AUTONOMY = {
    "appearance": "auto", "user_config": "auto", "system_tuning": "confirm",
    "service": "confirm", "package": "confirm", "destructive": "confirm",
}
DEFAULT_PROFILE = {"name": "我的 Augus OS", "preferences": {}, "dislikes": [], "locked_fields": []}
DEFAULT_PROMPT = "你是 Augus OS 的 Augus Breathe 呼吸引擎规划器，只输出 JSON 修改提案。"


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today():
    return datetime.datetime.now().strftime("%Y%m%d")


def _config_dir():
    return os.environ.get("AUGUS_BREATHE_CONFIG") or os.path.expanduser("~/.config/augusos/breathe")


def _state_dir():
    base = os.environ.get("AUGUS_BREATHE_STATE")
    if not base:
        xdg = os.environ.get("XDG_STATE_HOME")
        base = os.path.join(xdg, "augusos", "breathe") if xdg else os.path.expanduser("~/.local/state/augusos/breathe")
    return base


def _defaults_dir():
    env = os.environ.get("AUGUS_BREATHE_DEFAULTS")
    if env and os.path.isdir(env):
        return env
    if os.path.isdir("/etc/augusos/breathe"):
        return "/etc/augusos/breathe"
    if os.path.isdir(REPO_DEFAULTS):
        return REPO_DEFAULTS
    return ""


def _sysctl_dir():
    return os.environ.get("AUGUS_BREATHE_SYSCTL_DIR") or "/etc/sysctl.d"


def sysctl_file():
    return os.path.join(_sysctl_dir(), "99-augus-breathe.conf")


def _proposals_dir():
    return os.path.join(_config_dir(), "proposals")


def _rules_dir():
    return os.path.join(_config_dir(), "rules.d")


def _prompt_path():
    return os.path.join(_config_dir(), "prompts", "system.md")


def _history_path():
    return os.path.join(_config_dir(), "history.jsonl")


def _snapshots_dir():
    return os.path.join(_state_dir(), "snapshots")


def _readings_path():
    return os.path.join(_state_dir(), "readings.jsonl")


def _bin(name):
    p = shutil.which(name)
    if p:
        return p
    cand = os.path.join("/usr/local/bin", name)
    if os.path.exists(cand):
        return cand
    cand = os.path.join(LOCAL_BIN, name)
    return cand if os.path.exists(cand) else name


def _run(argv, timeout=30, env=None):
    try:
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=timeout, env=env)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except FileNotFoundError:
        return 127, "", "找不到命令：%s" % argv[0]
    except subprocess.TimeoutExpired:
        return 124, "", "命令超时：%s" % argv[0]
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, (dict, list)) else default
    except Exception:  # noqa: BLE001
        return default


def _atomic_write(path, text, mode=None):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)


def _write_json(path, obj, mode=0o600):
    _atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n", mode)


def _append_jsonl(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, mode=0o700, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def ensure_user_config():
    """把系统默认配置复制到用户可编辑目录；已存在的用户文件绝不覆盖。"""
    cdir = _config_dir()
    for d in (cdir, _proposals_dir(), _rules_dir(), os.path.join(cdir, "prompts")):
        os.makedirs(d, mode=0o700, exist_ok=True)
    ddir = _defaults_dir()
    simple = [("config.json", DEFAULT_CONFIG), ("autonomy.json", DEFAULT_AUTONOMY), ("profile.json", DEFAULT_PROFILE)]
    for rel, fallback in simple:
        dst = os.path.join(cdir, rel)
        if not os.path.exists(dst):
            src = os.path.join(ddir, rel) if ddir else ""
            if src and os.path.exists(src):
                shutil.copyfile(src, dst)
            else:
                _write_json(dst, fallback)
            try:
                os.chmod(dst, 0o600)
            except OSError:
                pass
    dst_prompt = _prompt_path()
    if not os.path.exists(dst_prompt):
        src = os.path.join(ddir, "prompts", "system.md") if ddir else ""
        if src and os.path.exists(src):
            os.makedirs(os.path.dirname(dst_prompt), mode=0o700, exist_ok=True)
            shutil.copyfile(src, dst_prompt)
        else:
            _atomic_write(dst_prompt, DEFAULT_PROMPT + "\n", 0o600)
    existing_rules = [f for f in os.listdir(_rules_dir()) if f.endswith(".json")] if os.path.isdir(_rules_dir()) else []
    if not existing_rules and ddir and os.path.isdir(os.path.join(ddir, "rules.d")):
        for fn in os.listdir(os.path.join(ddir, "rules.d")):
            src = os.path.join(ddir, "rules.d", fn)
            if os.path.isfile(src):
                shutil.copyfile(src, os.path.join(_rules_dir(), fn))
    return cdir


def load_config():
    ensure_user_config()
    cfg = _read_json(os.path.join(_config_dir(), "config.json"), {}) or {}
    out = dict(DEFAULT_CONFIG)
    out.update(cfg if isinstance(cfg, dict) else {})
    return out


def load_profile():
    ensure_user_config()
    prof = _read_json(os.path.join(_config_dir(), "profile.json"), {}) or {}
    out = dict(DEFAULT_PROFILE)
    out.update(prof if isinstance(prof, dict) else {})
    return out


def load_autonomy():
    ensure_user_config()
    a = _read_json(os.path.join(_config_dir(), "autonomy.json"), {}) or {}
    out = dict(DEFAULT_AUTONOMY)
    out.update(a if isinstance(a, dict) else {})
    return out


# --------------------------------------------------------------------------- mode / root gate
def current_mode():
    path = os.path.join(os.environ.get("AUGUS_MODE_STATE", "/run/augusos/mode"), "current")
    txt = _read_text(path).strip()
    if txt in ("work", "game", "studio", "root", "server"):
        return txt
    rc, out, _ = _run([_bin("augus-mode"), "status", "--json"], timeout=6)
    if rc == 0:
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                cur = json.loads(m.group(0)).get("current")
                if cur in ("work", "game", "studio", "root", "server"):
                    return cur
            except Exception:  # noqa: BLE001
                pass
    return "work"


def _test_nonroot_allowed():
    return os.environ.get("AUGUS_BREATHE_TEST_ALLOW_NONROOT") == "1"


def root_gate():
    """唯一执行门禁：必须在 Root 模式；并且进程是 root（测试钩子除外）。"""
    mode = current_mode()
    if mode != HARD_MODE:
        return False, "当前模式为 %s；AI 修改只能在 Root 模式下执行。提案已保存，切到 🔓 Root 模式后再 apply。" % mode, mode
    if os.geteuid() != 0 and not _test_nonroot_allowed():
        return False, "当前处于 Root 模式但进程不是 root，无法执行系统修改；请在 Root 会话中以 root 运行。", mode
    return True, "Root 模式 + %s 权限，允许在快照保护下执行修改。" % ("root" if os.geteuid() == 0 else "测试"), mode


# --------------------------------------------------------------------------- validation
def _norm_action_risk(kind, risk):
    default = {
        "theme.set": "low", "sysctl.set": "low", "file.write": "medium",
        "service.set": "medium", "package.set": "medium", "mode.power": "low",
        "memory.drop_caches": "low", "command.run": "destructive",
    }.get(kind, "medium")
    r = str(risk or default).lower()
    return r if r in RISK_ORDER else None


def _allowed_roots():
    roots = [
        os.path.realpath(os.path.expanduser("~/.config/augusos")),
        os.path.realpath("/etc/augusos"),
        os.path.realpath("/etc/sysctl.d"),
        os.path.realpath("/etc/systemd/system"),
    ]
    extra = os.environ.get("AUGUS_BREATHE_ALLOW_ROOTS", "")
    for p in extra.split(":"):
        if p.strip():
            roots.append(os.path.realpath(os.path.expanduser(p.strip())))
    return roots


def validate_write_path(path):
    if not isinstance(path, str) or not path.strip():
        return False, "path 为空"
    raw = os.path.expanduser(path.strip())
    if not os.path.isabs(raw):
        return False, "path 必须是绝对路径或 ~/ 开头"
    # 拒绝路径中包含 ..（即使 abspath 能规范化，也显式拒绝，避免歧义）
    if ".." in raw.split(os.sep):
        return False, "path 不允许包含 .."
    real_parent = os.path.realpath(os.path.dirname(raw))
    real_target = os.path.join(real_parent, os.path.basename(raw))
    if os.path.islink(raw):
        return False, "拒绝写入符号链接：%s" % raw
    allowed = False
    for root in _allowed_roots():
        try:
            if os.path.commonpath([root, real_target]) == root and real_target != root:
                allowed = True
                break
        except ValueError:
            continue
    if not allowed:
        return False, "路径不在可编辑白名单：%s（允许 ~/.config/augusos、/etc/augusos、/etc/sysctl.d、/etc/systemd/system）" % raw
    return True, raw


def validate_action(action):
    """返回 (ok, error, normalized_action)。"""
    if not isinstance(action, dict):
        return False, "动作必须是对象", None
    kind = action.get("type")
    if kind not in ALLOWED_ACTIONS:
        return False, "不支持的动作类型：%s" % kind, None
    a = dict(action)
    rim = _norm_action_risk(kind, a.get("risk"))
    if rim is None:
        return False, "风险等级无效（low/medium/high/destructive）", None
    a["risk"] = rim
    if kind == "theme.set":
        if a.get("mode") not in THEME_MODES:
            return False, "theme.set.mode 必须是 light/dark/auto/night", None
        return True, "", a
    if kind == "sysctl.set":
        vals = a.get("values")
        if not isinstance(vals, dict) or not vals:
            return False, "sysctl.set.values 必须是非空对象", None
        clean = {}
        for k, v in vals.items():
            if not isinstance(k, str) or not SYSCTL_KEY_RE.match(k):
                return False, "sysctl 键非法：%r" % (k,)
            sv = str(v).strip()
            if not SYSCTL_VAL_RE.match(sv) or len(sv) > 64:
                return False, "sysctl 值非法：%s=%r" % (k, v)
            clean[k] = sv
        a["values"] = clean
        return True, "", a
    if kind == "file.write":
        ok, res = validate_write_path(a.get("path", ""))
        if not ok:
            return False, res, None
        content = a.get("content")
        if not isinstance(content, str):
            return False, "file.write.content 必须是字符串", None
        if len(content.encode("utf-8")) > 200000:
            return False, "file.write.content 超过 200KB 限制", None
        a["path"] = res
        return True, "", a
    if kind == "service.set":
        unit = a.get("unit", "")
        if not isinstance(unit, str) or not SERVICE_RE.match(unit):
            return False, "service.set.unit 必须是 xxx.service", None
        if a.get("state") not in ("enable", "disable"):
            return False, "service.set.state 必须是 enable/disable", None
        return True, "", a
    if kind == "package.set":
        state_ = a.get("state")
        if state_ not in ("install", "remove", "clean"):
            return False, "package.set.state 必须是 install/remove/clean", None
        if state_ == "clean":
            a["name"] = a.get("name") or "apt"
            return True, "", a
        name = a.get("name", "")
        if not isinstance(name, str) or not PKG_RE.match(name):
            return False, "package.set.name 非法", None
        return True, "", a
    if kind == "mode.power":
        if a.get("profile") not in ("powersave", "performance"):
            return False, "mode.power.profile 必须是 powersave/performance", None
        return True, "", a
    if kind == "memory.drop_caches":
        return True, "", a
    if kind == "command.run":
        argv = a.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x != "" for x in argv):
            return False, "command.run.argv 必须是非空字符串数组（不使用 shell）", None
        if len(argv) > 64:
            return False, "command.run.argv 过长", None
        try:
            t = int(a.get("timeout", 60))
        except Exception:  # noqa: BLE001
            return False, "command.run.timeout 非法", None
        if t < 1 or t > 300:
            return False, "command.run.timeout 必须在 1..300 秒", None
        a["timeout"] = t
        if a["risk"] != "destructive":
            return False, "command.run 必须标记 risk=destructive，并在 apply 时显式 --allow-destructive", None
        undo = a.get("undo_argv")
        if undo is not None and (not isinstance(undo, list) or not all(isinstance(x, str) and x for x in undo)):
            return False, "command.run.undo_argv 必须是字符串数组", None
        return True, "", a
    return False, "未知动作", None


def validate_verify(v):
    if not isinstance(v, dict):
        return False, "verify 项必须是对象"
    t = v.get("type")
    if t == "theme_mode":
        return (v.get("mode") in THEME_MODES), "verify.theme_mode.mode 非法"
    if t == "file_contains":
        return (bool(v.get("path")) and isinstance(v.get("text"), str) and bool(v.get("text"))), "verify.file_contains 需要 path 与 text"
    if t == "command_exit_zero":
        argv = v.get("argv")
        return (isinstance(argv, list) and bool(argv) and all(isinstance(x, str) and x for x in argv)), "verify.command_exit_zero 需要 argv"
    return False, "不支持的 verify.type：%s" % t


def validate_proposal(p):
    errors = []
    if not isinstance(p, dict):
        return ["提案必须是 JSON 对象"]
    if not isinstance(p.get("title"), str) or not p.get("title", "").strip():
        errors.append("缺少 title")
    acts = p.get("actions")
    if not isinstance(acts, list):
        errors.append("actions 必须是数组")
    else:
        for i, a in enumerate(acts):
            ok, err, _ = validate_action(a)
            if not ok:
                errors.append("动作 #%d：%s" % (i + 1, err))
    for i, v in enumerate(p.get("verify") or []):
        ok, err = validate_verify(v)
        if not ok:
            errors.append("验证 #%d：%s" % (i + 1, err))
    return errors


# --------------------------------------------------------------------------- context & heuristic planner
def _meminfo():
    out = {}
    for line in _read_text("/proc/meminfo").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            parts = v.strip().split()
            if parts and parts[0].isdigit():
                out[k] = int(parts[0]) * (1024 if len(parts) > 1 and parts[1] == "kB" else 1)
    return out


def _theme_now():
    return _read_text(os.path.expanduser("~/.config/augusos/theme-mode")).strip() or "auto"


def _read_sysctl_file():
    vals = {}
    for line in _read_text(sysctl_file()).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip()
    return vals


def collect_context():
    mi = _meminfo()
    total = mi.get("MemTotal", 0)
    avail = mi.get("MemAvailable", mi.get("MemFree", 0))
    stotal = mi.get("SwapTotal", 0)
    sfree = mi.get("SwapFree", 0)
    try:
        load1 = float(_read_text("/proc/loadavg").split()[0])
    except Exception:  # noqa: BLE001
        load1 = 0.0
    try:
        du = shutil.disk_usage(os.path.expanduser("~"))
        disk_total, disk_used, disk_pct = du.total, du.used, round(du.used * 100.0 / max(1, du.total), 1)
    except Exception:  # noqa: BLE001
        disk_total = disk_used = 0; disk_pct = 0.0
    mode = current_mode()
    return {
        "mode": mode,
        "theme": _theme_now(),
        "mem_total": total, "mem_avail": avail,
        "mem_avail_pct": round(avail * 100.0 / max(1, total), 1) if total else 0.0,
        "swap_total": stotal, "swap_used": max(0, stotal - sfree),
        "load1": load1, "cores": os.cpu_count() or 1,
        "disk_total": disk_total, "disk_used": disk_used, "disk_pct": disk_pct,
        "sysctl_file": sysctl_file(), "sysctl_values": _read_sysctl_file(),
    }


def _gib(n):
    return "%.1f GiB" % (n / (1024.0 ** 3))


def format_context(ctx):
    lines = [
        "当前模式：%s ｜ 主题：%s" % (ctx.get("mode"), ctx.get("theme")),
        "内存：可用 %s / %s（%.0f%%）｜ Swap 已用 %s / %s" % (
            _gib(ctx.get("mem_avail", 0)), _gib(ctx.get("mem_total", 0)), ctx.get("mem_avail_pct", 0),
            _gib(ctx.get("swap_used", 0)), _gib(ctx.get("swap_total", 0))),
        "CPU：%s 核，1 分钟负载 %.2f" % (ctx.get("cores", 1), ctx.get("load1", 0.0)),
        "根分区：已用 %.1f%%（剩余 %s）" % (ctx.get("disk_pct", 0.0), _gib(max(0, ctx.get("disk_total", 0) - ctx.get("disk_used", 0)))),
    ]
    vals = ctx.get("sysctl_values") or {}
    if vals:
        lines.append("已有 Breathe sysctl 配置：%s" % "，".join("%s=%s" % (k, vals[k]) for k in sorted(vals)))
    return lines


def record_reading(ctx):
    try:
        _append_jsonl(_readings_path(), dict(ctx, ts=_now()))
    except OSError:
        pass


def _theme_action(mode, reason):
    return {"type": "theme.set", "mode": mode, "risk": "low", "reason": reason}


def _sysctl_action(values, reason, risk="low"):
    return {"type": "sysctl.set", "values": values, "risk": risk, "reason": reason}


def plan_heuristic(text, ctx=None):
    """本地规则规划器：不依赖网络/API，按用户中文反馈 + 真实读数生成动作。"""
    raw = str(text or "").strip()
    t = raw.lower()
    ctx = ctx or collect_context()
    actions = []
    notes = []
    diagnoses = []
    title_parts = []

    theme_kw = re.search(r"主题|外观|壁纸|配色|颜色|丑|不好看|难看|刺眼|眼睛|深色|浅色|暗色|夜间|亮色|太亮|暗黑", t)
    if theme_kw:
        if re.search(r"深色|暗色|暗黑|黑色", t):
            mode, why = "dark", "用户希望更深色/暗色外观"
        elif re.search(r"夜间|晚安|睡觉|护眼", t):
            mode, why = "night", "用户提到夜间/护眼场景"
        elif re.search(r"浅色|亮色|白色|明亮", t):
            mode, why = "light", "用户希望浅色/明亮外观"
        elif re.search(r"自动", t):
            mode, why = "auto", "用户希望主题随昼夜自动切换"
        elif re.search(r"刺眼|太亮", t):
            mode, why = "night", "用户觉得刺眼/太亮，切到夜间主题降低亮度"
        else:
            cur = ctx.get("theme", "auto")
            mode, why = ("light" if cur in ("dark", "night") else "dark"), "用户觉得当前主题不好看，切换到对比更强的主题（可在提案里改 mode）"
        actions.append(_theme_action(mode, why))
        title_parts.append("🎨 外观")

    perf_kw = re.search(r"性能|卡顿|很卡|太卡|掉帧|不流畅|流畅|优化|加速|延迟|帧率|fps|游戏|开机|启动慢|启动太慢", t)
    eco_kw = re.search(r"耗电|续航|省电|发热|发烫|烫|电池", t)
    if eco_kw:
        actions.append({"type": "mode.power", "profile": "powersave", "risk": "low",
                        "reason": "用户反馈耗电/发热；在 Root 模式下切到省电性能档"})
        title_parts.append("🔋 省电")
    elif perf_kw:
        vals = {"vm.swappiness": "10", "vm.vfs_cache_pressure": "50",
                "vm.dirty_ratio": "15", "vm.dirty_background_ratio": "5"}
        actions.append(_sysctl_action(vals, "减少不必要的匿名页换出与脏页突发写入，改善交互响应（保守值，可编辑）"))
        if re.search(r"游戏|帧率|fps|掉帧", t):
            actions.append({"type": "mode.power", "profile": "performance", "risk": "low",
                            "reason": "游戏/帧率场景：在 Root 模式下切到性能性能档"})
        if re.search(r"开机|启动慢|启动太慢", t):
            rc, out, _ = _run(["systemctl", "is-enabled", "bluetooth.service"], timeout=6)
            st = (out or "").strip()
            if rc == 0 and "enabled" in st and "disabled" not in st and "蓝牙" not in t and "bluetooth" not in t:
                actions.append({"type": "service.set", "unit": "bluetooth.service", "state": "disable",
                                "risk": "medium", "reason": "检测到 bluetooth.service 已启用；如果不用蓝牙，禁用它可减少开机等待（不需要可在提案中删除）"})
                notes.append("检测到 bluetooth.service 已启用；提案包含禁用它，若你需要蓝牙请编辑提案删除该动作。")
            else:
                notes.append("未找到安全的开机服务候选；已保留性能调优动作，你可在提案里补充要禁用的服务。")
        title_parts.append("🚀 性能")

    if re.search(r"内存|ram|占内存|内存高|内存不足|内存不够|杀进程|释放内存", t):
        actions.append({"type": "memory.drop_caches", "risk": "low",
                        "reason": "释放页面缓存（不会结束正在运行的应用；根分区/内存实际占用可在体检中查看）"})
        if ctx.get("swap_total", 0) > 0:
            actions.append(_sysctl_action({"vm.swappiness": "60"}, "有 swap 时提高换出积极性，缓解内存压力"))
        else:
            notes.append("本机未配置 swap：drop_caches 只能释放缓存，不能结束应用或凭空增加内存；如需更大可用内存请配置 swap 或关闭程序。")
        title_parts.append("🧠 内存")

    if re.search(r"磁盘|空间|满了|存储|清理垃圾|清理缓存|清理空间", t):
        actions.append({"type": "package.set", "name": "apt", "state": "clean", "risk": "low",
                        "reason": "清理 apt 下载缓存（不删除已安装软件与用户文件）"})
        title_parts.append("🧹 磁盘")

    if re.search(r"网络|网速|断流|wifi|wi-fi|延迟|掉线|网卡", t):
        actions.append(_sysctl_action(
            {"net.core.netdev_max_backlog": "16384", "net.core.somaxconn": "1024", "net.ipv4.tcp_fastopen": "3"},
            "增大网络收包 backlog/连接队列并尝试启用 TCP Fast Open（保守网络调优）"))
        title_parts.append("🌐 网络")

    diagnoses = ["用户反馈：%s" % raw] + format_context(ctx)
    if notes:
        diagnoses.extend(notes)

    if not actions:
        expected = "当前没有匹配到可自动执行的安全动作；可以换一种更具体的说法（例如“优化性能”“打开深色主题”“清理磁盘”），或在 rules.d 里添加自己的规则。"
        title = "🧬 需要更具体的信息"
    else:
        expected = "执行后记录真实结果与验证；若验证失败会自动回滚。所有动作来自可编辑提案，可在执行前后修改或删除。"
        title = "🧬 " + " · ".join(dict.fromkeys(title_parts)) + " 优化提案"

    return {
        "title": title,
        "summary": ("根据你的反馈「%s」生成 %d 个动作（%s）" % (raw[:60], len(actions), "，".join(a["type"] for a in actions))
                    if actions else "根据你的反馈生成 0 个动作，需要更具体描述或自定义规则。"),
        "diagnosis": diagnoses,
        "expected_effect": expected,
        "actions": actions,
        "verify": build_verify(actions),
    }


def build_verify(actions):
    out = []
    for a in actions:
        if a["type"] == "theme.set":
            out.append({"type": "theme_mode", "mode": a["mode"]})
        elif a["type"] == "sysctl.set":
            for k, v in sorted(a["values"].items()):
                out.append({"type": "file_contains", "path": sysctl_file(), "text": "%s = %s" % (k, v)})
    return out


def load_rules():
    rules = []
    rd = _rules_dir()
    if not os.path.isdir(rd):
        return rules
    for fn in sorted(os.listdir(rd)):
        if not fn.endswith(".json"):
            continue
        data = _read_json(os.path.join(rd, fn), None)
        items = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        for it in items:
            if isinstance(it, dict) and it.get("enabled", True):
                rules.append(it)
    return rules


def apply_rules(text, actions, verify):
    added = 0
    for rule in load_rules():
        kws = rule.get("keywords") or []
        if not isinstance(kws, list) or not any(str(k).lower() in str(text).lower() for k in kws if str(k)):
            continue
        for act in rule.get("then") or []:
            ok, err, na = validate_action(act)
            if not ok:
                continue
            if na not in actions:
                actions.append(na)
                verify.extend(build_verify([na]))
                added += 1
    return added


# --------------------------------------------------------------------------- optional AI planner
def _ai_backend():
    ai_state_path = os.environ.get("AUGUS_AI_STATE") or os.path.expanduser("~/.config/augusos/ai.json")
    ai = _read_json(ai_state_path, {}) or {}
    if not ai.get("enabled"):
        return None
    cfg_path = os.environ.get("AUGUS_OPENCODE_CONFIG") or os.path.expanduser("~/.config/opencode/opencode.json")
    cfg = _read_json(cfg_path, {}) or {}
    prov = (cfg.get("provider") or {}).get("augus") or {}
    opts = prov.get("options") if isinstance(prov.get("options"), dict) else {}
    base = str(opts.get("baseURL") or ai.get("base_url") or "").rstrip("/")
    key = str(opts.get("apiKey") or "").strip()
    model = str(ai.get("model") or "").strip()
    if not model:
        m = str(cfg.get("model") or "")
        model = m.split("/", 1)[1] if m.startswith("augus/") else m
    if not (base and key and model):
        return None
    return {"base_url": base, "api_key": key, "model": model}


def _extract_json_obj(text):
    s = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        raise ValueError("AI 输出中没有 JSON 对象")
    return json.loads(m.group(0))


def plan_with_ai(text, ctx, cfg=None):
    backend = _ai_backend()
    if not backend:
        raise RuntimeError("AI 后端未启用或缺少 API 配置（augus-ai status 查看）")
    system = _read_text(_prompt_path()) or DEFAULT_PROMPT
    payload_ctx = {k: v for k, v in ctx.items() if k in (
        "mode", "theme", "mem_total", "mem_avail", "mem_avail_pct", "swap_total", "swap_used",
        "load1", "cores", "disk_pct", "sysctl_file", "sysctl_values")}
    prof = load_profile()
    prof_ctx = {"name": prof.get("name"), "preferences": prof.get("preferences") or {},
                "dislikes": prof.get("dislikes") or [], "locked_fields": prof.get("locked_fields") or []}
    user_msg = (
        "用户反馈：%s\n\n用户画像（用户可编辑 profile.json，尽量尊重）：%s\n\n系统上下文（JSON）：%s\n\n"
        "请只输出一个 JSON 对象，包含 title/summary/diagnosis/expected_effect/actions/verify。"
        "可用动作：theme.set, sysctl.set, file.write, service.set, package.set, mode.power, "
        "memory.drop_caches, command.run（command.run 必须 risk=destructive）。"
        % (text, json.dumps(prof_ctx, ensure_ascii=False), json.dumps(payload_ctx, ensure_ascii=False)))
    body = json.dumps({
        "model": backend["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user_msg}],
        "temperature": 0.2, "stream": False,
    }).encode("utf-8")
    url = backend["base_url"] + "/chat/completions"
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + backend["api_key"]})
    try:
        timeout = int((cfg or load_config()).get("ai_timeout", 45))
    except (TypeError, ValueError):
        timeout = 45
    timeout = max(5, min(180, timeout))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("AI 请求失败：%s" % exc)
    try:
        content = data["choices"][0]["message"]["content"]
        return _extract_json_obj(content)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("AI 返回无法解析：%s" % exc)


# --------------------------------------------------------------------------- proposals
def _proposal_path(pid):
    return os.path.join(_proposals_dir(), str(pid) + ".json")


def _history(entry):
    try:
        _append_jsonl(_history_path(), dict(entry, ts=_now()))
    except OSError:
        pass


def _new_id(prefix, raw):
    return "%s-%s-%s" % (prefix, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                         hashlib.sha1((str(raw) + str(time.time())).encode("utf-8")).hexdigest()[:4])


def list_proposals():
    out = []
    d = _proposals_dir()
    if not os.path.isdir(d):
        return out
    for fn in os.listdir(d):
        if fn.endswith(".json"):
            p = _read_json(os.path.join(d, fn), None)
            if isinstance(p, dict) and p.get("id"):
                out.append(p)
    out.sort(key=lambda p: (p.get("created_at") or "", p.get("id") or ""), reverse=True)
    return out


def load_proposal(pid):
    p = _read_json(_proposal_path(pid), None)
    return p if isinstance(p, dict) else None


def _trim_proposals(cfg):
    keep = int(cfg.get("keep_proposals", 80) or 80)
    items = list_proposals()
    for old in items[keep:]:
        if old.get("status") in ("rejected", "rolled_back"):
            try:
                os.unlink(_proposal_path(old["id"]))
            except OSError:
                pass


def _history_count():
    n = 0
    for line in _read_text(_history_path()).splitlines():
        if line.strip():
            n += 1
    return n


def _normalize_verify(actions, extra=None):
    out = []
    final_theme = None
    final_sysctl = {}
    for a in actions:
        if a.get("type") == "theme.set":
            final_theme = a.get("mode")
        elif a.get("type") == "sysctl.set":
            final_sysctl.update(a.get("values") or {})
    for v in (extra or []):
        if not isinstance(v, dict):
            continue
        if v.get("type") == "theme_mode":
            continue
        if v.get("type") == "file_contains" and os.path.basename(str(v.get("path") or "")) == os.path.basename(sysctl_file()):
            continue
        ok, _ = validate_verify(v)
        if ok and v not in out:
            out.append(v)
    if final_theme:
        out.append({"type": "theme_mode", "mode": final_theme})
    for k, val in sorted(final_sysctl.items()):
        out.append({"type": "file_contains", "path": sysctl_file(), "text": "%s = %s" % (k, val)})
    return out


def create_proposal(text, planner="auto"):
    cfg = load_config()
    if not cfg.get("enabled", True):
        return {"ok": False, "error": "Augus Breathe 已在配置中停用（~/.config/augusos/breathe/config.json enabled=false）。"}
    raw = str(text or "").strip()
    if not raw:
        return {"ok": False, "error": "请描述系统哪里不好用，例如：优化性能 / 开机太慢 / 这个主题不好看 / 清理磁盘。"}
    ctx = collect_context()
    record_reading(ctx)
    source = "heuristic"
    plan = None
    ai_error = ""
    want_ai = planner in ("auto", "ai")
    if want_ai:
        try:
            ai_plan = plan_with_ai(raw, ctx, cfg)
            if isinstance(ai_plan, dict) and isinstance(ai_plan.get("actions"), list):
                plan = {
                    "title": str(ai_plan.get("title") or "🧬 AI 优化提案"),
                    "summary": str(ai_plan.get("summary") or "由 AI 规划器生成"),
                    "diagnosis": ai_plan.get("diagnosis") if isinstance(ai_plan.get("diagnosis"), list) else [],
                    "expected_effect": str(ai_plan.get("expected_effect") or ""),
                    "actions": ai_plan.get("actions") or [],
                    "verify": ai_plan.get("verify") if isinstance(ai_plan.get("verify"), list) else [],
                }
                source = "ai+%s" % ai_plan.get("model", "openai")
        except Exception as exc:  # noqa: BLE001
            ai_error = str(exc)
            if planner == "ai":
                return {"ok": False, "error": "AI 规划失败：%s（可改用 --planner heuristic 或 heuristic 自动回退）" % ai_error}
    if plan is None:
        plan = plan_heuristic(raw, ctx)
        if ai_error:
            plan["diagnosis"] = list(plan.get("diagnosis") or []) + ["AI 规划器不可用，已回退本地规则分析器：%s" % ai_error]
    # 校验/归一化动作
    actions = []
    errors = []
    for i, a in enumerate(plan.get("actions") or []):
        ok, err, na = validate_action(a)
        if ok:
            actions.append(na)
        else:
            errors.append("动作 #%d：%s" % (i + 1, err))
    verify = []
    for v in plan.get("verify") or []:
        ok, _ = validate_verify(v)
        if ok:
            verify.append(v)
    if not actions:
        verify = []
    # 用户规则（可编辑）命中后追加
    added = apply_rules(raw, actions, verify)
    if added:
        plan["diagnosis"] = list(plan.get("diagnosis") or []) + ["命中用户可编辑规则 %d 条，已追加对应动作。" % added]
    if errors and plan.get("actions"):
        plan["diagnosis"] = list(plan.get("diagnosis") or []) + ["部分动作校验未通过，已忽略：" + "；".join(errors)]
    # 归一化 verify：主题只验证最终模式；sysctl 只验证最终合并值；保留其它额外验证
    verify = _normalize_verify(actions, verify)
    pid = _new_id("br", raw)
    proposal = {
        "id": pid,
        "title": str(plan.get("title") or "🧬 Augus Breathe 提案"),
        "summary": str(plan.get("summary") or ""),
        "user_request": raw,
        "source": source,
        "mode_required": HARD_MODE,
        "created_at": _now(),
        "status": "pending" if actions else "needs_info",
        "editable": True,
        "editable_file": _proposal_path(pid),
        "diagnosis": [str(x) for x in (plan.get("diagnosis") or [])],
        "expected_effect": str(plan.get("expected_effect") or ""),
        "actions": actions,
        "verify": verify,
        "results": [],
        "verify_results": [],
        "snapshot_id": None,
    }
    _write_json(_proposal_path(pid), proposal)
    _history({"type": "created", "proposal_id": pid, "raw": raw, "status": proposal["status"],
              "actions": [a["type"] for a in actions], "source": source})
    _trim_proposals(cfg)
    return {"ok": True, "proposal": proposal, "root_allowed": root_gate()[0]}


def reject_proposal(pid):
    p = load_proposal(pid)
    if not p:
        return {"ok": False, "error": "找不到提案：%s" % pid}
    if p.get("status") not in ("pending", "needs_info"):
        return {"ok": False, "error": "提案状态为 %s，不能拒绝。" % p.get("status")}
    p["status"] = "rejected"
    p["rejected_at"] = _now()
    _write_json(_proposal_path(pid), p)
    _history({"type": "rejected", "proposal_id": pid})
    return {"ok": True, "proposal": p}


# --------------------------------------------------------------------------- snapshot & rollback
def _snap_manifest_path(snap_id):
    return os.path.join(_snapshots_dir(), snap_id, "manifest.json")


def _new_snapshot(pid):
    sid = "snap-%s" % pid
    d = os.path.join(_snapshots_dir(), sid)
    os.makedirs(os.path.join(d, "files"), mode=0o700, exist_ok=True)
    manifest = {"snapshot_id": sid, "proposal_id": pid, "created_at": _now(), "entries": []}
    _write_json(_snap_manifest_path(sid), manifest)
    return sid, manifest


def _save_manifest(sid, manifest):
    _write_json(_snap_manifest_path(sid), manifest)


def _snapshot_file(sid, manifest, path):
    path = os.path.abspath(os.path.expanduser(path))
    for e in manifest["entries"]:
        if e.get("kind") == "file" and e.get("path") == path:
            return True, ""
    if os.path.islink(path):
        return False, "拒绝快照符号链接：%s" % path
    entry = {"kind": "file", "path": path, "existed": os.path.exists(path)}
    if entry["existed"]:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return False, "目标不是普通文件：%s" % path
        if st.st_size > 5 * 1024 * 1024:
            return False, "目标文件过大（>5MB），不自动修改：%s" % path
        idx = len(manifest["entries"])
        backup = "files/%d.bak" % idx
        os.makedirs(os.path.join(_snapshots_dir(), sid, "files"), mode=0o700, exist_ok=True)
        shutil.copy2(path, os.path.join(_snapshots_dir(), sid, backup))
        entry["backup"] = backup
        entry["mode"] = stat.S_IMODE(st.st_mode)
    manifest["entries"].append(entry)
    _save_manifest(sid, manifest)
    return True, ""


def _snapshot_service(manifest, unit):
    for e in manifest["entries"]:
        if e.get("kind") == "service" and e.get("unit") == unit:
            return
    rc1, out1, _ = _run(["systemctl", "is-enabled", unit], timeout=8)
    rc2, out2, _ = _run(["systemctl", "is-active", unit], timeout=8)
    manifest["entries"].append({
        "kind": "service", "unit": unit,
        "prior_enabled": (rc1 == 0 and out1.strip() == "enabled"),
        "prior_active": (rc2 == 0 and out2.strip() == "active"),
    })
    _save_manifest(manifest["snapshot_id"], manifest)


def _snapshot_package(manifest, name, action_state):
    for e in manifest["entries"]:
        if e.get("kind") == "package" and e.get("name") == name and e.get("action") == action_state:
            return
    rc, _, _ = _run(["dpkg", "-s", name], timeout=8)
    manifest["entries"].append({"kind": "package", "name": name, "action": action_state,
                                "prior_installed": rc == 0})
    _save_manifest(manifest["snapshot_id"], manifest)


def _snapshot_mode_power(manifest):
    for e in manifest["entries"]:
        if e.get("kind") == "mode_power":
            return
    prior = None
    rc, out, _ = _run([_bin("augus-mode"), "status", "--json"], timeout=8)
    if rc == 0:
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                prior = json.loads(m.group(0)).get("power_profile")
            except Exception:  # noqa: BLE001
                prior = None
    manifest["entries"].append({"kind": "mode_power", "prior": prior})
    _save_manifest(manifest["snapshot_id"], manifest)


def _rollback_snapshot(sid, allow_destructive=False):
    manifest = _read_json(_snap_manifest_path(sid), None)
    if not isinstance(manifest, dict):
        return {"ok": False, "error": "找不到快照：%s" % sid}
    results = []
    ok_all = True
    for e in reversed(manifest.get("entries") or []):
        k = e.get("kind")
        ok, msg = True, ""
        if k == "file":
            path = e["path"]
            try:
                if e.get("existed"):
                    bk = os.path.join(_snapshots_dir(), sid, e["backup"])
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    shutil.copyfile(bk, path)
                    if e.get("mode") is not None:
                        os.chmod(path, e["mode"])
                    msg = "已恢复 %s" % path
                else:
                    if os.path.exists(path):
                        os.remove(path)
                    msg = "已删除新建文件 %s" % path
            except Exception as exc:  # noqa: BLE001
                ok, msg = False, "恢复文件失败 %s：%s" % (path, exc)
        elif k == "cmd":
            argv = e.get("argv") or []
            if argv:
                rc, out, err = _run(argv, timeout=120)
                ok, msg = (rc == 0), (out or err or "撤销命令完成").strip()[:300]
            else:
                ok, msg = True, "无可执行撤销命令"
        elif k == "service":
            unit = e["unit"]
            cmds = []
            if e.get("prior_enabled"):
                cmds.append(["systemctl", "enable", unit])
            else:
                cmds.append(["systemctl", "disable", unit])
            cmds.append(["systemctl", "start" if e.get("prior_active") else "stop", unit])
            ok, msg = True, ""
            for c in cmds:
                rc, out, err = _run(c, timeout=20)
                if rc != 0:
                    ok, msg = False, "恢复服务 %s 失败：%s" % (unit, (err or out).strip()[:180])
                    break
            msg = msg or "已恢复服务 %s 原状态" % unit
        elif k == "package":
            name, st = e.get("name"), e.get("action")
            if st == "clean":
                ok, msg = True, "apt clean 无需回滚"
            else:
                want_installed = bool(e.get("prior_installed"))
                if st == "install" and not want_installed:
                    cmd = ["apt-get", "remove", "-y", name]
                elif st == "remove" and want_installed:
                    cmd = ["apt-get", "install", "-y", name]
                else:
                    cmd = None
                if cmd is None:
                    ok, msg = True, "软件包 %s 原状态无需恢复" % name
                else:
                    rc, out, err = _run(cmd, timeout=240)
                    ok, msg = (rc == 0), (out or err or "软件包回滚完成").strip()[:300]
        elif k == "mode_power":
            prior = e.get("prior")
            if prior in ("powersave", "performance"):
                rc, out, err = _run([_bin("augus-mode"), "power", prior], timeout=60)
                ok, msg = (rc == 0), (out or err or "性能档恢复").strip()[:200]
            else:
                ok, msg = True, "无可恢复的性能档记录"
        else:
            ok, msg = True, "无需回滚项（%s）" % k
        results.append({"kind": k, "ok": ok, "message": msg})
        if not ok:
            ok_all = False
    return {"ok": ok_all, "snapshot_id": sid, "results": results}


# --------------------------------------------------------------------------- action executors
def _merge_sysctl_text(current, values):
    """把 values 合并进现有 sysctl 文本（纯字符串，不读写文件）。"""
    lines = (current or "").splitlines()
    seen = set()
    out = []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in values:
                out.append("%s = %s" % (k, values[k]))
                seen.add(k)
                continue
        out.append(line)
    if out and out[-1].strip():
        out.append("")
    if not any("Augus Breathe" in x for x in out):
        out.insert(0, "# Augus Breathe 呼吸引擎（用户/提案可编辑；删除本文件可恢复系统默认）")
    for k in sorted(values):
        if k not in seen:
            out.append("%s = %s" % (k, values[k]))
    return "\n".join(out).rstrip() + "\n"


def _update_sysctl_file(values):
    path = sysctl_file()
    merged = _merge_sysctl_text(_read_text(path), values)
    _atomic_write(path, merged, 0o644)
    return path


def _exec_action(action, manifest, snap_id, allow_destructive):
    """执行单个动作。返回 (ok, message)。执行前按需写快照；失败由上层统一回滚。"""
    k = action["type"]
    if k == "theme.set":
        mode = action["mode"]
        tf = os.path.expanduser("~/.config/augusos/theme-mode")
        ok, err = _snapshot_file(snap_id, manifest, tf)
        if not ok:
            return False, err
        os.makedirs(os.path.dirname(tf), mode=0o700, exist_ok=True)
        _atomic_write(tf, mode + "\n", 0o644)
        # 尽量调用主题引擎即时应用；引擎不存在/非图形环境时仍保留 mode 文件（验证会检查）
        warn = ""
        rc, out, err_t = _run([_bin("augus-theme-engine"), "--set", mode], timeout=30)
        if rc != 0:
            warn = "（主题模式文件已写入；主题引擎未立即应用：%s）" % ((err_t or out).strip()[:100] or "不可用")
        return True, "主题已切换为 %s%s" % (mode, warn)

    if k == "file.write":
        path = action["path"]
        ok, err = validate_write_path(path)
        if not ok:
            return False, err
        ok, err = _snapshot_file(snap_id, manifest, path)
        if not ok:
            return False, err
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        ent = next((e for e in manifest["entries"] if e.get("kind") == "file" and e.get("path") == path), None)
        mode = ent.get("mode") if ent and ent.get("mode") is not None else 0o644
        _atomic_write(path, action["content"], mode)
        return True, "已写入 %s" % path

    if k == "sysctl.set":
        path = sysctl_file()
        ok, err = _snapshot_file(snap_id, manifest, path)
        if not ok:
            return False, err
        _update_sysctl_file(action["values"])
        # 立即生效
        for key, val in sorted(action["values"].items()):
            rc, out, err_t = _run([_bin("sysctl"), "-w", "%s=%s" % (key, val)], timeout=15)
            if rc != 0:
                return False, "sysctl -w %s=%s 失败：%s" % (key, val, (err_t or out).strip()[:160] or "rc=%d" % rc)
        return True, "已写入 %s 并即时应用 %d 项 sysctl" % (path, len(action["values"]))

    if k == "mode.power":
        _snapshot_mode_power(manifest)
        rc, out, err_t = _run([_bin("augus-mode"), "power", action["profile"]], timeout=60)
        if rc != 0:
            return False, "切换性能档失败：%s" % ((err_t or out).strip()[:200] or "rc=%d" % rc)
        return True, (out or err_t or "已切换性能档 %s" % action["profile"]).strip()[:200]

    if k == "service.set":
        unit, state = action["unit"], action["state"]
        _snapshot_service(manifest, unit)
        argv = ["systemctl", "enable" if state == "enable" else "disable", "--now", unit]
        rc, out, err_t = _run(argv, timeout=40)
        if rc != 0:
            return False, "systemctl %s %s 失败：%s" % (state, unit, (err_t or out).strip()[:200] or "rc=%d" % rc)
        return True, "服务 %s 已 %s" % (unit, "启用" if state == "enable" else "禁用")

    if k == "package.set":
        state_ = action["state"]
        name = (action.get("name") or "apt").strip()
        _snapshot_package(manifest, name, state_)
        if state_ == "clean":
            argv = ["apt-get", "clean"]
        elif state_ == "install":
            argv = ["apt-get", "install", "-y", name]
        else:
            argv = ["apt-get", "remove", "-y", name]
        rc, out, err_t = _run(argv, timeout=300)
        if rc != 0:
            return False, "%s 失败：%s" % (" ".join(argv), (err_t or out).strip()[:200] or "rc=%d" % rc)
        return True, ("已清理 apt 缓存" if state_ == "clean" else "软件包 %s 已 %s" % (name, "安装" if state_ == "install" else "移除"))

    if k == "memory.drop_caches":
        _run([_bin("sync")], timeout=30)
        rc, out, err_t = _run([_bin("sysctl"), "-w", "vm.drop_caches=3"], timeout=15)
        if rc != 0:
            return False, "释放页面缓存失败：%s" % ((err_t or out).strip()[:160] or "rc=%d" % rc)
        return True, "已尝试释放页面缓存（不结束应用；实际效果取决于内存压力）"

    if k == "command.run":
        if action.get("risk") != "destructive":
            return False, "command.run 必须是 destructive 风险"
        if not allow_destructive:
            return False, "command.run 属于破坏性动作，需要显式 --allow-destructive"
        argv = action["argv"]
        rc, out, err_t = _run(argv, timeout=int(action.get("timeout", 60)))
        if rc != 0:
            return False, "命令失败（rc=%d）：%s" % (rc, (err_t or out).strip()[:200])
        undo = action.get("undo_argv")
        manifest["entries"].append({"kind": "cmd", "argv": undo or [], "desc": " ".join(argv)[:120]})
        _save_manifest(snap_id, manifest)
        return True, "命令执行成功：%s" % (" ".join(argv)[:140])

    return False, "未知动作：%s" % k


def _theme_matches(expected, got):
    """主题模式文件保存的是阶段（day/night/dawn/dusk/auto），也兼容直接写 light/dark。"""
    got = (got or "").strip()
    if got == expected:
        return True
    if expected == "dark":
        return got in ("night", "dusk")
    if expected == "night":
        return got in ("dark", "dusk")
    if expected == "light":
        return got in ("day", "dawn")
    return False


def _verify_one(v):
    t = v.get("type")
    if t == "theme_mode":
        got = _read_text(os.path.expanduser("~/.config/augusos/theme-mode")).strip()
        return _theme_matches(v.get("mode"), got), "主题模式应为 %s，实际 %s" % (v.get("mode"), got or "(空)")
    if t == "file_contains":
        p = os.path.expanduser(v["path"])
        ok = os.path.exists(p) and v["text"] in _read_text(p)
        return ok, "文件 %s %s包含 %r" % (p, "" if ok else "不", v["text"])
    if t == "command_exit_zero":
        rc, out, err = _run(v["argv"], timeout=30)
        return rc == 0, "验证命令 rc=%d %s" % (rc, (err or out).strip()[:120])
    return False, "未知验证类型"


def apply_proposal(pid, allow_destructive=False):
    p = load_proposal(pid)
    if not p:
        return {"ok": False, "error": "找不到提案：%s" % pid}
    ok_gate, reason, mode = root_gate()
    if not ok_gate:
        return {"ok": False, "blocked": True, "error": reason, "mode": mode, "proposal_id": pid}
    if p.get("status") not in ("pending", "needs_info"):
        return {"ok": False, "error": "提案状态为 %s，只有 pending（或编辑补充动作后的 needs_info）提案可以执行。" % p.get("status")}
    errors = validate_proposal(p)
    if errors:
        return {"ok": False, "error": "提案校验失败（可能编辑后有误）：" + "；".join(errors)}
    actions = p.get("actions") or []
    if not actions:
        return {"ok": False, "error": "提案没有可执行动作。"}
    if any(a.get("risk") == "destructive" for a in actions) and not allow_destructive:
        return {"ok": False, "error": "提案包含破坏性动作（command.run / risk=destructive）；请确认后加 --allow-destructive 再执行。"}
    snap_id, manifest = _new_snapshot(pid)
    p["status"] = "applying"
    p["started_at"] = _now()
    p["snapshot_id"] = snap_id
    _write_json(_proposal_path(pid), p)
    results = []
    failed = False
    fail_msg = ""
    for i, a in enumerate(actions):
        ok, msg = _exec_action(a, manifest, snap_id, allow_destructive)
        results.append({"index": i, "type": a.get("type"), "ok": bool(ok), "message": msg,
                        "risk": a.get("risk"), "reason": a.get("reason", "")})
        if not ok:
            failed = True
            fail_msg = msg
            break
    verify_results = []
    verify_failed = False
    if not failed:
        for v in p.get("verify") or []:
            ok, msg = _verify_one(v)
            verify_results.append({"type": v.get("type"), "ok": bool(ok), "message": msg})
            if not ok:
                verify_failed = True
                fail_msg = "验证失败：" + msg
                break
    if failed or verify_failed:
        rb = _rollback_snapshot(snap_id, allow_destructive)
        p["status"] = "failed" if failed else "rolled_back"
        p["error"] = fail_msg
        p["finished_at"] = _now()
        p["results"] = results
        p["verify_results"] = verify_results
        p["rollback"] = rb
        _write_json(_proposal_path(pid), p)
        _history({"type": "apply_failed" if failed else "verify_failed", "proposal_id": pid,
                  "error": fail_msg, "rolled_back": rb.get("ok")})
        return {"ok": False, "proposal_id": pid, "status": p["status"], "error": fail_msg,
                "results": results, "verify_results": verify_results, "rollback": rb,
                "proposal": p}
    p["status"] = "applied"
    p["finished_at"] = _now()
    p["results"] = results
    p["verify_results"] = verify_results
    _write_json(_proposal_path(pid), p)
    _history({"type": "applied", "proposal_id": pid, "actions": [a.get("type") for a in actions],
              "snapshot_id": snap_id})
    return {"ok": True, "proposal_id": pid, "status": "applied", "results": results,
            "verify_results": verify_results, "snapshot_id": snap_id, "proposal": p}


def rollback_proposal(pid):
    p = load_proposal(pid)
    if not p:
        return {"ok": False, "error": "找不到提案：%s" % pid}
    if p.get("status") not in ("applied", "failed", "rolled_back"):
        return {"ok": False, "error": "提案状态为 %s，没有可回滚的快照。" % p.get("status")}
    if not p.get("snapshot_id"):
        return {"ok": False, "error": "提案没有记录快照。"}
    # 破坏性命令回滚需要同样权限；在 Root 模式下允许（回滚是恢复行为）
    rb = _rollback_snapshot(p["snapshot_id"], allow_destructive=True)
    if rb.get("ok"):
        p["status"] = "rolled_back"
        p["rolled_back_at"] = _now()
        p["rollback"] = rb
        _write_json(_proposal_path(pid), p)
        _history({"type": "rolled_back", "proposal_id": pid, "snapshot_id": p["snapshot_id"]})
    return dict(rb, proposal_id=pid, proposal_status=p.get("status"))


# --------------------------------------------------------------------------- read-only diff & sandbox dry-run
PREVIEWABLE_ACTIONS = ("theme.set", "sysctl.set", "file.write")
DIFF_MAX_LINES = 200
DIFF_MAX_BYTES = 20000


def _theme_real_path():
    return os.path.expanduser("~/.config/augusos/theme-mode")


def _action_target(action):
    k = action.get("type")
    if k == "theme.set":
        return _theme_real_path()
    if k == "sysctl.set":
        return sysctl_file()
    if k == "file.write":
        return action.get("path", "")
    if k == "service.set":
        return action.get("unit", "")
    if k == "package.set":
        return action.get("name") or "apt"
    if k == "mode.power":
        return "power-profile"
    if k == "memory.drop_caches":
        return "vm.drop_caches"
    if k == "command.run":
        return " ".join(action.get("argv") or [])
    return ""


def _would_run_argv(action):
    """沙箱/diff 中拟执行的命令行；这些命令在试跑中一律不执行。"""
    k = action.get("type")
    if k == "service.set":
        return ["systemctl", "enable" if action.get("state") == "enable" else "disable",
                "--now", action.get("unit", "")]
    if k == "package.set":
        st = action.get("state")
        if st == "clean":
            return ["apt-get", "clean"]
        if st == "install":
            return ["apt-get", "install", "-y", action.get("name", "")]
        return ["apt-get", "remove", "-y", action.get("name", "")]
    if k == "mode.power":
        return ["augus-mode", "power", action.get("profile", "")]
    if k == "memory.drop_caches":
        return ["sysctl", "-w", "vm.drop_caches=3"]
    if k == "command.run":
        return list(action.get("argv") or [])
    return []


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _truncate_diff_side(text, tag):
    """按行数/字节数截断 diff 单边文本，给出截断标记。"""
    text = text or ""
    raw = text.encode("utf-8", "replace")
    if len(raw) <= DIFF_MAX_BYTES and len(text.splitlines()) <= DIFF_MAX_LINES:
        return text, False
    lines = text.splitlines()[:DIFF_MAX_LINES]
    out = "\n".join(lines)
    out += "\n# [diff 截断: %s 原始 %d 行 / %d 字节，仅保留前 %d 行]" % (
        tag, len(text.splitlines()), len(raw), DIFF_MAX_LINES)
    return out, True


def _change_type(before, after):
    b = (before or "").strip()
    a = (after or "").strip()
    if not b and a:
        return "create"
    if b and not a:
        return "delete"
    if b != a:
        return "update"
    return "no-op"


def _unified_diff(before, after, path):
    a_lines = (before or "").splitlines()
    b_lines = (after or "").splitlines()
    rel = str(path).lstrip("/")
    diff = list(difflib.unified_diff(
        a_lines, b_lines, fromfile="a/" + rel, tofile="b/" + rel, n=3, lineterm=""))
    if not diff:
        return "# 无内容差异（当前值与目标值一致）"
    text = "\n".join(diff)
    truncated = False
    text, t1 = _truncate_diff_side(text, path)
    truncated = t1
    if truncated:
        text += "\n# [diff 截断标记]"
    return text


def _preview_pair(action):
    """只读读取真实当前值，纯内存计算目标值；返回 (before, after, path)。"""
    k = action.get("type")
    if k == "theme.set":
        path = _theme_real_path()
        before = _read_text(path)
        after = str(action.get("mode", "")) + "\n"
        return before, after, path
    if k == "sysctl.set":
        path = sysctl_file()
        before = _read_text(path)
        after = _merge_sysctl_text(before, action.get("values") or {})
        return before, after, path
    if k == "file.write":
        path = action.get("path", "")
        before = _read_text(path)
        after = action.get("content", "")
        return before, after, path
    return "", "", ""


def proposal_diff(pid):
    """只读生成提案的可审阅统一 diff；不写真实系统、不建快照、不改提案状态。

    返回结构：pid/title/proposal_status/diff/action 概览/reviewable/has_non_previewable。
    """
    p = load_proposal(pid)
    if not p:
        return {"ok": False, "error": "找不到提案：%s" % pid}
    actions = p.get("actions") or []
    sections = []
    overview = []
    has_non = False
    for i, a in enumerate(actions):
        kind = a.get("type", "")
        target = _action_target(a)
        header = "# 动作 #%d [%s/%s] %s" % (i + 1, kind, a.get("risk", ""), a.get("reason", ""))
        if kind == "file.write":
            ok, res = validate_write_path(a.get("path", ""))
            if not ok:
                # 白名单外路径：不读取真实文件内容，按不可预演处理
                sections.append(header)
                sections.append("# 目标路径不在可编辑白名单：%s（diff 不读取该真实文件内容）" % res)
                overview.append({
                    "index": i, "kind": kind, "target": target, "change_type": "blocked",
                    "previewable": False, "executable_in_sandbox": False,
                    "summary": "路径被白名单拒绝：%s" % res,
                })
                continue
        if kind in PREVIEWABLE_ACTIONS:
            before, after, path = _preview_pair(a)
            sections.append(header)
            sections.append(_unified_diff(before, after, path))
            overview.append({
                "index": i, "kind": kind, "target": target,
                "change_type": _change_type(before, after),
                "previewable": True, "executable_in_sandbox": True,
                "summary": "文件 %s：%s" % (path, _change_type(before, after)),
            })
        else:
            argv = _would_run_argv(a)
            has_non = True
            sections.append(header)
            sections.append("# 不可预演：该动作需要调用真实系统二进制，diff/沙箱仅列出将执行的命令，不执行")
            sections.append("# 将执行: " + " ".join(argv))
            overview.append({
                "index": i, "kind": kind, "target": target,
                "change_type": "command", "previewable": False, "executable_in_sandbox": False,
                "summary": "将执行: " + " ".join(argv),
            })
    return {
        "ok": True,
        "pid": pid,
        "title": p.get("title", ""),
        "proposal_status": p.get("status"),
        "diff": "\n".join(sections),
        "actions": overview,
        "reviewable": bool(overview),
        "has_non_previewable": has_non,
        "modifies_system": False,
    }


# 别名，便于调用方按语义命名
diff_proposal = proposal_diff


def _sandbox_parent():
    return os.environ.get("AUGUS_BREATHE_SANDBOX_ROOT") or None


def _sandbox_map(root, real_path):
    """把真实绝对路径映射到隔离根内；校验解析后仍位于隔离根内。"""
    real_path = os.path.abspath(os.path.expanduser(str(real_path)))
    if real_path in ("/", ""):
        raise ValueError("拒绝映射沙箱根路径本身：%s" % real_path)
    mapped = os.path.join(root, real_path.lstrip("/"))
    real_root = os.path.realpath(root)
    real_mapped = os.path.realpath(os.path.dirname(mapped) or mapped)
    try:
        if os.path.commonpath([real_root, real_mapped]) != real_root:
            raise ValueError("沙箱路径越界：%s -> %s" % (real_path, mapped))
    except ValueError:
        raise ValueError("沙箱路径越界：%s -> %s" % (real_path, mapped))
    return mapped


def _sandbox_copy_in(root, real_path):
    """把真实文件字节级只读拷贝进隔离根（不存在则只建映射路径，不报错）。"""
    mapped = _sandbox_map(root, real_path)
    if os.path.islink(real_path):
        raise ValueError("拒绝符号链接：%s" % real_path)
    if os.path.exists(real_path):
        if not os.path.isfile(real_path):
            raise ValueError("目标不是普通文件：%s" % real_path)
        os.makedirs(os.path.dirname(mapped), mode=0o700, exist_ok=True)
        shutil.copy2(real_path, mapped)
    return mapped


def sandbox_run(pid, keep=False):
    """在临时隔离根内真实执行文件/主题/sysctl 类动作；系统命令类动作只记录不执行。

    不使用 chroot/sudo/挂载；不写隔离根之外的路径；不改提案状态、不写历史记录。
    除非 keep=True 或环境 AUGUS_BREATHE_SANDBOX_KEEP=1，否则运行结束后清理隔离根。
    """
    p = load_proposal(pid)
    if not p:
        return {"ok": False, "error": "找不到提案：%s" % pid}
    root = tempfile.mkdtemp(prefix="augus-breathe-sandbox-", dir=_sandbox_parent())
    kept = bool(keep or os.environ.get("AUGUS_BREATHE_SANDBOX_KEEP") == "1")
    results = []
    verify_results = []
    result = None
    try:
        actions = p.get("actions") or []
        for i, a in enumerate(actions):
            kind = a.get("type", "")
            target = _action_target(a)
            try:
                if kind == "theme.set":
                    real_path = _theme_real_path()
                    sp = _sandbox_copy_in(root, real_path)
                    os.makedirs(os.path.dirname(sp), mode=0o700, exist_ok=True)
                    _atomic_write(sp, str(a.get("mode", "")) + "\n", 0o644)
                    results.append({
                        "index": i, "type": kind, "ok": True, "action": a, "target": real_path,
                        "detail": "沙箱内主题模式文件已写入 %s（未调用主题引擎/真实二进制）" % a.get("mode", ""),
                        "sandbox_path": sp, "would_run": [], "executed": True,
                    })
                elif kind == "sysctl.set":
                    real_path = sysctl_file()
                    sp = _sandbox_copy_in(root, real_path)
                    os.makedirs(os.path.dirname(sp), mode=0o700, exist_ok=True)
                    current = _read_text(sp) if os.path.exists(sp) else ""
                    after = _merge_sysctl_text(current, a.get("values") or {})
                    _atomic_write(sp, after, 0o644)
                    results.append({
                        "index": i, "type": kind, "ok": True, "action": a, "target": real_path,
                        "detail": "沙箱内 sysctl 配置已合并 %d 项（未执行 sysctl -w）" % len(a.get("values") or {}),
                        "sandbox_path": sp, "would_run": [], "executed": True,
                    })
                elif kind == "file.write":
                    ok, res = validate_write_path(a.get("path", ""))
                    if not ok:
                        raise ValueError(res)
                    sp = _sandbox_copy_in(root, res)
                    os.makedirs(os.path.dirname(sp), mode=0o700, exist_ok=True)
                    _atomic_write(sp, a.get("content", ""), 0o644)
                    results.append({
                        "index": i, "type": kind, "ok": True, "action": a, "target": res,
                        "detail": "沙箱内已写入文件（%d 字节）" % len(a.get("content", "").encode("utf-8")),
                        "sandbox_path": sp, "would_run": [], "executed": True,
                    })
                else:
                    argv = _would_run_argv(a)
                    results.append({
                        "index": i, "type": kind, "ok": True, "action": a, "target": target,
                        "detail": "沙箱不执行系统命令；仅记录拟执行命令，未调用任何真实二进制",
                        "sandbox_path": None, "would_run": argv, "executed": False,
                    })
            except Exception as exc:  # noqa: BLE001
                results.append({
                    "index": i, "type": kind, "ok": False, "action": a, "target": target,
                    "detail": str(exc), "sandbox_path": None, "would_run": [], "executed": False,
                })
        for v in p.get("verify") or []:
            vtype = v.get("type")
            if vtype == "theme_mode":
                sp = _sandbox_map(root, _theme_real_path())
                got = _read_text(sp).strip()
                ok = _theme_matches(v.get("mode"), got)
                verify_results.append({"type": vtype, "ok": ok,
                                        "message": "沙箱主题模式应为 %s，实际 %s" % (v.get("mode"), got or "(空)")})
            elif vtype == "file_contains":
                sp = _sandbox_map(root, v.get("path", ""))
                ok = os.path.exists(sp) and v.get("text", "") in _read_text(sp)
                verify_results.append({"type": vtype, "ok": ok,
                                        "message": "沙箱文件 %s %s包含 %r" % (sp, "" if ok else "不", v.get("text", ""))})
            else:
                verify_results.append({"type": vtype, "ok": False,
                                        "message": "沙箱不执行验证命令: %s" % " ".join(v.get("argv") or [])})
        all_ok = all(r["ok"] for r in results) and all(v["ok"] for v in verify_results)
        result = {
            "ok": all_ok,
            "proposal_id": pid,
            "root": root,
            "kept": kept,
            "cleaned_up": False,
            "results": results,
            "verify_results": verify_results,
            "modifies_system": False,
            "note": "沙箱在临时隔离根内执行文件/sysctl/主题类动作；系统命令类动作仅记录拟执行命令但未执行；真实系统字节级未变化，提案状态与历史记录未被修改。",
        }
        return result
    finally:
        if not kept:
            shutil.rmtree(root, ignore_errors=True)
        if result is not None:
            result["cleaned_up"] = not kept


# 别名
dry_run_proposal = sandbox_run


# --------------------------------------------------------------------------- user-editable helpers
def _get_path(obj, dotted):
    cur = obj
    for k in dotted.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None, False
    return cur, True


def _set_path(obj, dotted, value):
    parts = dotted.split(".")
    cur = obj
    for k in parts[:-1]:
        if k not in cur or not isinstance(cur[k], dict):
            cur[k] = {}
        cur = cur[k]
    cur[parts[-1]] = value


def config_get(key):
    prof = load_profile()
    v, ok = _get_path(prof, key)
    if ok:
        return v, True
    cfg = load_config()
    return _get_path(cfg, key)


def config_set(key, value, target="profile"):
    if target not in ("profile", "config", "autonomy"):
        return {"ok": False, "error": "target 只能是 profile/config/autonomy"}
    if target == "profile":
        obj = load_profile(); pfile = os.path.join(_config_dir(), "profile.json")
        locks = obj.get("locked_fields") or []
    elif target == "config":
        if key in ("require_root_mode",):
            return {"ok": False, "error": "require_root_mode 是硬规则，不能被修改（AI 修改只允许 Root 模式）。"}
        obj = load_config(); pfile = os.path.join(_config_dir(), "config.json")
        locks = obj.get("locked_fields") or []
    else:
        obj = load_autonomy(); pfile = os.path.join(_config_dir(), "autonomy.json")
        locks = []
    if key in locks:
        return {"ok": False, "error": "字段 %s 已锁定；先解锁（augus-breathe unlock %s）再修改。" % (key, key)}
    _set_path(obj, key, value)
    _write_json(pfile, obj)
    return {"ok": True, "file": pfile, "key": key, "value": value}


def lock_field(key, lock=True, target="profile"):
    if target not in ("profile", "config"):
        return {"ok": False, "error": "target 只能是 profile/config"}
    if target == "profile":
        obj = load_profile(); pfile = os.path.join(_config_dir(), "profile.json")
    else:
        obj = load_config(); pfile = os.path.join(_config_dir(), "config.json")
    locks = list(obj.get("locked_fields") or [])
    if lock and key not in locks:
        locks.append(key)
    if not lock and key in locks:
        locks.remove(key)
    obj["locked_fields"] = locks
    _write_json(pfile, obj)
    return {"ok": True, "key": key, "locked": lock, "locked_fields": locks}


def editable_files():
    cdir = _config_dir()
    return [
        {"path": os.path.join(cdir, "config.json"), "desc": "引擎开关/规划器/保留数量（Root 门禁不可关闭）"},
        {"path": os.path.join(cdir, "autonomy.json"), "desc": "自主等级说明（当前实现所有系统修改都需 Root 模式）"},
        {"path": os.path.join(cdir, "profile.json"), "desc": "用户画像、偏好、锁定字段"},
        {"path": _prompt_path(), "desc": "AI 规划器系统提示词（可改风格与约束）"},
        {"path": _rules_dir(), "desc": "用户规则目录：关键词 → 动作，生成提案时自动追加"},
        {"path": _proposals_dir(), "desc": "待执行/已执行提案，可直接编辑 JSON 后 apply"},
        {"path": _history_path(), "desc": "历史记录（只追加，可查看）"},
    ]


def status():
    ensure_user_config()
    cfg = load_config()
    allowed, reason, mode = root_gate()
    items = list_proposals()
    counts = {"pending": 0, "applied": 0, "needs_info": 0, "rejected": 0, "rolled_back": 0, "failed": 0, "other": 0}
    for p in items:
        st = p.get("status", "other")
        counts[st if st in counts else "other"] += 1
    return {
        "version": VERSION,
        "mode": mode,
        "root_mode": mode == HARD_MODE,
        "can_modify": bool(allowed),
        "gate_reason": reason,
        "config_dir": _config_dir(),
        "state_dir": _state_dir(),
        "planner": cfg.get("planner", "auto"),
        "enabled": bool(cfg.get("enabled", True)),
        "require_root_mode": True,
        "counts": counts,
        "total": len(items),
        "last_proposal": ({"id": items[0]["id"], "title": items[0].get("title"), "status": items[0].get("status")}
                          if items else None),
        "editable_files": editable_files(),
        "context": collect_context(),
    }


def history(limit=30):
    lines = _read_text(_history_path()).splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def readings(limit=20):
    lines = _read_text(_readings_path()).splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def format_context_status(st):
    ctx = st.get("context") or {}
    return "模式 %s ｜ 主题 %s ｜ 可用内存 %s / %s ｜ 根分区 %.1f%%" % (
        st.get("mode"), ctx.get("theme"), _gib(ctx.get("mem_avail", 0)), _gib(ctx.get("mem_total", 0)),
        ctx.get("disk_pct", 0.0))


def format_proposal(p, brief=False):
    lines = []
    status_icon = {"pending": "⏳", "applied": "✅", "rolled_back": "↩️", "failed": "❌",
                   "rejected": "🗑️", "needs_info": "❓"}.get(p.get("status"), "•")
    lines.append("%s %s  [%s]  %s" % (status_icon, p.get("id"), p.get("status"), p.get("title")))
    lines.append("   用户反馈：%s" % p.get("user_request", ""))
    if p.get("summary"):
        lines.append("   摘要：%s" % p.get("summary"))
    if not brief:
        for d in p.get("diagnosis") or []:
            lines.append("   · %s" % d)
        for i, a in enumerate(p.get("actions") or []):
            lines.append("   动作 #%d [%s/%s] %s" % (i + 1, a.get("type"), a.get("risk"), a.get("reason", "")))
            if a.get("type") == "theme.set":
                lines.append("      mode=%s" % a.get("mode"))
            elif a.get("type") == "sysctl.set":
                lines.append("      values=%s" % json.dumps(a.get("values"), ensure_ascii=False))
            elif a.get("type") == "file.write":
                lines.append("      path=%s（%d 字节）" % (a.get("path"), len(a.get("content", "").encode())))
            elif a.get("type") == "service.set":
                lines.append("      unit=%s state=%s" % (a.get("unit"), a.get("state")))
            elif a.get("type") == "package.set":
                lines.append("      name=%s state=%s" % (a.get("name"), a.get("state")))
            elif a.get("type") == "mode.power":
                lines.append("      profile=%s" % a.get("profile"))
            elif a.get("type") == "command.run":
                lines.append("      argv=%s" % json.dumps(a.get("argv"), ensure_ascii=False))
        lines.append("   可编辑文件：%s" % p.get("editable_file", ""))
    return "\n".join(lines)
