# -*- coding: utf-8 -*-
"""Augus OS Wayland 兼容审计与诚实降级辅助层（wayland_compat）。

设计原则：
  1. 诚实第一：只有真实探测到 X11 Display / XWayland / xdg-desktop-portal 接口，
     才报告“可用”。纯 Wayland 会话且没有可用 portal 或专用工具时，一律返回
     supported=False 并给出原因与建议，绝不返回“可用”来充数。
  2. 纯标准库：不依赖 GTK / python-xlib / dbus-python，可在无显示服务器的环境
     （单元测试、tty、容器）下真实执行探测逻辑。
  3. 所有探测函数接受可选 env 字典；工具查找支持 AUGUS_WAYLAND_TOOL_PATH 覆盖，
     便于测试在隔离 PATH 下验证“缺少工具 → 诚实降级”的分支。

本模块同时提供自研应用 Wayland 兼容矩阵（静态审计 + 运行时能力判定），
供 RemoteDesk / QuickUse / Framegen / Frost / Island / Spotlight / ThemeEngine
在 X11 与 Wayland 会话下做一致、可解释的降级。

命令行：python3 wayland_compat.py [--json] [audit] [--app APP]
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import sys

VERSION = "1.0.0"

PORTAL_DEST = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_IFACES = {
    "screencast": "org.freedesktop.portal.ScreenCast",
    "remotedesktop": "org.freedesktop.portal.RemoteDesktop",
}

# ---------------------------------------------------------------------------
# 自研应用 Wayland 兼容矩阵
#   x11        : X11/Xfce 会话下的支持级别（native / degraded / unsupported）
#   wayland    : Wayland 会话下的支持级别（仅当运行探测确认对应能力才真正生效）
#   requirement: 该能力在 Wayland 下需要的真实后端（portal / 工具 / 无）
#   note       : 面向用户的中文说明（降级时原样呈现）
# ---------------------------------------------------------------------------
FEATURES = {
    "RemoteDesk": {
        "capture": {
            "title": "屏幕采集",
            "x11": "native", "wayland": "portal",
            "requirement": "portal_screencast",
            "note": "Wayland 下通过 xdg-desktop-portal ScreenCast（PipeWire 流）采集；"
                    "portal 不可用时诚实提示不可用，不回退假装抓屏。",
        },
        "input": {
            "title": "键鼠输入注入",
            "x11": "native", "wayland": "portal",
            "requirement": "portal_remotedesktop",
            "note": "Wayland 下通过 xdg-desktop-portal RemoteDesktop 的 NotifyPointer*/NotifyKeyboard* 注入；"
                    "portal 不支持时仅能观看、不能操作，并在界面明示。",
        },
        "clipboard": {
            "title": "剪贴板同步",
            "x11": "native", "wayland": "tool",
            "requirement": "wl_clipboard",
            "note": "Wayland 下依赖 wl-clipboard（wl-copy / wl-paste）；未安装时禁用并提示。",
        },
    },
    "QuickUse": {
        "hotkey": {
            "title": "全局快捷键（XGrabKey）",
            "x11": "native", "wayland": "unsupported",
            "requirement": "none",
            "note": "Wayland 不允许客户端全局抓键；快捷键改由 xfwm4 / 合成器快捷键绑定（Xfce Wayland 会话不可用时诚实降级为桌面快捷键条目）。",
        },
        "window_op": {
            "title": "窗口操作（最小化/平铺/切换）",
            "x11": "native", "wayland": "tool",
            "requirement": "wmctrl_or_swaymsg",
            "note": "Wayland 下仅当窗口管理器提供命令接口（如 wmctrl/XWayland 窗口或 swaymsg）才可用；否则禁用并提示。",
        },
        "screenshot": {
            "title": "截图",
            "x11": "native", "wayland": "tool",
            "requirement": "grim_or_portal",
            "note": "Wayland 下使用 grim（wlr-screencopy）或 xdg-desktop-portal Screenshot；都没有时诚实提示不可用。",
        },
    },
    "Framegen": {
        "present": {
            "title": "帧生成叠层显示（override-redirect / XComposite）",
            "x11": "native", "wayland": "unsupported",
            "requirement": "none",
            "note": "Wayland 不允许客户端自由定位/叠加窗口；帧生成仅保留纯计算估算，不显示叠层。",
        },
    },
    "Frost": {
        "window_hide": {
            "title": "窗口隐藏（unmap 窗口）",
            "x11": "native", "wayland": "unsupported",
            "requirement": "none",
            "note": "Wayland 客户端无法隐藏其他应用窗口；冰封仍可经 cgroup/CRIU 冻结进程，但不隐藏窗口。",
        },
        "cgroup_freeze": {
            "title": "进程冻结（cgroup v2 / CRIU）",
            "x11": "native", "wayland": "native",
            "requirement": "none",
            "note": "内核级冻结与显示服务器无关，X11 与 Wayland 均可用（取决于权限与内核能力）。",
        },
    },
    "Island": {
        "overlay": {
            "title": "灵动岛叠层定位",
            "x11": "native", "wayland": "unsupported",
            "requirement": "none",
            "note": "Wayland 不允许普通客户端设置全局屏幕坐标叠层；灵动岛在 Wayland 下停用并说明原因。",
        },
    },
    "Spotlight": {
        "hotkey": {
            "title": "全局呼出热键",
            "x11": "native", "wayland": "tool",
            "requirement": "compositor_hotkey",
            "note": "Wayland 下需由合成器/桌面环境绑定热键（如 xfce4-keyboard-shortcuts 或 compositor 配置）调用 augus-spotlight。",
        },
        "window_focus": {
            "title": "读取活动窗口/定位搜索框",
            "x11": "native", "wayland": "unsupported",
            "requirement": "none",
            "note": "Wayland 不暴露其他窗口信息与全局定位；搜索框位置由自身决定，读取活动窗口功能停用。",
        },
    },
    "ThemeEngine": {
        "gtk_theme": {
            "title": "GTK 主题 / 字体 / 图标（gsettings / settings.ini）",
            "x11": "native", "wayland": "native",
            "requirement": "none",
            "note": "GTK 配置与显示服务器无关，两种会话均生效。",
        },
        "wm_decor": {
            "title": "窗口装饰与合成器毛玻璃（xfwm4 + picom）",
            "x11": "native", "wayland": "unsupported",
            "requirement": "none",
            "note": "xfwm4 / picom 仅支持 X11；Wayland 会话下主题引擎只应用 GTK 部分并明示窗口装饰不生效。",
        },
    },
}

# 静态审计规则：命中这些调用说明该文件存在 X11 专属路径
X11_AUDIT_RULES = (
    ("xdotool", re.compile(r"\bxdotool\b")),
    ("xclip/xsel", re.compile(r"\b(xclip|xsel)\b")),
    ("xprop/xwininfo/wmctrl", re.compile(r"\b(xprop|xwininfo|wmctrl)\b")),
    ("ffmpeg x11grab", re.compile(r"x11grab")),
    ("python-xlib/Xlib", re.compile(r"\b(import Xlib|from Xlib|python3?-xlib)\b")),
    ("xrandr", re.compile(r"\bxrandr\b")),
    ("DISPLAY 环境变量", re.compile(r"os\.environ(?:\.get)?\(?\[?[\"']DISPLAY[\"']")),
)

# 自研应用 -> 源码位置（相对 airootfs）
APP_FILES = {
    "RemoteDesk": ["usr/local/lib/augusos/remote_engine.py",
                   "usr/local/lib/augusos/remotedesk/remotedesk_server.py",
                   "usr/local/bin/augus-remote-gui"],
    "QuickUse": ["usr/local/bin/augus-quickuse-helper",
                 "usr/local/bin/augus-quickuse-gui",
                 "usr/local/bin/augus-quickuse"],
    "Framegen": ["usr/local/bin/augus-framegen",
                 "usr/local/bin/augus-framegen-daemon"],
    "Frost": ["usr/local/lib/augusos/frost_engine.py",
              "usr/local/bin/augus-frost",
              "usr/local/bin/augus-frost-gui"],
    "Island": ["usr/local/bin/augus-island"],
    "Spotlight": ["usr/local/bin/augus-spotlight"],
    "ThemeEngine": ["usr/local/bin/augus-theme-engine"],
}

_PORTAL_CACHE = {}


def _which(name, env=None):
    env = os.environ if env is None else env
    tool_path = env.get("AUGUS_WAYLAND_TOOL_PATH")
    if tool_path is not None:
        for d in tool_path.split(os.pathsep):
            if not d:
                continue
            cand = os.path.join(d, name)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        return ""
    p = shutil.which(name, path=env.get("PATH")) if env.get("PATH") else shutil.which(name)
    if p:
        return p
    for cand in ("/usr/local/bin/" + name, "/usr/bin/" + name, "/usr/sbin/" + name):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def _run(argv, env=None, timeout=3):
    """执行探测命令，返回 (returncode, stdout+stderr)；失败返回 (None, 错误文本)。"""
    try:
        use_env = None
        if env is not None:
            use_env = dict(os.environ)
            for k in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE",
                      "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"):
                if k in env:
                    use_env[k] = env[k]
                else:
                    use_env.pop(k, None)
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, env=use_env)
        return p.returncode, (p.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001
        return None, "%s: %s" % (type(exc).__name__, exc)


def session_type(env=None):
    """返回 'wayland' | 'x11' | 'none'。

    判定顺序：显式 XDG_SESSION_TYPE（仅 wayland/x11 时采信，tty 不算）→
    WAYLAND_DISPLAY → DISPLAY。Wayland 会话同时带 XWayland 的 DISPLAY 时仍判 wayland。
    """
    env = os.environ if env is None else env
    st = (env.get("XDG_SESSION_TYPE") or "").strip().lower()
    wl = (env.get("WAYLAND_DISPLAY") or "").strip()
    x11 = (env.get("DISPLAY") or "").strip()
    if st == "wayland" or (wl and st != "x11"):
        return "wayland"
    if st == "x11" or x11:
        return "x11"
    return "none"


def is_wayland(env=None):
    return session_type(env) == "wayland"


def is_x11(env=None):
    return session_type(env) == "x11"


def xwayland_present(env=None):
    """Wayland 会话下检测 XWayland（DISPLAY 存在且 X 服务可连）。返回 bool。"""
    env = os.environ if env is None else env
    if not is_wayland(env):
        return False
    disp = (env.get("DISPLAY") or "").strip()
    if not disp:
        return False
    xset = _which("xset", env)
    if not xset:
        # 无 xset 时只能依据 DISPLAY 推断存在 XWayland socket，标为 False（无法确认）
        return False
    rc, _out = _run([xset, "-display", disp, "q"], env=env, timeout=3)
    return rc == 0


def _session_bus(env=None):
    env = os.environ if env is None else env
    addr = (env.get("DBUS_SESSION_BUS_ADDRESS") or "").strip()
    if addr:
        return addr
    rt = (env.get("XDG_RUNTIME_DIR") or "").strip()
    if rt and os.path.exists(os.path.join(rt, "bus")):
        return "unix:path=" + os.path.join(rt, "bus")
    return ""


def probe_portal(env=None, refresh=False):
    """真实探测 xdg-desktop-portal 的 ScreenCast / RemoteDesktop 接口。

    返回 dict：
      available : True / False / None（None = 有总线但缺少探测工具，无法确认）
      screencast / remotedesktop : bool
      backend   : 'gdbus' | 'busctl' | None
      reason    : 中文说明
    """
    env = os.environ if env is None else env
    no_cache = bool(env.get("AUGUS_WAYLAND_NO_CACHE"))
    key = "|".join((_session_bus(env), str(no_cache)))
    if not refresh and not no_cache and key in _PORTAL_CACHE:
        return dict(_PORTAL_CACHE[key])

    res = {"available": None, "screencast": False, "remotedesktop": False,
           "backend": None, "reason": ""}
    bus = _session_bus(env)
    if not bus:
        res.update(available=False,
                   reason="无会话 D-Bus（DBUS_SESSION_BUS_ADDRESS 未设置且 $XDG_RUNTIME_DIR/bus 不存在）")
        if not no_cache:
            _PORTAL_CACHE[key] = dict(res)
        return res

    gdbus = _which("gdbus", env)
    busctl = _which("busctl", env)
    out = ""
    if gdbus:
        rc, out = _run([gdbus, "introspect", "--session", "--dest", PORTAL_DEST,
                        "--object-path", PORTAL_PATH, "--only-properties=false"],
                       env=env, timeout=4)
        if rc is not None:
            res["backend"] = "gdbus"
    if not out and busctl:
        rc, out = _run([busctl, "--user", "introspect", PORTAL_DEST, PORTAL_PATH],
                       env=env, timeout=4)
        if rc is not None:
            res["backend"] = "busctl"

    if not out:
        res.update(available=None,
                   reason="已检测到会话 D-Bus，但缺少 gdbus/busctl 或探测失败，无法确认 portal 接口")
        if not no_cache:
            _PORTAL_CACHE[key] = dict(res)
        return res

    if PORTAL_IFACES["screencast"] in out or "ScreenCast" in out:
        res["screencast"] = True
    if PORTAL_IFACES["remotedesktop"] in out or "RemoteDesktop" in out:
        res["remotedesktop"] = True
    res["available"] = bool(res["screencast"] or res["remotedesktop"])
    if res["available"]:
        have = [k for k in ("screencast", "remotedesktop") if res[k]]
        res["reason"] = "xdg-desktop-portal 提供接口：" + " / ".join(have) + "（经 %s 探测）" % res["backend"]
    else:
        res["reason"] = "xdg-desktop-portal.Desktop 未导出 ScreenCast/RemoteDesktop 接口（未安装 portal 后端）"
    if not no_cache:
        _PORTAL_CACHE[key] = dict(res)
    return res


def _tool(name, env=None):
    return bool(_which(name, env))


def pipewire_consumer(env=None):
    """探测是否存在可消费 portal ScreenCast PipeWire 流的真实帧消费端。

    真实探测顺序：
      1. GStreamer：gst-launch-1.0 可用，且 gst-inspect-1.0 能查到 pipewiresrc 元素；
      2. ffmpeg：ffmpeg 可用且 -devices 列表里出现 pipewire 输入。
    返回 dict：
      ok        : bool（是否有任一可用消费端）
      consumer  : 'gstreamer' | 'ffmpeg' | 'none'
      detail    : 中文说明（不可用时写明缺什么）
    """
    env = os.environ if env is None else env
    gst_launch = _which("gst-launch-1.0", env)
    gst_inspect = _which("gst-inspect-1.0", env)
    if gst_launch and gst_inspect:
        rc, out = _run([gst_inspect, "pipewiresrc"], env=env, timeout=4)
        if rc == 0 and "pipewiresrc" in out:
            return {"ok": True, "consumer": "gstreamer",
                    "detail": "GStreamer pipewiresrc 可用（gst-launch-1.0 + gst-inspect-1.0）"}
    ff = _which("ffmpeg", env)
    if ff:
        rc, out = _run([ff, "-hide_banner", "-devices"], env=env, timeout=5)
        if rc == 0 and "pipewire" in out.lower():
            return {"ok": True, "consumer": "ffmpeg",
                    "detail": "ffmpeg 内置 pipewire 输入可用"}
    missing = []
    if not gst_launch:
        missing.append("gst-launch-1.0 / gstreamer1.0-pipewire")
    if not ff:
        missing.append("ffmpeg")
    return {"ok": False, "consumer": "none",
            "detail": "缺少 PipeWire 帧消费端（%s）；portal 抓屏无法产出帧" % "、".join(missing)}


def capabilities(env=None, refresh=False):
    """汇总当前会话能力（真实探测结果，供 GUI/CLI/测试展示）。"""
    env = os.environ if env is None else env
    st = session_type(env)
    portal = probe_portal(env, refresh=refresh)
    consumer = pipewire_consumer(env)
    gst_launch = bool(_which("gst-launch-1.0", env))
    caps = {
        "session": st,
        "display": (env.get("DISPLAY") or ""),
        "wayland_display": (env.get("WAYLAND_DISPLAY") or ""),
        "xwayland": xwayland_present(env),
        "portal": portal,
        "portal_screencast": bool(portal.get("screencast")),
        "portal_remotedesktop": bool(portal.get("remotedesktop")),
        "pipewire_consumer": consumer,
        "tools": {
            "xdotool": _tool("xdotool", env),
            "wmctrl": _tool("wmctrl", env),
            "grim": _tool("grim", env),
            "wl_copy": _tool("wl-copy", env),
            "wl_paste": _tool("wl-paste", env),
            "xclip": _tool("xclip", env),
            "xsel": _tool("xsel", env),
            "ffmpeg": _tool("ffmpeg", env),
            "xset": _tool("xset", env),
            "gdbus": _tool("gdbus", env),
            "busctl": _tool("busctl", env),
            "gst_launch": gst_launch,
        },
    }
    return caps


def support(app, feature, caps=None, env=None):
    """返回单个 (应用, 能力) 的诚实可用性判定。

    dict 字段：
      app, feature, title, session, supported(bool), level
        native / portal / tool / degraded / unsupported
      backend   : 实际后端描述（x11 / portal:ScreenCast / wl-clipboard / none ...）
      reason    : 中文原因（supported=False 时必填）
      note      : 矩阵说明
    """
    caps = caps if caps is not None else capabilities(env=env)
    matrix = FEATURES.get(app, {})
    spec = matrix.get(feature)
    if spec is None:
        return {"app": app, "feature": feature, "title": feature, "session": caps["session"],
                "supported": None, "level": "unknown", "backend": "none",
                "reason": "未登记的 %s/%s 能力，无法判定（不假设可用）" % (app, feature),
                "note": ""}
    session = caps["session"]
    title = spec.get("title", feature)
    note = spec.get("note", "")
    req = spec.get("requirement", "none")

    if session == "wayland":
        raw = spec.get("wayland", "unsupported")
        tools = caps.get("tools", {})
        ok, level, backend, reason = False, "unsupported", "none", ""
        if raw == "native":
            ok, level, backend, reason = True, "native", "wayland-native", "Wayland 原生可用（与显示服务器无关）"
        elif req == "portal_screencast":
            consumer = caps.get("pipewire_consumer") or {}
            has_portal = bool(caps.get("portal_screencast"))
            has_consumer = bool(consumer.get("ok"))
            ok = has_portal and has_consumer
            if has_portal and not has_consumer:
                backend = "none"
                reason = "xdg-desktop-portal ScreenCast 可用，但缺少 PipeWire 帧消费端：" + consumer.get("detail", "")
            else:
                backend = "portal:ScreenCast" if ok else "none"
                reason = ("xdg-desktop-portal ScreenCast 可用" if ok else
                          "xdg-desktop-portal ScreenCast 不可用：" + (caps["portal"].get("reason") or "portal 未提供该接口"))
            level = "portal" if ok else "unsupported"
        elif req == "portal_remotedesktop":
            ok = bool(caps.get("portal_remotedesktop"))
            backend = "portal:RemoteDesktop" if ok else "none"
            reason = ("xdg-desktop-portal RemoteDesktop 可用" if ok else
                      "xdg-desktop-portal RemoteDesktop 不可用：" + (caps["portal"].get("reason") or "portal 未提供该接口"))
            level = "portal" if ok else "unsupported"
        elif raw == "portal":
            ok = bool(caps.get("portal", {}).get("available"))
            backend = "portal" if ok else "none"
            reason = "portal 可用" if ok else ("xdg-desktop-portal 不可用：" + (caps["portal"].get("reason") or ""))
            level = "portal" if ok else "unsupported"
        elif req == "wl_clipboard":
            ok = bool(tools.get("wl_copy") and tools.get("wl_paste"))
            backend = "wl-clipboard" if ok else "none"
            reason = "已检测到 wl-copy/wl-paste" if ok else "缺少 wl-clipboard（wl-copy/wl-paste）"
            level = "tool" if ok else "unsupported"
        elif req == "wmctrl_or_swaymsg":
            ok = bool(tools.get("wmctrl") or _tool("swaymsg", env))
            backend = "wmctrl/swaymsg" if ok else "none"
            reason = "窗口管理器命令接口可用" if ok else "Wayland 下缺少 wmctrl/swaymsg 等窗口操作接口"
            level = "tool" if ok else "unsupported"
        elif req == "grim_or_portal":
            ok = bool(tools.get("grim") or caps.get("portal_screencast"))
            backend = ("grim" if tools.get("grim") else
                       ("portal:ScreenCast" if caps.get("portal_screencast") else "none"))
            reason = "grim 或 portal Screenshot 可用" if ok else "缺少 grim 且 xdg-desktop-portal 不可用"
            level = "tool" if ok else "unsupported"
        elif req == "compositor_hotkey":
            ok, level, backend = False, "degraded", "compositor-binding"
            reason = "Wayland 客户端不能自抓全局热键，需由合成器绑定热键后调用（见 note）"
        else:
            reason = "Wayland 会话不支持该 X11 专属能力"
        return {"app": app, "feature": feature, "title": title, "session": session,
                "supported": bool(ok), "level": level, "backend": backend,
                "reason": reason, "note": note}

    if session == "x11":
        raw = spec.get("x11", "native")
        ok = raw == "native"
        return {"app": app, "feature": feature, "title": title, "session": session,
                "supported": ok, "level": raw if ok else "unsupported",
                "backend": "x11" if ok else "none",
                "reason": "X11 会话可用" if ok else "X11 会话下不可用", "note": note}

    return {"app": app, "feature": feature, "title": title, "session": "none",
            "supported": False, "level": "unsupported", "backend": "none",
            "reason": "无图形会话（DISPLAY 与 WAYLAND_DISPLAY 均未设置）", "note": note}


def app_support(app, caps=None, env=None):
    """某应用全部能力的判定列表。"""
    caps = caps if caps is not None else capabilities(env=env)
    return [support(app, f, caps=caps) for f in FEATURES.get(app, {})]


def remote_desk_plan(caps=None, env=None, requested: str = "auto") -> dict:
    """RemoteDesk 后端选择建议（auto / portal / x11 / none 由调用方约束）。

    返回 dict：
      session     : 'wayland' | 'x11' | 'none'
      backend     : 'portal' | 'x11' | 'none'
      capture     : support() 判定结果（RemoteDesk/capture）
      input       : support() 判定结果（RemoteDesk/input）
      clipboard   : support() 判定结果（RemoteDesk/clipboard）
      degrade     : list[str] 中文降级/不可用原因（可多条）
      note        : 面向 CLI/GUI 的一句话说明
    规则（诚实降级，绝不假报）：
      * 无图形会话 → backend=none；
      * X11 会话 → backend=x11（真实抓屏/注入由服务端运行时再探测）；
      * 纯 Wayland：仅当 ScreenCast 接口与 PipeWire 消费端都在才走 portal 采集；
        采集不可用时 backend=none，不允许回退 x11grab/grim 冒充 portal 抓屏；
        输入需 RemoteDesktop 接口，缺失时仅可观看、不可操作。
    requested 非 auto 时做显式约束：portal/x11 不可用则降为 none 并写明原因。
    """
    caps = caps if caps is not None else capabilities(env=env)
    capture = support("RemoteDesk", "capture", caps=caps)
    inp = support("RemoteDesk", "input", caps=caps)
    clip = support("RemoteDesk", "clipboard", caps=caps)
    degrade = list(dict.fromkeys(r for r in (capture["reason"], inp["reason"]) if r))

    session = caps["session"]
    backend = "none"
    if session == "x11":
        backend = "x11"
    elif session == "wayland" and capture["supported"]:
        backend = "portal"

    if requested == "x11":
        if session == "x11":
            backend = "x11"
        else:
            backend = "none"
            degrade.append("显式指定 X11 后端，但当前不是 X11 会话（%s）" % session)
    elif requested == "portal":
        if backend != "portal":
            backend = "none"
            degrade.append("显式指定 portal 后端，但当前会话 portal 采集不可用")
    elif requested == "none":
        backend = "none"

    if session == "none":
        note = "无图形会话（DISPLAY 与 WAYLAND_DISPLAY 均未设置），RemoteDesk 无法抓屏"
    elif backend == "x11":
        note = "X11 会话：使用原生 x11grab / XTest 采集与注入"
    elif backend == "portal":
        note = "Wayland 会话：使用 xdg-desktop-portal ScreenCast/RemoteDesktop（PipeWire）"
    else:
        note = "纯 Wayland 会话且 portal 不可用：不回退 X11 抓屏，RemoteDesk 采集/输入已停用"
    return {"session": session, "backend": backend, "capture": capture, "input": inp,
            "clipboard": clip, "degrade": degrade, "note": note,
            "portal": caps.get("portal", {})}


def feature_ok(app, feature, env=None):
    """布尔便捷判定：仅当真实可用才返回 True。"""
    return bool(support(app, feature, env=env).get("supported"))


def degrade_notice(app, feature, env=None, caps=None):
    """返回给 CLI/GUI 展示的降级说明；能力真实可用时返回空字符串。"""
    r = support(app, feature, caps=caps, env=env)
    if r["supported"]:
        return ""
    head = "⚠ Wayland 兼容：%s 的「%s」当前不可用（%s）：%s" % (app, r["title"], r["session"], r["reason"])
    if r.get("note"):
        head += "。" + r["note"]
    return head


def matrix_rows(caps=None, env=None):
    """全部 (应用, 能力) 的运行时判定汇总，供审计与 GUI 使用。"""
    caps = caps if caps is not None else capabilities(env=env)
    rows = []
    for app in FEATURES:
        rows.extend(app_support(app, caps=caps))
    return rows


def _airootfs_root(root=None):
    if root:
        return root
    here = os.path.dirname(os.path.realpath(__file__))
    # .../usr/local/lib/augusos/wayland_compat.py -> airootfs
    cand = os.path.normpath(os.path.join(here, "..", "..", "..", ".."))
    if os.path.isdir(os.path.join(cand, "usr", "local", "bin")):
        return cand
    return os.path.normpath(os.path.join(here, "..", "..", "..", "..", "..", "..", "profile", "airootfs"))


def static_audit(root=None):
    """静态审计自研应用源码中的 X11 专属调用（不依赖运行环境，真实读取文件）。"""
    root = _airootfs_root(root)
    apps = []
    for app, rels in APP_FILES.items():
        entries = []
        for rel in rels:
            path = os.path.join(root, rel)
            if not os.path.isfile(path):
                entries.append({"file": rel, "exists": False, "hits": []})
                continue
            try:
                text = open(path, encoding="utf-8", errors="replace").read()
            except OSError as exc:
                entries.append({"file": rel, "exists": True, "hits": [], "error": str(exc)})
                continue
            hits = []
            for name, rx in X11_AUDIT_RULES:
                n = len(rx.findall(text))
                if n:
                    hits.append({"rule": name, "count": n})
            uses_compat = "wayland_compat" in text
            entries.append({"file": rel, "exists": True, "hits": hits, "uses_wayland_compat": uses_compat})
        apps.append({"app": app, "features": list(FEATURES.get(app, {}).keys()), "files": entries})
    return {"root": root, "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "apps": apps}


def audit(root=None, env=None):
    """运行时能力 + 静态审计合并报告。"""
    caps = capabilities(env=env)
    return {
        "version": VERSION,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "session": caps["session"],
        "capabilities": caps,
        "matrix": matrix_rows(caps=caps),
        "static": static_audit(root),
    }


def format_caps(caps):
    st = caps["session"]
    portal = caps["portal"]
    lines = [
        "会话类型: %s" % {"wayland": "Wayland", "x11": "X11", "none": "无图形会话"}.get(st, st),
        "DISPLAY: %s   WAYLAND_DISPLAY: %s   XWayland: %s" % (
            caps["display"] or "未设置", caps["wayland_display"] or "未设置",
            "可用" if caps["xwayland"] else ("未检测到" if st == "wayland" else "不适用")),
        "xdg-desktop-portal: %s（%s）" % (
            {True: "可用", False: "不可用", None: "无法确认"}.get(portal.get("available"), "?"),
            portal.get("reason", "")),
    ]
    t = caps["tools"]
    consumer = caps.get("pipewire_consumer") or {}
    lines.append("工具: " + " ".join("%s=%s" % (k, "✓" if t.get(k) else "✗") for k in
                                      ("xdotool", "wmctrl", "grim", "wl_copy", "wl_paste", "ffmpeg", "gdbus", "busctl")))
    lines.append("PipeWire 消费端: %s（%s）" % (
        "可用 · " + consumer.get("consumer", "") if consumer.get("ok") else "不可用",
        consumer.get("detail", "")))
    return "\n".join(lines)


def format_matrix(rows):
    lines = []
    for r in rows:
        mark = "✓" if r["supported"] else ("△" if r["level"] == "degraded" else "✗")
        lines.append("  %s %-11s %-28s [%s/%s] %s" % (
            mark, r["app"], r["title"], r["session"], r["level"],
            r["backend"] if r["supported"] else r["reason"]))
    return "\n".join(lines)


def format_audit(report, as_json=False):
    if as_json:
        return json.dumps(report, ensure_ascii=False, indent=2)
    lines = ["Augus OS Wayland 兼容审计报告（wayland_compat v%s，%s）" % (report["version"], report["generated_at"]),
             "", "[运行时能力]", format_caps(report["capabilities"]), "", "[能力矩阵]",
             format_matrix(report["matrix"]), "", "[静态源码审计]"]
    for app in report["static"]["apps"]:
        total = sum(sum(h["count"] for h in f.get("hits", [])) for f in app["files"])
        compat = any(f.get("uses_wayland_compat") for f in app["files"])
        lines.append("  %-11s X11 专属调用命中 %d 处；已接入 wayland_compat: %s" % (
            app["app"], total, "是" if compat else "否"))
        for f in app["files"]:
            if f.get("hits"):
                lines.append("      %s: %s" % (f["file"], ", ".join("%s×%d" % (h["rule"], h["count"]) for h in f["hits"])))
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    app = None
    if "--app" in argv:
        i = argv.index("--app")
        app = argv[i + 1] if i + 1 < len(argv) else None
        del argv[i:i + 2]
    cmd = argv[0] if argv else "audit"
    if cmd in ("-V", "--version", "version"):
        print("wayland_compat %s" % VERSION)
        return 0
    if cmd == "caps":
        caps = capabilities()
        print(json.dumps(caps, ensure_ascii=False, indent=2) if as_json else format_caps(caps))
        return 0
    if cmd == "support" and app:
        rows = app_support(app)
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print(format_matrix(rows))
        return 0
    if cmd == "audit":
        rep = audit()
        if app:
            rep["matrix"] = [r for r in rep["matrix"] if r["app"] == app]
            rep["static"]["apps"] = [a for a in rep["static"]["apps"] if a["app"] == app]
        print(format_audit(rep, as_json=as_json))
        return 0
    print("用法: wayland_compat.py [audit|caps|support --app APP] [--json]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
