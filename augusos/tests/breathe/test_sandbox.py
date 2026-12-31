#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Breathe 可审阅 diff 与沙箱试跑测试：临时 HOME/状态目录 + fake 系统命令，真实系统零改动。"""
import hashlib, importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
CLI = os.path.join(AIROOT, "usr/local/bin/augus-breathe")
GUI = os.path.join(AIROOT, "usr/local/bin/augus-breathe-gui")
DEFAULTS = os.path.join(AIROOT, "etc/augusos/breathe")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
sys.path.insert(0, LIB)

TMP = tempfile.mkdtemp(prefix="breathe-sandbox-test-")
HOME = os.path.join(TMP, "home"); FAKEBIN = os.path.join(TMP, "bin"); SYSCTL_DIR = os.path.join(TMP, "sysctl.d")
MODE_DIR = os.path.join(TMP, "mode"); CFG = os.path.join(TMP, "cfg"); STATE = os.path.join(TMP, "state")
LOG = os.path.join(TMP, "fake.log"); CMD_FILE = os.path.join(TMP, "destructive.txt")
WRITTEN = os.path.join(TMP, "written.txt")
for d in (HOME, FAKEBIN, SYSCTL_DIR, MODE_DIR, CFG, STATE, os.path.join(HOME, ".config/augusos")):
    os.makedirs(d, exist_ok=True)


def wfake(name, body):
    p = os.path.join(FAKEBIN, name); open(p, "w").write("#!/bin/sh\n" + body); os.chmod(p, 0o755)


