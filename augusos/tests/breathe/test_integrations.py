#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Breathe 与 Settings/Hub/Welcome/Spotlight/Lingo/Setup/desktop/dock/CLI 集成测试（GTK stub）。"""
import importlib.machinery, importlib.util, json, os, shutil, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub")); sys.path.insert(0, STUB)
BIN = os.path.join(AIROOT, "usr/local/bin")
TMP = tempfile.mkdtemp(prefix="breathe-integ-test-"); HOME = os.path.join(TMP, "home")
os.makedirs(os.path.join(HOME, ".config/augusos"), exist_ok=True)
for k in list(os.environ):
    if k.startswith("AUGUS_") or k in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"): os.environ.pop(k, None)
os.environ.update({
    "HOME": HOME, "PATH": BIN + ":/usr/local/bin:/usr/bin:/bin", "PYTHONPATH": STUB,
    "XDG_CONFIG_HOME": os.path.join(HOME, ".config"), "XDG_STATE_HOME": os.path.join(HOME, ".local/state"),
    "XDG_RUNTIME_DIR": os.path.join(TMP, "run"), "AUGUS_REMOTE_STATE": os.path.join(TMP, "remote-state"),
    "AUGUS_REMOTE_POLICY": os.path.join(AIROOT, "etc/augusos/remote.conf"),
    "AUGUS_BREATHE_CONFIG": os.path.join(TMP, "bcfg"), "AUGUS_BREATHE_STATE": os.path.join(TMP, "bstate"),
    "AUGUS_BREATHE_DEFAULTS": os.path.join(AIROOT, "etc/augusos/breathe"),
    "AUGUS_BREATHE_SYSCTL_DIR": os.path.join(TMP, "sysctl.d"), "AUGUS_MODE_STATE": os.path.join(TMP, "mode"),
    "AUGUS_LINGO_STATE": os.path.join(TMP, "lingo"), "AUGUS_AI_STATE": os.path.join(TMP, "ai.json"),
    "AUGUS_OPENCODE_CONFIG": os.path.join(TMP, "opencode.json"), "AUGUS_SHIFT_STATE": os.path.join(TMP, "shift"),
    "AUGUS_FROST_STATE": os.path.join(TMP, "frost"), "AUGUS_REGION_STATE": os.path.join(TMP, "region"),
    "AUGUS_FRAMEGEN_STATE": os.path.join(TMP, "framegen"),
    "AUGUS_AUTOUPDATE_CONFIG": os.path.join(AIROOT, "etc/augusos/autoupdate.conf"),
    "AUGUS_AUTOUPDATE_STATE_DIR": os.path.join(TMP, "au-state"),
    "AUGUS_AUTOUPDATE_LOG": os.path.join(TMP, "au.log"),
    "AUGUS_AUTOUPDATE_RUN_DIR": os.path.join(TMP, "au-run"),
    "AUGUS_AUTOUPDATE_DRM_DIR": os.path.join(TMP, "au-drm"),
    "AUGUS_AUTOUPDATE_CPUINFO": os.path.join(TMP, "au-cpuinfo"),
    "AUGUS_AUTOUPDATE_BOOT_DIR": os.path.join(TMP, "au-boot"),
    "AUGUS_AUTOUPDATE_UNAME": "6.8.0-40-generic",
    "AUGUS_AUTOUPDATE_CMDLINE": os.path.join(TMP, "au-cmdline"),
    "AUGUS_AUTOUPDATE_ALLOW_NONROOT": "1",
    "AUGUS_AUTOUPDATE_SKIP_NETWORK_CHECK": "1",
})
os.makedirs(os.path.join(TMP, "mode"), exist_ok=True); open(os.path.join(TMP, "mode", "current"), "w").write("work\n")
os.makedirs(os.path.join(TMP, "run"), mode=0o700, exist_ok=True)


def load(modname, path):
    loader = importlib.machinery.SourceFileLoader(modname, path)
    spec = importlib.util.spec_from_loader(modname, loader)
    mod = importlib.util.module_from_spec(spec); loader.exec_module(mod); return mod


