#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS Wayland 兼容层（P1-2）测试。

覆盖：
  1. 会话类型判定 / portal 探测（无总线 → 诚实不可用；伪造 gdbus 提供接口 → 可用）
  2. 7 个自研应用的运行时能力判定矩阵（X11 原生可用；纯 Wayland 无 portal 一律诚实 False）
  3. 远端桌面后端选择（X11 → x11grab/XTest；Wayland+portal → portal；Wayland 无 portal → none）
  4. remotedesk/portal_backend 的 GVariant 解析（objectpath / dict / streams）与错误类型
  5. augus-wayland-audit CLI（audit / caps / support --app / --json）
  6. 静态审计：各应用主文件确实接入 wayland_compat
  7. QuickUse / Framegen / Island / Spotlight / ThemeEngine 在 Wayland 下的真实降级行为
     （不创建叠层窗口、不调用 xprop、不写 xfwm4 装饰、给出中文说明，且 X11 行为不变）
"""
import json
import os
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
AIROOT = os.path.join(ROOT, "profile/airootfs")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
BIN = os.path.join(AIROOT, "usr/local/bin")
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
AUDIT_CLI = os.path.join(BIN, "augus-wayland-audit")
sys.path.insert(0, LIB)
sys.path.insert(0, os.path.join(LIB, "remotedesk"))

import wayland_compat as wc  # noqa: E402

TMP = tempfile.mkdtemp(prefix="augus-wayland-test-")
FAILED = []
PASSED = 0


def ok(msg):
    global PASSED
    PASSED += 1
    print("PASS: %s" % msg)


def bad(msg, detail=""):
    FAILED.append(msg)
    print("FAIL: %s%s" % (msg, ("\n      " + str(detail)) if detail else ""))


def check(cond, msg, detail=""):
    if cond:
        ok(msg)
    else:
        bad(msg, detail)


def write_exec(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def base_env(**kw):
    """最小隔离环境：空工具目录、独立 XDG_RUNTIME_DIR（无 bus）、固定 PATH。"""
    e = {
        "PATH": "/usr/bin:/bin",
        "HOME": os.path.join(TMP, "home"),
        "XDG_RUNTIME_DIR": os.path.join(TMP, "run"),
        "LANG": "C.UTF-8",
    }
    os.makedirs(e["HOME"], exist_ok=True)
    os.makedirs(e["XDG_RUNTIME_DIR"], exist_ok=True)
    e.update({k: v for k, v in kw.items() if v is not None})
    for k, v in kw.items():
        if v is None:
            e.pop(k, None)
    return e


X11_ENV = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":90"}
WAYLAND_ENV = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}


def run(cmd, env, cwd=None, timeout=40):
    return subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)


# ------------------------------------------------------------ 1. 会话与探测
def test_session():
    check(wc.session_type({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}) == "wayland",
          "XDG_SESSION_TYPE=wayland 即使带 XWayland DISPLAY 仍判 wayland")
    check(wc.session_type({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}) == "wayland",
          "仅 WAYLAND_DISPLAY 判 wayland")
    check(wc.session_type({"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0"}) == "x11",
          "显式 XDG_SESSION_TYPE=x11 优先判 x11")
    check(wc.session_type({"DISPLAY": ":0"}) == "x11" and wc.session_type({}) == "none",
          "DISPLAY → x11；无图形变量 → none")

    e = base_env(**WAYLAND_ENV)
    e["AUGUS_WAYLAND_NO_CACHE"] = "1"
    caps = wc.capabilities(env=e)
    check(caps["session"] == "wayland", "capabilities 识别 wayland 会话")
    check(caps["portal"]["available"] is False and "D-Bus" in caps["portal"]["reason"],
          "无会话 D-Bus 时 portal 诚实判不可用并给出原因", caps["portal"])
    check(caps["portal_screencast"] is False and caps["portal_remotedesktop"] is False,
          "无 D-Bus 时 ScreenCast / RemoteDesktop 均为 False")

    # 伪造 gdbus：introspect 输出同时含 ScreenCast 与 RemoteDesktop 接口
    fb = os.path.join(TMP, "fakebin-portal")
    write_exec(os.path.join(fb, "gdbus"), """#!/bin/sh
