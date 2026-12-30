#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Breathe GUI 无头 GTK stub 冒烟测试（不渲染真实界面）。"""
import importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
sys.path.insert(0, STUB)
GUI = os.path.join(AIROOT, "usr/local/bin/augus-breathe-gui")
CLI = os.path.join(AIROOT, "usr/local/bin/augus-breathe")
DEFAULTS = os.path.join(AIROOT, "etc/augusos/breathe")
TMP = tempfile.mkdtemp(prefix="breathe-gui-test-")
HOME = os.path.join(TMP, "home"); FAKEBIN = os.path.join(TMP, "bin"); SYSCTL_DIR = os.path.join(TMP, "sysctl.d")
MODE_DIR = os.path.join(TMP, "mode"); CFG = os.path.join(TMP, "cfg"); STATE = os.path.join(TMP, "state"); LOG = os.path.join(TMP, "log")
for d in (HOME, FAKEBIN, SYSCTL_DIR, MODE_DIR, os.path.join(HOME, ".config/augusos")): os.makedirs(d, exist_ok=True)


def wfake(name, body):
    p = os.path.join(FAKEBIN, name); open(p, "w").write("#!/bin/sh\n" + body); os.chmod(p, 0o755)

wfake("sysctl", 'echo "sysctl $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("augus-theme-engine", 'echo "theme $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("augus-mode", 'if [ "$1" = "status" ]; then echo \'{"current":"work","power_profile":"performance"}\'; exit 0; fi\necho "augus-mode $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("sync", 'exit 0\n')

for k in list(os.environ):
    if k.startswith("AUGUS_") or k in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS"): os.environ.pop(k, None)
os.environ.update({
    "HOME": HOME, "PYTHONPATH": STUB, "PATH": FAKEBIN + ":/usr/local/bin:/usr/bin:/bin",
    "AUGUS_BREATHE_CONFIG": CFG, "AUGUS_BREATHE_STATE": STATE, "AUGUS_BREATHE_DEFAULTS": DEFAULTS,
    "AUGUS_BREATHE_SYSCTL_DIR": SYSCTL_DIR, "AUGUS_BREATHE_ALLOW_ROOTS": TMP, "AUGUS_MODE_STATE": MODE_DIR,
    "AUGUS_BREATHE_TEST_ALLOW_NONROOT": "1", "FAKE_LOG": LOG,
    "AUGUS_AI_STATE": os.path.join(TMP, "ai.json"), "AUGUS_OPENCODE_CONFIG": os.path.join(TMP, "opencode.json"),
})


def set_mode(m): open(os.path.join(MODE_DIR, "current"), "w").write(m + "\n")


def cli(*args):
    return subprocess.check_output([CLI] + list(args), env=os.environ, text=True)


try:
    set_mode("work")
    loader = importlib.machinery.SourceFileLoader("breathe_gui_mod", GUI)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec); loader.exec_module(mod)
    win = mod.BreatheWindow(); win.show_all()
    assert "Root" in win.gate_label.get_text() or "只读" in win.gate_label.get_text()
    assert len(win.cards.get_children()) == 1
    print("PASS: BreatheWindow 初始化/门禁横幅/空列表")

    win.entry.set_text("优化性能，游戏有点掉帧"); win.on_analyze(False)
    assert "已生成提案" in win.msg.get_text(), win.msg.get_text()
    items = json.loads(cli("list", "--json")); assert len(items) == 1 and items[0]["status"] == "pending"
    pid = items[0]["id"]
    card = win.cards.get_children()[0]
    assert len(card.get_children()) >= 4
    print("PASS: GUI 诊断生成提案并渲染卡片")

    win.on_apply(pid)
    assert ("未应用" in win.msg.get_text() or "Root" in win.msg.get_text()), win.msg.get_text()
    assert not os.path.exists(os.path.join(SYSCTL_DIR, "99-augus-breathe.conf"))
    print("PASS: 普通模式下 GUI 点应用被拦截，系统零修改")

    set_mode("root"); win.refresh()
    assert "Root 模式" in win.gate_label.get_text() and "测试" in win.gate_label.get_text(), win.gate_label.get_text()
    win.on_apply(pid)
    assert "已执行并通过验证" in win.msg.get_text(), win.msg.get_text()
    assert os.path.exists(os.path.join(SYSCTL_DIR, "99-augus-breathe.conf"))
    print("PASS: Root 模式下 GUI 点应用成功")

    win.on_rollback(pid)
    assert "已回滚" in win.msg.get_text(), win.msg.get_text()
    assert not os.path.exists(os.path.join(SYSCTL_DIR, "99-augus-breathe.conf"))
    print("PASS: GUI 回滚成功恢复")

    win.entry.set_text("清理磁盘"); win.on_analyze(False)
    items = json.loads(cli("list", "--json")); pending = [x for x in items if x["status"] == "pending"]; assert len(pending) == 1, items; pid2 = pending[0]["id"]
    win.on_reject(pid2); assert "已拒绝" in win.msg.get_text(), win.msg.get_text()
    print("PASS: GUI 拒绝提案")

    win.open_config(); assert "用户可编辑目录" in win.msg.get_text()
    print("\nALL BREATHE GUI TESTS PASSED")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