def walk(w, labels):
    for c in w.get_children():
        for m in ("get_label", "get_text"):
            if hasattr(c, m):
                try: labels.append(getattr(c, m)())
                except Exception: pass
        walk(c, labels)


try:
    # Settings 12 sections
    sm = load("augus_settings_mod", os.path.join(BIN, "augus-settings")); win = sm.SettingsWindow(); win.show_all()
    sections = win.content.get_children(); titles = []
    for card in sections:
        labs = [c.get_text() for c in card.get_children() if hasattr(c, "get_text")]
        if labs: titles.append(labs[0])
    assert len(sections) == 12, (len(sections), titles)
    assert any("Augus Breathe" in t for t in titles), titles
    assert any("RemoteDesk" in t for t in titles), titles
    assert any("自动更新" in t for t in titles), titles
    assert "Augus Breathe" in win.breathe_label.get_text() or "状态读取失败" in win.breathe_label.get_text()
    assert "RemoteDesk" in win.remote_label.get_text()
    assert "Augus AutoUpdate" in win.autoupdate_label.get_text() or "自动更新" in win.autoupdate_label.get_text(), win.autoupdate_label.get_text()
    print("PASS: Settings 12 sections including Breathe + RemoteDesk + AutoUpdate; label =", win.remote_label.get_text().splitlines()[0])

    # Hub
    hm = load("augus_hub_mod", os.path.join(BIN, "augus-hub")); hw = hm.HubWindow(); hw.show_all()
    labels = []; walk(hw, labels)
    assert "🧬 自适应" in labels
    assert "📱 远程桌面" in labels
    assert "🔄 自动更新" in labels
    assert any("Breathe" in str(x) for x in labels)
    assert any("自动更新" in str(x) for x in labels)
    print("PASS: Hub has Breathe + RemoteDesk + AutoUpdate app buttons and subtitle")

    # Welcome 14 cards
    wm = load("augus_welcome_mod", os.path.join(BIN, "augusos-welcome")); ww = wm.WelcomeWindow(); ww.show_all()
    grids = []
    def find_grid(w):
        for c in w.get_children():
            if type(c).__name__ == "Grid": grids.append(c)
            find_grid(c)
    find_grid(ww)
    assert grids and len(grids[0].get_children()) == 14, [len(g.get_children()) for g in grids]
    print("PASS: Welcome has 14 cards (incl. Breathe + RemoteDesk)")

    # Spotlight
    sp = load("augus_spot_mod", os.path.join(BIN, "augus-spotlight"))
    assert any("Breathe" in str(a[1]) or "呼吸" in str(a[0]) for a in sp.SYSTEM_ACTIONS)
    assert any("RemoteDesk" in str(a[1]) for a in sp.SYSTEM_ACTIONS)
    assert any("autoupdate" in str(a[1]) or "自动更新" in str(a[0]) for a in sp.SYSTEM_ACTIONS)
    print("PASS: Spotlight has Breathe + RemoteDesk + AutoUpdate actions")

    # Lingo engine parse + execute breathe.request
    lm = load("lingo_mod", os.path.join(AIROOT, "usr/local/lib/augusos/lingo_engine.py"))
    r = lm.preview("让系统呼吸：优化性能")
    assert r.get("ok") and r["plan"]["actions"][0]["kind"] == "breathe.request" and "优化性能" in r["plan"]["actions"][0]["title"]
    ex = lm.execute(r["plan"]["plan_id"]); assert ex["ok"], ex
    msg = ex["results"][0]["message"]; assert "已生成 Breathe 提案" in msg and "pending" in msg, msg
    assert ex["undo_available"] is False
    props = os.listdir(os.path.join(TMP, "bcfg", "proposals"))
    assert len(props) == 1
    pp = json.load(open(os.path.join(TMP, "bcfg", "proposals", props[0]), encoding="utf-8"))
    assert pp["status"] == "pending" and any(a["type"] == "sysctl.set" for a in pp["actions"])
    assert not os.path.exists(os.path.join(TMP, "sysctl.d", "99-augus-breathe.conf"))
    r2 = lm.preview("打开呼吸引擎")
    assert r2.get("ok") and r2["plan"]["actions"][0]["kind"] == "app.launch" and "breathe" in r2["plan"]["actions"][0]["app_cmd"]
    r3 = lm.preview("切换深色主题"); assert r3.get("ok") and r3["plan"]["actions"][0]["kind"] == "theme.set"
    assert "Breathe" in lm.help_text()
    r4 = lm.preview("打开远程桌面")
    assert r4.get("ok") and r4["plan"]["actions"][0]["kind"] == "app.launch" and "remote" in r4["plan"]["actions"][0]["app_cmd"]
    assert "RemoteDesk" in lm.help_text()
    r5 = lm.preview("打开自动更新")
    assert r5.get("ok") and r5["plan"]["actions"][0]["kind"] == "app.launch" and "autoupdate" in r5["plan"]["actions"][0]["app_cmd"]
    assert "自动更新" in lm.help_text()
    print("PASS: Lingo parses Breathe request + RemoteDesk/AutoUpdate app aliases; execute generates pending proposal only; legacy theme parse intact")

    # Setup builtin groups
    su = load("augus_setup_mod", os.path.join(BIN, "augus-setup"))
    assert len(su.BUILTIN_GROUPS) == 12 and any("呼吸引擎" in g[0] for g in su.BUILTIN_GROUPS) and any("RemoteDesk" in g[0] for g in su.BUILTIN_GROUPS) and any("自动更新" in g[0] for g in su.BUILTIN_GROUPS), [g[0] for g in su.BUILTIN_GROUPS]
    print("PASS: Setup builtin groups = 12 incl. Breathe + RemoteDesk + AutoUpdate")

    # desktop/dock
    desk = sorted(f for f in os.listdir(os.path.join(AIROOT, "usr/share/applications")) if f.startswith("augusos-") and f.endswith(".desktop"))
    dock = sorted(os.listdir(os.path.join(AIROOT, "etc/skel/.config/plank/dock1/launchers")))
    assert "augusos-breathe.desktop" in desk and "augusos-remotedesk.desktop" in desk and len(desk) == 17, len(desk)
    assert "20-breathe.dockitem" in dock and "21-remotedesk.dockitem" in dock and len(dock) == 22, len(dock)
    bdesk = open(os.path.join(AIROOT, "usr/share/applications/augusos-breathe.desktop")).read()
    assert "AugusOS-Breathe" in bdesk and "/usr/local/bin/augus-breathe-gui" in bdesk
    bdock = open(os.path.join(AIROOT, "etc/skel/.config/plank/dock1/launchers/20-breathe.dockitem")).read()
    assert "/usr/local/bin/augus-breathe-gui" in bdock
    rdesk = open(os.path.join(AIROOT, "usr/share/applications/augusos-remotedesk.desktop")).read()
    assert "AugusOS-RemoteDesk" in rdesk and "/usr/local/bin/augus-remote-gui" in rdesk
    rdock = open(os.path.join(AIROOT, "etc/skel/.config/plank/dock1/launchers/21-remotedesk.dockitem")).read()
    assert "/usr/local/bin/augus-remote-gui" in rdock
    print("PASS: 17 desktop entries & 22 dock launchers incl. Breathe + RemoteDesk")

    # augus CLI
    am = open(os.path.join(BIN, "augus")).read()
    assert "augus breathe" in am and "cmd_breathe" in am and "breathe|呼吸|自适应" in am
    assert "augus remote" in am and "cmd_remote" in am and "remote|remotedesk|remote-desk|远程桌面" in am
    assert "augus autoupdate" in am and "cmd_autoupdate" in am and "autoupdate|auto-update|auto_update|自动更新" in am
    print("PASS: augus command center includes breathe + remote + autoupdate")

    print("\nALL INTEGRATION TESTS PASSED")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
