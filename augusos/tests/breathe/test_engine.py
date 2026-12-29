#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus Breathe 引擎/CLI 隔离测试：假系统命令 + 临时 HOME，不修改真实系统。"""
import json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
CLI = os.path.join(AIROOT, "usr/local/bin/augus-breathe")
DEFAULTS = os.path.join(AIROOT, "etc/augusos/breathe")
TMP = tempfile.mkdtemp(prefix="breathe-engine-test-")
HOME = os.path.join(TMP, "home"); FAKEBIN = os.path.join(TMP, "bin"); SYSCTL_DIR = os.path.join(TMP, "sysctl.d")
MODE_DIR = os.path.join(TMP, "mode"); CFG = os.path.join(TMP, "breathe-cfg"); STATE = os.path.join(TMP, "breathe-state"); LOG = os.path.join(TMP, "fake.log")
for d in (HOME, FAKEBIN, SYSCTL_DIR, MODE_DIR, CFG, STATE, os.path.join(HOME, ".config/augusos")):
    os.makedirs(d, exist_ok=True)


def wfake(name, body):
    p = os.path.join(FAKEBIN, name); open(p, "w").write("#!/bin/sh\n" + body); os.chmod(p, 0o755)

wfake("sysctl", 'echo "sysctl $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("augus-theme-engine", 'echo "theme $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("sync", 'echo "sync" >> "$FAKE_LOG"\nexit 0\n')
wfake("augus-mode", 'if [ "$1" = "status" ]; then echo \'{"current":"work","power_profile":"performance","title":"Work","label":"Work"}\'; exit 0; fi\necho "augus-mode $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("systemctl", 'echo "systemctl $*" >> "$FAKE_LOG"\nif [ "$1" = "is-enabled" ]; then echo enabled; exit 0; fi\nif [ "$1" = "is-active" ]; then echo inactive; exit 3; fi\nexit 0\n')
wfake("apt-get", 'echo "apt-get $*" >> "$FAKE_LOG"\nexit 0\n')
wfake("dpkg", 'echo "dpkg $*" >> "$FAKE_LOG"\nexit 1\n')
wfake("augus-breathe-fake-noop", 'exit 0\n')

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


def run(*args, check=None):
    r = subprocess.run([CLI] + list(args), env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if check is not None and r.returncode != check:
        raise AssertionError("CMD FAIL %r rc=%d\nOUT=%s\nERR=%s" % (args, r.returncode, r.stdout, r.stderr))
    return r


def jrun(*args, check=None):
    return json.loads(run(*args, check=check).stdout)


def set_mode(m): open(os.path.join(MODE_DIR, "current"), "w").write(m + "\n")
def log_text(): return open(LOG).read() if os.path.exists(LOG) else ""
def clear_log(): open(LOG, "w").close()
def ok(msg): print("PASS:", msg)


def write_prop(p):
    os.makedirs(os.path.join(CFG, "proposals"), exist_ok=True)
    json.dump(p, open(os.path.join(CFG, "proposals", p["id"] + ".json"), "w"), ensure_ascii=False)


def base_prop(pid, actions, verify=None):
    return {"id": pid, "title": "test", "summary": "", "user_request": "test", "source": "test",
            "mode_required": "root", "created_at": "2026-12-29 00:00:00", "status": "pending",
            "editable": True, "diagnosis": [], "expected_effect": "", "actions": actions,
            "verify": verify or [], "results": [], "verify_results": [], "snapshot_id": None}


try:
    # 0 初始化
    set_mode("work")
    st = jrun("status", "--json", check=0)
    assert st["mode"] == "work" and st["can_modify"] is False
    for rel in ("config.json", "autonomy.json", "profile.json", "prompts/system.md", "rules.d/00-example.json", "rules.d/README.txt"):
        assert os.path.exists(os.path.join(CFG, rel)), rel
    cfg_path = os.path.join(CFG, "config.json")
    c = json.load(open(cfg_path)); c["keep_proposals"] = 12; json.dump(c, open(cfg_path, "w"))
    run("status", "--json", check=0)
    assert json.load(open(cfg_path))["keep_proposals"] == 12
    ok("默认配置初始化 & 不覆盖用户编辑")

    # 1 普通模式拦截
    r = jrun("request", "优化性能，游戏有点掉帧", "--planner", "heuristic", "--json", check=0)
    p = r["proposal"]; pid = p["id"]
    assert p["status"] == "pending" and any(a["type"] == "sysctl.set" for a in p["actions"])
    assert any(a["type"] == "mode.power" and a["profile"] == "performance" for a in p["actions"])
    r2 = run("apply", pid, "--json", check=2); d2 = json.loads(r2.stdout); assert d2.get("blocked") is True
    sf = os.path.join(SYSCTL_DIR, "99-augus-breathe.conf")
    assert not os.path.exists(sf) and json.load(open(os.path.join(CFG, "proposals", pid + ".json")))["status"] == "pending"
    ok("普通模式只生成提案、apply 被门禁拦截、系统零修改")

    # 2 Root apply
    set_mode("root"); clear_log()
    r = jrun("apply", pid, "--json", check=0); assert r["ok"] and r["status"] == "applied"
    txt = open(sf).read()
    for k, v in (("vm.swappiness", "10"), ("vm.vfs_cache_pressure", "50"), ("vm.dirty_ratio", "15"), ("vm.dirty_background_ratio", "5")):
        assert "%s = %s" % (k, v) in txt
    lt = log_text()
    assert "sysctl -w vm.swappiness=10" in lt and "augus-mode power performance" in lt
    assert os.path.exists(os.path.join(STATE, "snapshots", "snap-" + pid, "manifest.json"))
    ok("Root 模式 apply：sysctl 写文件并即时应用、模式切换、验证通过、生成快照")

    # 3 回滚
    r = jrun("rollback", pid, "--json", check=0); assert r["ok"] and not os.path.exists(sf)
    assert json.load(open(os.path.join(CFG, "proposals", pid + ".json")))["status"] == "rolled_back"
    ok("手动回滚恢复文件（删除新建 sysctl 文件）")

    # 4 主题 + 回滚
    set_mode("work"); tfile = os.path.join(HOME, ".config/augusos/theme-mode"); open(tfile, "w").write("light\n")
    r = jrun("request", "这个主题不好看", "--planner", "heuristic", "--json", check=0)
    tp = r["proposal"]; tid = tp["id"]
    assert tp["actions"][0]["type"] == "theme.set" and tp["actions"][0]["mode"] == "dark"
    set_mode("root"); clear_log()
    r = jrun("apply", tid, "--json", check=0)
    assert open(tfile).read().strip() == "dark" and "theme --set dark" in log_text()
    r = jrun("rollback", tid, "--json", check=0); assert open(tfile).read().strip() == "light"
    ok("theme.set 写模式文件并调用主题引擎；回滚恢复 light")

    # 4b 主题规范化：真实 theme-engine 把 dark 写成 night，验证兼容
    set_mode("root")
    write_prop(base_prop("br-theme-alias", [{"type": "theme.set", "mode": "dark", "risk": "low"}],
                         [{"type": "theme_mode", "mode": "dark"}]))
    # 直接写 night 模拟引擎规范化结果并用 verify_one 校验
    sys.path.insert(0, os.path.join(AIROOT, "usr/local/lib/augusos")); import breathe_engine as be
    assert be._theme_matches("dark", "night") and be._theme_matches("light", "day") and be._theme_matches("night", "dusk")
    assert not be._theme_matches("auto", "night")
    ok("theme_mode 验证兼容 theme-engine 的 day/night 阶段名")

    # 5 用户规则
    set_mode("work")
    rule_path = os.path.join(CFG, "rules.d/00-example.json")
    rule = json.load(open(rule_path)); rule["enabled"] = True; json.dump(rule, open(rule_path, "w"), ensure_ascii=False)
    r = jrun("request", "眼睛累", "--planner", "heuristic", "--json", check=0); rp = r["proposal"]
    assert any(a["type"] == "theme.set" and a["mode"] == "night" for a in rp["actions"])
    assert [v["type"] for v in rp["verify"] if v["type"] == "theme_mode"] == ["theme_mode"]
    assert [v["mode"] for v in rp["verify"] if v["type"] == "theme_mode"] == ["night"]
    set_mode("root"); r = jrun("apply", rp["id"], "--json", check=0); assert open(tfile).read().strip() == "night"
    ok("用户可编辑规则 rules.d 命中并追加动作；verify 只检查最终主题模式")

    # 6 验证失败自动回滚
    set_mode("root")
    wf = os.path.join(TMP, "written.txt")
    write_prop(base_prop("br-custom-verifyfail", [{"type": "file.write", "path": wf, "content": "hello\n", "risk": "low"}],
                         [{"type": "file_contains", "path": wf, "text": "NOT_THERE"}]))
    r = jrun("apply", "br-custom-verifyfail", "--json", check=1)
    assert r["status"] == "rolled_back" and r["rollback"]["ok"] is True and not os.path.exists(wf)
    ok("验证失败自动回滚新建文件，状态 rolled_back")

    # 7 路径白名单
    write_prop(base_prop("br-custom-escape", [{"type": "file.write", "path": os.path.join(TMP, "..", "escape.txt"), "content": "x", "risk": "low"}]))
    r = jrun("apply", "br-custom-escape", "--json", check=1); assert "不在可编辑白名单" in r["error"] or ".." in r["error"]
    write_prop(base_prop("br-custom-passwd", [{"type": "file.write", "path": "/etc/passwd", "content": "x", "risk": "low"}]))
    r = jrun("apply", "br-custom-passwd", "--json", check=1); assert "不在可编辑白名单" in r["error"]
    ok("file.write 路径白名单与路径逃逸拒绝")

    # 8 破坏性命令
    cmd_file = os.path.join(TMP, "destructive.txt")
    write_prop(base_prop("br-custom-cmd", [{"type": "command.run", "argv": ["touch", cmd_file], "undo_argv": ["rm", "-f", cmd_file], "timeout": 10, "risk": "destructive", "reason": "test"}],
                         [{"type": "command_exit_zero", "argv": ["test", "-f", cmd_file]}]))
    r = jrun("apply", "br-custom-cmd", "--json", check=1); assert "allow-destructive" in r["error"] and not os.path.exists(cmd_file)
    r = jrun("apply", "br-custom-cmd", "--allow-destructive", "--json", check=0); assert os.path.exists(cmd_file)
    r = jrun("rollback", "br-custom-cmd", "--json", check=0); assert not os.path.exists(cmd_file)
    ok("command.run 需显式 --allow-destructive，执行后可 undo_argv 回滚")

    # 9 配置锁定
    assert run("config", "set", "preferences.theme", "dark").returncode == 0
    assert run("config", "lock", "preferences.theme").returncode == 0
    r = run("config", "set", "preferences.theme", "light"); assert r.returncode == 2 and "已锁定" in r.stderr
    assert run("config", "unlock", "preferences.theme").returncode == 0
    assert run("config", "set", "preferences.theme", "light").returncode == 0
    r = run("config", "set", "require_root_mode", "false", "--file", "config"); assert r.returncode == 2 and "硬规则" in r.stderr
    ok("用户可编辑画像、字段锁定/解锁、Root 门禁配置不可关闭")

    # 10 reject/list/show/history/report/edit
    r = run("request", "清理磁盘", "--planner", "heuristic", "--json", check=0); p = json.loads(r.stdout)["proposal"]
    assert p["actions"][0]["type"] == "package.set" and p["actions"][0]["state"] == "clean"
    assert run("reject", p["id"], "--json", check=0).returncode == 0
    assert json.load(open(os.path.join(CFG, "proposals", p["id"] + ".json")))["status"] == "rejected"
    assert isinstance(json.loads(run("list", "--json", check=0).stdout), list)
    run("show", p["id"], "--json", check=0); run("history", "--json", check=0); run("report", "--json", check=0)
    assert json.loads(run("edit", p["id"], "--json", check=0).stdout)["path"].endswith(p["id"] + ".json")
    ok("reject/list/show/history/report/edit 子命令")

    # 11 启发式
    for text, expect in [("电脑很耗电", "mode.power"), ("内存占用太高", "memory.drop_caches"), ("网速很慢", "sysctl.set"), ("开机太慢", "service.set")]:
        pp = json.loads(run("request", text, "--planner", "heuristic", "--json", check=0).stdout)["proposal"]
        assert any(a["type"] == expect for a in pp["actions"]), (text, pp["actions"])
    ok("耗电/内存/网络/开机 中文启发式意图")

    # 12 AI 未配置回退
    json.dump({"enabled": False}, open(os.path.join(TMP, "ai.json"), "w"))
    pp = json.loads(run("request", "优化性能", "--planner", "auto", "--json", check=0).stdout)["proposal"]
    assert pp["source"] == "heuristic"
    ok("AI 后端未启用时 planner=auto 回退 heuristic")

    # 13 needs_info 且编辑补动作后可 apply
    r = run("request", "今天天气不错", "--planner", "heuristic", "--json", check=0); pp = json.loads(r.stdout)["proposal"]
    assert pp["status"] == "needs_info" and pp["actions"] == []
    pp["actions"] = [{"type": "theme.set", "mode": "dark", "risk": "low"}]; pp["verify"] = [{"type": "theme_mode", "mode": "dark"}]
    json.dump(pp, open(os.path.join(CFG, "proposals", pp["id"] + ".json"), "w"), ensure_ascii=False)
    set_mode("root"); r = jrun("apply", pp["id"], "--json", check=0); assert r["ok"]
    ok("无匹配意图生成 needs_info；用户编辑补动作后可 apply")

    # 14 service/package/mode.power
    set_mode("root")
    write_prop(base_prop("br-custom-svc", [
        {"type": "service.set", "unit": "bluetooth.service", "state": "disable", "risk": "medium"},
        {"type": "package.set", "name": "vim", "state": "install", "risk": "medium"},
        {"type": "package.set", "name": "apt", "state": "clean", "risk": "low"},
        {"type": "mode.power", "profile": "powersave", "risk": "low"}]))
    clear_log(); r = jrun("apply", "br-custom-svc", "--json", check=0); lt = log_text()
    assert "systemctl disable --now bluetooth.service" in lt and "apt-get install -y vim" in lt and "apt-get clean" in lt and "augus-mode power powersave" in lt
    man = json.load(open(os.path.join(STATE, "snapshots", "snap-br-custom-svc", "manifest.json")))
    assert any(e["kind"] == "package" and e["name"] == "vim" and e["action"] == "install" and e["prior_installed"] is False for e in man["entries"])
    clear_log(); r = jrun("rollback", "br-custom-svc", "--json", check=0); assert "apt-get remove -y vim" in log_text()
    ok("service.set / package.set / mode.power 执行与快照回滚")

    # 15 memory 无 swap 说明
    ctx = {"mode": "work", "theme": "dark", "mem_total": 8 * 1024**3, "mem_avail": 2 * 1024**3, "mem_avail_pct": 25.0,
           "swap_total": 0, "swap_used": 0, "load1": 0.1, "cores": 4, "disk_total": 100 * 1024**3, "disk_used": 50 * 1024**3,
           "disk_pct": 50.0, "sysctl_file": sf, "sysctl_values": {}}
    pl = be.plan_heuristic("内存占用太高", ctx)
    assert any(a["type"] == "memory.drop_caches" for a in pl["actions"])
    assert all(a["type"] != "sysctl.set" for a in pl["actions"])
    assert any("未配置 swap" in d for d in pl["diagnosis"])
    ok("无 swap 时内存诊断如实说明，不生成 swappiness")
    print("\nALL BREATHE ENGINE/CLI TESTS PASSED")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