echo 'node /org/freedesktop/portal/desktop {'
echo '  interface org.freedesktop.portal.ScreenCast {'
echo '  }'
echo '  interface org.freedesktop.portal.RemoteDesktop {'
echo '  }'
echo '}'
""")
    # 伪造 GStreamer pipewiresrc 消费端（portal 抓屏的真实前提）
    write_exec(os.path.join(fb, "gst-launch-1.0"), "#!/bin/sh\nexit 0\n")
    write_exec(os.path.join(fb, "gst-inspect-1.0"),
               "#!/bin/sh\necho 'Factory Details: pipewiresrc PipeWire source'\nexit 0\n")
    e2 = base_env(**WAYLAND_ENV)
    e2.update({"PATH": fb + ":/usr/bin:/bin", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
               "AUGUS_WAYLAND_TOOL_PATH": fb, "AUGUS_WAYLAND_NO_CACHE": "1"})
    caps2 = wc.capabilities(env=e2)
    check(caps2["portal"]["available"] is True and caps2["portal_screencast"]
          and caps2["portal_remotedesktop"] and caps2["portal"]["backend"] == "gdbus",
          "伪造 gdbus introspect 后识别 ScreenCast+RemoteDesktop 可用", caps2["portal"])


# ------------------------------------------------------- 2. 运行时能力矩阵
def test_matrix():
    empty_tools = os.path.join(TMP, "empty-tools")
    os.makedirs(empty_tools, exist_ok=True)
    x11 = base_env(**X11_ENV)
    x11["AUGUS_WAYLAND_TOOL_PATH"] = empty_tools
    x11["AUGUS_WAYLAND_NO_CACHE"] = "1"
    wl = base_env(**WAYLAND_ENV)
    wl["AUGUS_WAYLAND_TOOL_PATH"] = empty_tools
    wl["AUGUS_WAYLAND_NO_CACHE"] = "1"

    # X11：X11 原生能力全部可用
    for app, feat in (("RemoteDesk", "capture"), ("RemoteDesk", "input"), ("RemoteDesk", "clipboard"),
                      ("QuickUse", "window_op"), ("QuickUse", "screenshot"), ("QuickUse", "hotkey"),
                      ("Framegen", "present"), ("Frost", "window_hide"), ("Island", "overlay"),
                      ("Spotlight", "hotkey"), ("Spotlight", "window_focus"),
                      ("ThemeEngine", "gtk_theme"), ("ThemeEngine", "wm_decor")):
        r = wc.support(app, feat, env=x11)
        if not r["supported"]:
            bad("X11 下 %s/%s 应可用：%s" % (app, feat, r))
    ok("X11 会话下 7 个应用的 13 项能力全部原生可用")

    # 纯 Wayland：无 portal 无工具 → 全部诚实 False 且给出中文原因
    expect_false = [("RemoteDesk", "capture"), ("RemoteDesk", "input"), ("RemoteDesk", "clipboard"),
                    ("QuickUse", "window_op"), ("QuickUse", "screenshot"), ("QuickUse", "hotkey"),
                    ("Framegen", "present"), ("Frost", "window_hide"), ("Island", "overlay"),
                    ("Spotlight", "hotkey"), ("Spotlight", "window_focus"), ("ThemeEngine", "wm_decor")]
    for app, feat in expect_false:
        r = wc.support(app, feat, env=wl)
        if r["supported"]:
            bad("纯 Wayland 无 portal 无工具时 %s/%s 不应报可用：%s" % (app, feat, r))
        elif not r.get("reason"):
            bad("%s/%s 不可用时缺少原因" % (app, feat))
    ok("纯 Wayland（无 portal、无工具）下 12 项 X11 专属能力全部诚实 False 并带原因")
    check(wc.support("Frost", "cgroup_freeze", env=wl)["supported"] is True,
          "Frost 进程冻结在 Wayland 下仍原生可用（与显示服务器无关）")
    check(wc.support("ThemeEngine", "gtk_theme", env=wl)["supported"] is True,
          "ThemeEngine 的 GTK 主题在 Wayland 下仍可用（仅窗口装饰降级）")

    # 伪造 portal + 工具：Wayland 下可按能力升级
    fb = os.path.join(TMP, "fakebin-portal")
    tools = os.path.join(TMP, "wayland-tools")
    os.makedirs(tools, exist_ok=True)
    write_exec(os.path.join(tools, "grim"), "#!/bin/sh\nexit 0\n")
    write_exec(os.path.join(tools, "wl-copy"), "#!/bin/sh\nexit 0\n")
    write_exec(os.path.join(tools, "wl-paste"), "#!/bin/sh\nexit 0\n")
    e = base_env(**WAYLAND_ENV)
    e.update({"PATH": fb + ":/usr/bin:/bin", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
              "AUGUS_WAYLAND_TOOL_PATH": fb + os.pathsep + tools, "AUGUS_WAYLAND_NO_CACHE": "1"})
    check(wc.support("RemoteDesk", "capture", env=e)["supported"] is True,
          "Wayland + portal ScreenCast → RemoteDesk 屏幕采集可用（portal 后端）")
    check(wc.support("RemoteDesk", "input", env=e)["supported"] is True,
          "Wayland + portal RemoteDesktop → RemoteDesk 键鼠注入可用")
    check(wc.support("RemoteDesk", "clipboard", env=e)["supported"] is True,
          "Wayland + wl-clipboard → 剪贴板同步可用")
    check(wc.support("QuickUse", "screenshot", env=e)["supported"] is True,
          "Wayland + grim → QuickUse 截图可用")
    r = wc.support("QuickUse", "window_op", env=e)
    check(r["supported"] is False and "wmctrl" in r["reason"],
          "Wayland 有 grim 但无 wmctrl/swaymsg → 窗口操作仍诚实不可用", r)
    check(wc.support("Island", "overlay", env=e)["supported"] is False,
          "即使 portal 可用，Wayland 下灵动岛叠层仍不可用（协议限制）")

    # 降级说明
    n = wc.degrade_notice("Island", "overlay", env=wl)
    check("Wayland" in n and "灵动岛" in n and wc.degrade_notice("Island", "overlay", env=x11) == "",
          "degrade_notice 在 Wayland 给出中文说明，X11 可用时为空串", n)


def test_remote_plan():
    empty_tools = os.path.join(TMP, "empty-tools")
    x11 = base_env(**X11_ENV)
    x11["AUGUS_WAYLAND_TOOL_PATH"] = empty_tools
    x11["AUGUS_WAYLAND_NO_CACHE"] = "1"
    plan = wc.remote_desk_plan(env=x11)
    check(plan["backend"] == "x11" and plan["session"] == "x11",
          "X11 下 RemoteDesk 推荐后端为 x11（x11grab / XTest）", plan)

    wl = base_env(**WAYLAND_ENV)
    wl["AUGUS_WAYLAND_TOOL_PATH"] = empty_tools
    wl["AUGUS_WAYLAND_NO_CACHE"] = "1"
    plan = wc.remote_desk_plan(env=wl)
    check(plan["backend"] == "none" and plan["session"] == "wayland" and plan["degrade"],
          "纯 Wayland 无 portal 时后端为 none 并给出降级说明", plan)

    fb = os.path.join(TMP, "fakebin-portal")
    e = base_env(**WAYLAND_ENV)
    e.update({"PATH": fb + ":/usr/bin:/bin", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
              "AUGUS_WAYLAND_TOOL_PATH": fb, "AUGUS_WAYLAND_NO_CACHE": "1"})
    plan = wc.remote_desk_plan(env=e)
    check(plan["backend"] == "portal" and plan["capture"]["supported"] and plan["input"]["supported"],
          "Wayland + portal 时 RemoteDesk 推荐后端为 portal（PipeWire）", plan)


# ------------------------------------------------------ 3. portal_backend 解析
def test_portal_backend():
    import portal_backend as pb
    raw = ("(objectpath '/org/freedesktop/portal/desktop/session/1_23/u1', "
           "{'session_handle': <'/org/freedesktop/portal/desktop/session/1_23/u1'>, "
           "'streams': <[uint32 0]>, 'width': <uint32 1920>})")
    check(pb.parse_objectpath(raw) == "/org/freedesktop/portal/desktop/session/1_23/u1",
          "parse_objectpath 提取 session 对象路径", pb.parse_objectpath(raw))
    d = pb.parse_dict("{'session_handle': <'/org/freedesktop/portal/desktop/session/1_23/u1'>, "
                      "'width': <uint32 1920>, 'ok': <true>}")
    check(d.get("session_handle") == "/org/freedesktop/portal/desktop/session/1_23/u1"
          and d.get("width") == 1920 and d.get("ok") is True,
          "parse_dict 解析真实 gdbus 风格 GVariant 字典（<...> 包装的字符串/数值/布尔）", d)
    streams = pb.parse_streams("({'streams': <[(uint32 42, {'size': <(uint32 1280, uint32 720)>, "
                               "'position': <(int32 0, int32 0)>, 'id': <'augus'>})]>})")
    check(len(streams) == 1 and streams[0]["node_id"] == 42 and streams[0]["width"] == 1280
          and streams[0]["height"] == 720 and streams[0]["position"] == [0, 0],
          "parse_streams 从真实 gdbus Start 回复提取 node_id / size / position", streams)
    # 旧形态（dict 文本）仍可解析
    legacy = pb.parse_streams("streams: [{'node_id': uint32 7, 'width': uint32 800, 'height': uint32 600}]")
    check(len(legacy) == 1 and legacy[0]["node_id"] == 7 and legacy[0]["width"] == 800,
          "parse_streams 兼容 dict 形态的流信息", legacy)
    check(pb.parse_dict("") == {} and pb.parse_streams("") == [] and pb.parse_objectpath("garbage") == "",
          "空/无效输入不抛异常，返回空值")
    check(isinstance(pb.PortalError("portal 不可用"), Exception) and "portal" in str(pb.PortalError("portal 不可用")),
          "PortalError 携带中文原因")


# -------------------------------------------------------------- 4. CLI 审计
def test_audit_cli():
    e = base_env(**WAYLAND_ENV)
    e["AUGUS_WAYLAND_NO_CACHE"] = "1"
    e["AUGUS_WAYLAND_TOOL_PATH"] = os.path.join(TMP, "empty-tools")
    r = run([AUDIT_CLI, "--json"], e)
    try:
        rep = json.loads(r.stdout)
    except Exception:
        rep = None
    check(r.returncode == 0 and isinstance(rep, dict) and rep.get("session") == "wayland"
          and isinstance(rep.get("matrix"), list) and isinstance(rep.get("static"), dict),
          "augus-wayland-audit --json 输出合法 JSON 审计报告", (r.stdout or r.stderr)[:300])
    if rep:
        rows = rep["matrix"]
        check(len(rows) == 14 and len({x["app"] for x in rows}) == 7
              and all({"app", "feature", "supported", "reason"} <= set(x) for x in rows),
              "审计矩阵含全部 7 应用 14 项能力且字段完整", len(rows))
        check(all(x["supported"] is False for x in rows
                  if x["app"] in ("Island", "Framegen") or x["feature"] == "window_hide"),
              "纯 Wayland 审计中 Island/Framegen/Frost 隐藏 全部标记不可用")

    r = run([AUDIT_CLI, "support", "--app", "QuickUse", "--json"], e)
    try:
        rows = json.loads(r.stdout)
    except Exception:
        rows = None
    check(r.returncode == 0 and isinstance(rows, list) and len(rows) == 3
          and {x["feature"] for x in rows} == {"hotkey", "window_op", "screenshot"},
          "augus-wayland-audit support --app QuickUse --json 返回 3 项能力", (r.stdout or r.stderr)[:200])

    r = run([AUDIT_CLI, "caps", "--json"], e)
    try:
        caps = json.loads(r.stdout)
    except Exception:
        caps = None
    check(r.returncode == 0 and caps and caps.get("session") == "wayland",
          "augus-wayland-audit caps --json 输出运行时能力", (r.stdout or r.stderr)[:200])

    r = run([AUDIT_CLI], e)
    check(r.returncode == 0 and "Wayland" in r.stdout and "RemoteDesk" in r.stdout,
          "augus-wayland-audit（人类可读）包含会话与矩阵信息", (r.stdout or r.stderr)[:200])

    r = run([AUDIT_CLI, "bogus"], e)
    check(r.returncode == 2, "非法子命令退出码 2", r.stdout + r.stderr)


# -------------------------------------------------------------- 5. 静态审计
def test_static_audit():
    rep = wc.static_audit(root=AIROOT)
    apps = {a["app"]: a for a in rep["apps"]}
    check(set(apps) == {"RemoteDesk", "QuickUse", "Framegen", "Frost", "Island", "Spotlight", "ThemeEngine"},
          "静态审计覆盖 7 个自研应用", list(apps))
    must = {
        "RemoteDesk": "usr/local/lib/augusos/remote_engine.py",
        "QuickUse": "usr/local/bin/augus-quickuse-helper",
        "Framegen": "usr/local/bin/augus-framegen",
        "Island": "usr/local/bin/augus-island",
        "Spotlight": "usr/local/bin/augus-spotlight",
        "ThemeEngine": "usr/local/bin/augus-theme-engine",
    }
    for app, rel in must.items():
        files = {f["file"]: f for f in apps[app]["files"]}
        f = files.get(rel) or {}
        if not f.get("exists"):
            bad("静态审计找不到 %s 的 %s" % (app, rel))
        elif not f.get("uses_wayland_compat"):
            bad("%s 的 %s 未接入 wayland_compat" % (app, rel))
    ok("RemoteDesk/QuickUse/Framegen/Island/Spotlight/ThemeEngine 主文件均已接入 wayland_compat")


# ------------------------------------------------- 6. 各应用真实降级行为
def test_island():
    e = base_env(**WAYLAND_ENV, PYTHONPATH=STUB)
    e["HOME"] = os.path.join(TMP, "home-island")
    os.makedirs(e["HOME"], exist_ok=True)
    r = run([sys.executable, os.path.join(BIN, "augus-island")], e)
    check(r.returncode == 1 and "Wayland" in r.stderr and "灵动岛" in r.stderr,
          "Wayland 下 augus-island 不创建窗口、退出码 1 并说明原因", (r.stdout + r.stderr)[-300:])


def test_framegen():
    st = os.path.join(TMP, "fg-state")
    conf = os.path.join(TMP, "fg.conf")
    e = base_env(**WAYLAND_ENV, AUGUS_FRAMEGEN_STATE=st, AUGUS_FRAMEGEN_CONF=conf)
    e["AUGUS_WAYLAND_NO_CACHE"] = "1"
    e["AUGUS_WAYLAND_TOOL_PATH"] = os.path.join(TMP, "empty-tools")
    r = run([os.path.join(BIN, "augus-framegen"), "status", "--json"], e)
    try:
        d = json.loads(r.stdout)
    except Exception:
        d = {}
    check(r.returncode == 0 and d.get("overlay", {}).get("supported") is False
          and "Wayland" in d.get("overlay", {}).get("notice", ""),
          "Wayland 下 augus-framegen status 标记叠层直通不可用并附说明", r.stdout[:300])
    r = run([os.path.join(BIN, "augus-framegen"), "status"], e)
    check("叠层直通" in r.stdout and "不可用" in r.stdout, "framegen 文本状态显示叠层不可用", r.stdout)
    r = run([os.path.join(BIN, "augus-framegen"), "on"], e)
    check(r.returncode == 0 and "Wayland" in r.stderr, "Wayland 下开启帧生成时 stderr 给出降级提示",
          r.stderr[-300:])

    # daemon：Wayland 下不得调用 xprop（即使 DISPLAY 存在），active.json 标记降级
    fakebin = os.path.join(TMP, "fakebin-xprop")
    marker = os.path.join(TMP, "xprop-called")
    write_exec(os.path.join(fakebin, "xprop"), "#!/bin/sh\necho called >> '%s'\nexit 0\n" % marker)
    e2 = base_env(**WAYLAND_ENV, AUGUS_FRAMEGEN_STATE=st, AUGUS_FRAMEGEN_CONF=conf, DISPLAY=":90")
    e2["PATH"] = fakebin + ":/usr/bin:/bin"
    e2["AUGUS_WAYLAND_NO_CACHE"] = "1"
    r = run([os.path.join(BIN, "augus-framegen-daemon"), "--once"], e2)
    active = {}
    try:
        active = json.load(open(os.path.join(st, "active.json"), encoding="utf-8"))
    except Exception:
        pass
    check(r.returncode == 0 and not os.path.exists(marker),
          "Wayland 下 framegen-daemon 不调用 xprop", (r.stdout + r.stderr)[-200:])
    check(active.get("overlay") is False and active.get("session") == "wayland"
          and active.get("interpolating") is False and active.get("degrade"),
          "Wayland 下 active.json 标记 overlay=false / session=wayland / 不插帧 / 附降级说明", active)

    # X11 对照：调用 xprop 且叠加层可用
    stx = os.path.join(TMP, "fg-state-x11")
    e3 = base_env(**X11_ENV, AUGUS_FRAMEGEN_STATE=stx, AUGUS_FRAMEGEN_CONF=conf)
    e3["PATH"] = fakebin + ":/usr/bin:/bin"
    e3["AUGUS_WAYLAND_NO_CACHE"] = "1"
    run([os.path.join(BIN, "augus-framegen"), "on"], e3)
    r = run([os.path.join(BIN, "augus-framegen-daemon"), "--once"], e3)
    active = {}
    try:
        active = json.load(open(os.path.join(stx, "active.json"), encoding="utf-8"))
    except Exception:
        pass
    check(active.get("overlay") is True and active.get("session") == "x11" and os.path.exists(marker),
          "X11 对照：framegen-daemon 正常调用 xprop 且 overlay=true", active)


def test_quickuse():
    e = base_env(**WAYLAND_ENV)
    e["AUGUS_WAYLAND_NO_CACHE"] = "1"
    e["AUGUS_WAYLAND_TOOL_PATH"] = os.path.join(TMP, "empty-tools")
    helper = os.path.join(BIN, "augus-quickuse-helper")
    r = run([helper, "show-desktop"], e)
    check(r.returncode == 1 and "Wayland" in r.stderr and "窗口操作" in r.stderr,
          "Wayland 无 wmctrl：quickuse-helper 窗口动作被拦截并说明原因", r.stderr[:300])
    r = run([helper, "screenshot-full"], e)
    check(r.returncode == 1 and "Wayland" in r.stderr and "截图" in r.stderr,
          "Wayland 无 grim/portal：截图动作被拦截并说明原因", r.stderr[:300])
    r = run([helper, "--list"], e)
    try:
        rows = json.loads(r.stdout)
    except Exception:
        rows = []
    by = {x["action"]: x for x in rows}
    check(by.get("show-desktop", {}).get("supported") is False
          and by.get("open-files", {}).get("supported") is None,
          "--list 标注受限动作 supported=false，无关动作不标注", by.get("show-desktop"))

    # X11：窗口操作不被拦截（缺少 wmctrl 时走原逻辑报“未安装 wmctrl”）
    ex = base_env(**X11_ENV)
    ex["AUGUS_WAYLAND_NO_CACHE"] = "1"
    r = run([helper, "show-desktop"], ex)
    check("Wayland" not in r.stderr, "X11 下 quickuse-helper 不触发 Wayland 拦截", r.stderr[:200])

    # CLI status 输出 Wayland 降级信息
    ec = base_env(**WAYLAND_ENV, AUGUS_LIB_DIR=LIB)
    ec["AUGUS_WAYLAND_NO_CACHE"] = "1"
    ec["AUGUS_WAYLAND_TOOL_PATH"] = os.path.join(TMP, "empty-tools")
    ec["HOME"] = os.path.join(TMP, "home-qu")
    os.makedirs(ec["HOME"], exist_ok=True)
    r = run([os.path.join(BIN, "augus-quickuse"), "status"], ec)
    check(r.returncode == 0 and "Wayland" in r.stdout and "⚠" in r.stdout,
          "augus-quickuse status 在 Wayland 下输出降级提示", r.stdout[-400:])
    r = run([os.path.join(BIN, "augus-quickuse"), "status", "--json"], ec)
    try:
        d = json.loads(r.stdout)
    except Exception:
        d = {}
    check(bool(d.get("wayland", {}).get("degraded")), "augus-quickuse status --json 含 wayland.degraded",
          str(d.get("wayland"))[:200])


SPOT_LOADER = r"""
import importlib.machinery, importlib.util, json, sys
p = sys.argv[1]
loader = importlib.machinery.SourceFileLoader("augus_spotlight_mod", p)
spec = importlib.util.spec_from_loader("augus_spotlight_mod", loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
print(json.dumps({"notes": m.wayland_notes(), "focus": m.window_focus_supported()}, ensure_ascii=False))
"""


def test_spotlight():
    p = os.path.join(BIN, "augus-spotlight")
    for label, env_over, want_focus, want_notes in (
            ("Wayland", WAYLAND_ENV, False, True),
            ("X11", X11_ENV, True, False)):
        e = base_env(PYTHONPATH=STUB, **env_over)
        e["AUGUS_WAYLAND_NO_CACHE"] = "1"
        e["AUGUS_WAYLAND_TOOL_PATH"] = os.path.join(TMP, "empty-tools")
        r = run([sys.executable, "-c", SPOT_LOADER, p], e)
        try:
            d = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            d = None
        if d is None:
            bad("spotlight 模块加载失败（%s）" % label, (r.stderr or r.stdout)[-400:])
            continue
        check(d["focus"] is want_focus and bool(d["notes"]) is want_notes,
              "%s 下 Spotlight window_focus=%s，降级说明=%s" % (label, want_focus, want_notes), d)
        if want_notes:
            check(all("Wayland" in n["notice"] for n in d["notes"]),
                  "Spotlight 降级说明含 Wayland 原因", d["notes"])


def test_theme_engine():
    te = os.path.join(BIN, "augus-theme-engine")
    for label, env_over, want_wm in (("Wayland", WAYLAND_ENV, False), ("X11", X11_ENV, True)):
        home = os.path.join(TMP, "home-te-" + label.lower())
        os.makedirs(home, exist_ok=True)
        fb = os.path.join(TMP, "fakebin-te-" + label.lower())
        log = os.path.join(TMP, "xfconf-%s.log" % label.lower())
        write_exec(os.path.join(fb, "xfconf-query"),
                   "#!/bin/sh\necho \"$*\" >> '%s'\nexit 0\n" % log)
        write_exec(os.path.join(fb, "notify-send"), "#!/bin/sh\nexit 0\n")
        e = base_env(**env_over)
        e.update({"HOME": home, "PATH": fb + ":/usr/bin:/bin", "DISPLAY": ":90",
                  "AUGUS_LIB_DIR": LIB, "AUGUS_WAYLAND_NO_CACHE": "1",
                  "AUGUS_WAYLAND_TOOL_PATH": os.path.join(TMP, "empty-tools")})
        r = run(["bash", te, "--set", "day"], e)
        calls = open(log, encoding="utf-8").read() if os.path.exists(log) else ""
        if label == "Wayland":
            check("-c xsettings" in calls,
                  "Wayland 下 theme-engine 仍写入 GTK 设置（xsettings 图标/主题）", calls[:300])
            check("-c xfwm4" not in calls,
                  "Wayland 下 theme-engine 跳过 xfwm4 窗口装饰写入", calls[:300])
            check("Wayland" in r.stderr and "窗口装饰" in r.stderr,
                  "Wayland 下 theme-engine 在 stderr 说明窗口装饰不生效", r.stderr[:300])
        else:
            check("-c xfwm4 -p /general/theme" in calls,
                  "X11 对照：theme-engine 正常写入 xfwm4 装饰", calls[:300])
            check(r.stderr.strip() == "", "X11 下 theme-engine 无降级输出", r.stderr[:200])


def main():
    for fn in (test_session, test_matrix, test_remote_plan, test_portal_backend,
               test_audit_cli, test_static_audit, test_island, test_framegen,
               test_quickuse, test_spotlight, test_theme_engine):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            bad("测试组 %s 抛异常：%s" % (fn.__name__, exc))
    print("\n通过 %d 项，失败 %d 项" % (PASSED, len(FAILED)))
    if FAILED:
        print("WAYLAND TESTS FAILED")
        return 1
    print("ALL WAYLAND TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