wfake("systemctl", 'echo "systemctl $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("apt-get", 'echo "apt-get $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("sysctl", 'echo "sysctl $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("augus-mode", 'echo "augus-mode $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("augus-theme-engine", 'echo "theme $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("sync", 'echo "sync" >> "$FAKE_LOG"\nexit 0\n')
wfake("dpkg", 'echo "dpkg $*" >> "$FAKE_LOG"\nexit 1\n')

ENV = os.environ.copy()
for k in list(ENV):
    if k.startswith("AUGUS_") or k in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
        ENV.pop(k, None)
ENV.update({
    "HOME": HOME, "PATH": FAKEBIN + ":/usr/local/bin:/usr/bin:/bin",
    "AUGUS_BREATHE_CONFIG": CFG, "AUGUS_BREATHE_STATE": STATE, "AUGUS_BREATHE_DEFAULTS": DEFAULTS,
    "AUGUS_BREATHE_SYSCTL_DIR": SYSCTL_DIR, "AUGUS_BREATHE_ALLOW_ROOTS": TMP, "AUGUS_MODE_STATE": MODE_DIR,
    "AUGUS_BREATHE_TEST_ALLOW_NONROOT": "1", "FAKE_LOG": LOG,
    "AUGUS_AI_STATE": os.path.join(TMP, "ai.json"), "AUGUS_OPENCODE_CONFIG": os.path.join(TMP, "opencode.json"),
})
# GUI 子进程继承当前 os.environ；同步一份给 GTK stub 加载
for k in ("HOME", "PATH", "FAKE_LOG"):
    os.environ[k] = ENV[k]
for k in ("AUGUS_BREATHE_CONFIG", "AUGUS_BREATHE_STATE", "AUGUS_BREATHE_DEFAULTS", "AUGUS_BREATHE_SYSCTL_DIR",
          "AUGUS_BREATHE_ALLOW_ROOTS", "AUGUS_MODE_STATE", "AUGUS_BREATHE_TEST_ALLOW_NONROOT",
          "AUGUS_AI_STATE", "AUGUS_OPENCODE_CONFIG"):
    os.environ[k] = ENV[k]
os.environ["PYTHONPATH"] = STUB


def run(*args, check=None):
    r = subprocess.run([CLI] + list(args), env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if check is not None and r.returncode != check:
        raise AssertionError("CMD FAIL %r rc=%d\nOUT=%s\nERR=%s" % (args, r.returncode, r.stdout, r.stderr))
    return r


def jrun(*args, check=None):
    return json.loads(run(*args, check=check).stdout)


def sha(path):
    if not os.path.exists(path):
        return None
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def write_prop(p):
    os.makedirs(os.path.join(CFG, "proposals"), exist_ok=True)
    json.dump(p, open(os.path.join(CFG, "proposals", p["id"] + ".json"), "w"), ensure_ascii=False)


def base_prop(pid, actions, verify=None):
    return {"id": pid, "title": "diff/sandbox 测试", "summary": "", "user_request": "test", "source": "test",
            "mode_required": "root", "created_at": "2026-12-30 00:00:00", "status": "pending",
            "editable": True, "diagnosis": [], "expected_effect": "", "actions": actions,
            "verify": verify or [], "results": [], "verify_results": [], "snapshot_id": None}


THEME_FILE = os.path.join(HOME, ".config/augusos/theme-mode")
SYSCTL_FILE = os.path.join(SYSCTL_DIR, "99-augus-breathe.conf")
HISTORY = os.path.join(CFG, "history.jsonl")

try:
    open(os.path.join(MODE_DIR, "current"), "w").write("work\n")
    run("status", "--json", check=0)

    # 种子真实（隔离环境内）当前状态
    open(THEME_FILE, "w").write("light\n")
    open(SYSCTL_FILE, "w").write("# Augus Breathe 呼吸引擎（用户/提案可编辑；删除本文件可恢复系统默认）\nvm.swappiness = 60\n")
    open(WRITTEN, "w").write("old-content\n")

    actions = [
        {"type": "theme.set", "mode": "dark", "risk": "low", "reason": "切深色"},
        {"type": "sysctl.set", "values": {"vm.swappiness": "10", "net.core.somaxconn": "1024"}, "risk": "low", "reason": "调优"},
        {"type": "file.write", "path": WRITTEN, "content": "new-content\n", "risk": "medium"},
        {"type": "service.set", "unit": "bluetooth.service", "state": "disable", "risk": "medium"},
        {"type": "package.set", "name": "vim", "state": "install", "risk": "medium"},
        {"type": "command.run", "argv": ["touch", CMD_FILE], "timeout": 10, "risk": "destructive", "reason": "destructive"},
    ]
    verify = [
        {"type": "theme_mode", "mode": "dark"},
        {"type": "file_contains", "path": SYSCTL_FILE, "text": "vm.swappiness = 10"},
        {"type": "file_contains", "path": WRITTEN, "text": "new-content"},
    ]
    write_prop(base_prop("br-diff-sandbox", actions, verify))
    PID = "br-diff-sandbox"

    before = {p: sha(p) for p in (THEME_FILE, SYSCTL_FILE, WRITTEN, CMD_FILE)}
    before_history = sha(HISTORY)

    # 1) diff 只读审阅
    d = jrun("diff", PID, "--json", check=0)
    assert d["ok"] and d["reviewable"] is True and d["has_non_previewable"] is True
    assert d["proposal_status"] == "pending"
    diff = d["diff"]
    assert "--- a/" in diff and "+++ b/" in diff and "@@" in diff, diff
    # 真实 before 值 / 目标值出现在统一 diff 中
    assert "-light" in diff and "+dark" in diff
    assert "-vm.swappiness = 60" in diff and "+vm.swappiness = 10" in diff
    assert "+net.core.somaxconn = 1024" in diff
    assert "-old-content" in diff and "+new-content" in diff
    # 不可预演动作以注释列出拟执行命令，且标注不可预演
    assert "# 不可预演" in diff and "# 将执行: systemctl disable --now bluetooth.service" in diff
    assert "# 将执行: apt-get install -y vim" in diff
    assert "# 将执行: touch" in diff
    kinds = {a["kind"]: a for a in d["actions"]}
    assert kinds["theme.set"]["change_type"] == "update" and kinds["file.write"]["change_type"] == "update"
    assert kinds["service.set"]["previewable"] is False and kinds["command.run"]["previewable"] is False
    # diff 不改动真实系统：哈希不变、提案状态不变、历史不变
    after = {p: sha(p) for p in (THEME_FILE, SYSCTL_FILE, WRITTEN, CMD_FILE)}
    assert before == after, (before, after)
    assert sha(HISTORY) == before_history
    assert json.load(open(os.path.join(CFG, "proposals", PID + ".json")))["status"] == "pending"
    print("PASS: diff 生成真实 before/after 统一 diff，不可预演动作有标注；真实系统/提案状态/历史零变化")

    # 2) 沙箱试跑（默认清理）
    assert not os.path.exists(LOG) or open(LOG).read() == ""
    s = jrun("sandbox", PID, "--json", check=0)
    root = s["root"]
    assert s["modifies_system"] is False and s["proposal_id"] == PID
    results = {r["type"]: r for r in s["results"]}
    assert results["theme.set"]["executed"] is True and results["theme.set"]["ok"] is True
    assert results["sysctl.set"]["executed"] is True and results["sysctl.set"]["ok"] is True
    assert results["file.write"]["executed"] is True and results["file.write"]["ok"] is True
    assert results["service.set"]["executed"] is False and results["service.set"]["would_run"]
    assert results["package.set"]["executed"] is False and results["package.set"]["would_run"]
    assert results["command.run"]["executed"] is False and results["command.run"]["would_run"]
    # 隔离根内映射路径均位于隔离根之下（内容检查在保留模式下进行）
    sb_theme = results["theme.set"]["sandbox_path"]
    sb_sysctl = results["sysctl.set"]["sandbox_path"]
    sb_file = results["file.write"]["sandbox_path"]
    assert sb_theme.startswith(root) and sb_sysctl.startswith(root) and sb_file.startswith(root)
    # 沙箱校验结果：主题/文件内容在隔离根内通过
    vmap = {v["type"]: v for v in s["verify_results"]}
    assert vmap["theme_mode"]["ok"] is True and vmap["file_contains"]["ok"] is True
    # 系统二进制未被调用：fake 日志为空
    assert not os.path.exists(LOG) or open(LOG).read() == "", "沙箱不应调用真实系统命令"
    # 默认清理：隔离根已删除
    assert s["cleaned_up"] is True and s["kept"] is False
    assert not os.path.exists(root)
    # 真实系统哈希前后一致
    after = {p: sha(p) for p in (THEME_FILE, SYSCTL_FILE, WRITTEN, CMD_FILE)}
    assert before == after, (before, after)
    assert open(THEME_FILE).read() == "light\n"
    assert "vm.swappiness = 60" in open(SYSCTL_FILE).read()
    assert open(WRITTEN).read() == "old-content\n"
    assert sha(HISTORY) == before_history
    assert json.load(open(os.path.join(CFG, "proposals", PID + ".json")))["status"] == "pending"
    print("PASS: 沙箱在隔离根内真实写主题/sysctl/文件；命令类仅记录未执行；默认清理；真实系统字节级不变")

    # 3) KEEP 保留隔离根，检查隔离根内副本与内容
    env_keep = dict(ENV, AUGUS_BREATHE_SANDBOX_KEEP="1")
    r = subprocess.run([CLI, "sandbox", PID, "--json"], env=env_keep, stdout=subprocess.PIPE, text=True)
    sk = json.loads(r.stdout)
    assert sk["kept"] is True and sk["cleaned_up"] is False and os.path.isdir(sk["root"])
    kres = {x["type"]: x for x in sk["results"]}
    kt = kres["theme.set"]["sandbox_path"]; ks = kres["sysctl.set"]["sandbox_path"]; kf = kres["file.write"]["sandbox_path"]
    assert open(kt).read().strip() == "dark"
    ktxt = open(ks).read()
    assert "vm.swappiness = 10" in ktxt and "net.core.somaxconn = 1024" in ktxt
    assert "vm.swappiness = 60" not in ktxt
    assert open(kf).read() == "new-content\n"
    shutil.rmtree(sk["root"], ignore_errors=True)
    print("PASS: KEEP 保留隔离根；隔离根内主题/sysctl/文件副本内容正确（测试后手动清理）")

    # 4) 路径越界拒绝：符号链接逃逸与白名单外路径
    import breathe_engine as be
    sb_root = os.path.join(TMP, "sb-root")
    os.makedirs(os.path.join(sb_root, "etc"))
    os.symlink(TMP, os.path.join(sb_root, "etc", "evil"))
    try:
        be._sandbox_map(sb_root, "/etc/evil/x.txt")
        raise AssertionError("经符号链接越界的路径应被拒绝")
    except ValueError:
        pass
    os.symlink(TMP, os.path.join(TMP, "outside-link"))
    try:
        be._sandbox_copy_in(sb_root, os.path.join(TMP, "outside-link"))
        raise AssertionError("符号链接目标应被拒绝")
    except ValueError:
        pass
    # 白名单外路径在沙箱内如实报错，且不碰真实系统
    write_prop(base_prop("br-sandbox-escape", [
        {"type": "file.write", "path": "/etc/passwd", "content": "x", "risk": "low"}]))
    se = jrun("sandbox", "br-sandbox-escape", "--json", check=1)
    assert se["results"][0]["ok"] is False and "白名单" in se["results"][0]["detail"]
    print("PASS: 沙箱路径越界/符号链接/白名单外路径被拒绝，不写出隔离根")

    # 5) CLI 文本输出
    r = run("diff", PID, check=0)
    assert "--- a/" in r.stdout and "未修改" in r.stdout
    r = run("sandbox", PID, check=0)
    assert "未修改真实系统" in r.stdout and "拟执行（未执行）" in r.stdout
    print("PASS: CLI diff/sandbox 文本输出包含 diff 头、拟执行命令与未修改系统说明")

    # 6) GUI stub：按钮存在、可触发并显示结果与“未修改系统”
    sys.path.insert(0, STUB)
    loader = importlib.machinery.SourceFileLoader("breathe_gui_mod", GUI)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec); loader.exec_module(mod)
    win = mod.BreatheWindow(); win.show_all()
    cards = win.cards.get_children()
    assert len(cards) >= 1

    def walk_labels(widget, acc):
        for c in widget.get_children():
            if hasattr(c, "get_text"):
                try:
                    acc.append(c.get_text() or "")
                except Exception:
                    pass
            walk_labels(c, acc)

    target_card = None
    for c in cards:
        acc = []; walk_labels(c, acc)
        if PID in "\n".join(acc):
            target_card = c
            break
    assert target_card is not None

    def all_buttons(widget):
        out = []
        for c in widget.get_children():
            if hasattr(c, "get_label") and getattr(c, "get_label", None):
                out.append(c)
            out += all_buttons(c)
        return out

    btns = [b for b in all_buttons(target_card) if (b.get_label() or "")]
    diff_btn = next(b for b in btns if "查看差异" in b.get_label())
    sandbox_btn = next(b for b in btns if "沙箱试跑" in b.get_label())
    diff_btn.clicked()
    buf = win.result_view.get_buffer().get_text()
    assert "未修改系统" in buf and "vm.swappiness" in buf, buf
    assert win.result_label.get_text().startswith("📝")
    sandbox_btn.clicked()
    buf = win.result_view.get_buffer().get_text()
    assert "未被修改" in buf and "拟执行" in buf and "systemctl" in buf, buf
    assert win.result_label.get_text().startswith("🧪")
    # GUI 触发后真实系统仍未变
    assert open(THEME_FILE).read() == "light\n"
    print("PASS: GUI 查看差异/沙箱试跑按钮存在、可触发，结果区显示 diff/拟执行命令与未修改系统说明")

    print("\nALL BREATHE DIFF/SANDBOX TESTS PASSED")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
