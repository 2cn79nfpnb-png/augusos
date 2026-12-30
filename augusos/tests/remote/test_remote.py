#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus RemoteDesk 深度整合测试（CLI / 策略 / 防火墙 / GTK stub / Xvfb 真服务 E2E）。"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
BIN = os.path.join(AIROOT, "usr/local/bin")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
POLICY = os.path.join(AIROOT, "etc/augusos/remote.conf")
sys.path.insert(0, LIB)

TMP = tempfile.mkdtemp(prefix="rd-integ-")
os.makedirs(os.path.join(TMP, "run"), mode=0o700, exist_ok=True)
Xvfb = None
SERVERS = []


def base_env(home, mode="work", display="", extra=None):
    os.makedirs(home, exist_ok=True)
    cfg = os.path.join(home, ".config")
    state = os.path.join(home, ".local/state")
    os.makedirs(cfg, exist_ok=True)
    os.makedirs(state, exist_ok=True)
    mode_dir = os.path.join(home, "mode")
    os.makedirs(mode_dir, exist_ok=True)
    with open(os.path.join(mode_dir, "current"), "w", encoding="utf-8") as f:
        f.write(mode + "\n")
    e = {k: v for k, v in os.environ.items()
         if not k.startswith("AUGUS_") and k not in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_CONFIG_HOME",
                                                     "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "REMOTEDESK_CONFIG")}
    e.update({
        "HOME": home, "XDG_CONFIG_HOME": cfg, "XDG_STATE_HOME": state,
        "XDG_RUNTIME_DIR": os.path.join(TMP, "run"),
        "PATH": BIN + ":/usr/local/bin:/usr/bin:/bin",
        "AUGUS_REMOTE_STATE": os.path.join(home, "remote-state"),
        "AUGUS_MODE_STATE": mode_dir,
        "AUGUS_REMOTE_POLICY": POLICY,
        "AUGUS_REMOTEDESK_LIB": os.path.join(LIB, "remotedesk"),
        "PYTHONUTF8": "1",
        "LC_ALL": "C.UTF-8",
    })
    if display:
        e["DISPLAY"] = display
    if extra:
        e.update(extra)
    return e


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def prewrite_config(env, port, password="TestPass1234"):
    cfg_dir = os.path.join(env["XDG_CONFIG_HOME"], "remotedesk")
    os.makedirs(cfg_dir, exist_ok=True)
    data = {
        "port": port, "bind": "::", "password": password, "secret": "ab" * 24,
        "max_fps": 0, "idle_stop_sec": 8.0, "draw_mouse": True, "capture_cmd": None,
        "web_dir": None, "allow_input": True, "tls_cert": "", "tls_key": "",
    }
    p = os.path.join(cfg_dir, "config.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(p, 0o600)
    return p


def cli(env, *args, timeout=90):
    cp = subprocess.run([sys.executable, os.path.join(BIN, "augus-remote")] + list(args),
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                        errors="replace", timeout=timeout)
    return cp.returncode, cp.stdout


def status(env):
    rc, out = cli(env, "status", "--json")
    assert rc == 0, out
    return json.loads(out)


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_fake_ufw(home, state="active"):
    bdir = os.path.join(home, "fakebin")
    os.makedirs(bdir, exist_ok=True)
    path = os.path.join(bdir, "ufw")
    script = r'''#!/usr/bin/env bash
state="${FAKE_UFW_STATE:?}"
touch "$state"
if [ "$1" = status ]; then
  st=$(cat "$state"); echo "Status: $st"
  if [ "$st" = active ]; then cat "$state.rules" 2>/dev/null || true; fi
  exit 0
fi
if [ "$1" = allow ]; then
  echo "Rule added"; echo "$2 ALLOW Augus RemoteDesk" >> "$state.rules"; echo active > "$state"; exit 0
fi
if [ "$1" = delete ]; then
  echo "Rule deleted"; grep -v "^$3 " "$state.rules" > "$state.rules.tmp" 2>/dev/null || true
  mv "$state.rules.tmp" "$state.rules" 2>/dev/null || true; exit 0
fi
exit 0
'''
    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(path, 0o755)
    st = os.path.join(home, "fakeufw.state")
    with open(st, "w", encoding="utf-8") as f:
        f.write(state)
    open(st + ".rules", "w").close()
    return path, st


def walk(w, labels):
    for c in w.get_children():
        for m in ("get_label", "get_text"):
            if hasattr(c, m):
                try:
                    v = getattr(c, m)()
                    if isinstance(v, str):
                        labels.append(v)
                except Exception:
                    pass
        walk(c, labels)


def static_checks():
    for rel in ("usr/local/bin/remotedesk", "usr/local/bin/augus-remote", "usr/local/bin/augus-remote-gui",
                "usr/local/lib/augusos/remote_engine.py",
                "usr/local/lib/augusos/remotedesk/remotedesk_server.py",
                "usr/local/lib/augusos/remotedesk/remotedesk",
                "usr/local/lib/augusos/remotedesk/web/index.html",
                "usr/local/lib/augusos/remotedesk/LICENSE",
                "etc/augusos/remote.conf",
                "usr/share/applications/augusos-remotedesk.desktop",
                "etc/skel/.config/plank/dock1/launchers/21-remotedesk.dockitem"):
        p = os.path.join(AIROOT, rel)
        assert os.path.isfile(p), "missing %s" % rel
    for rel in ("usr/local/bin/remotedesk", "usr/local/bin/augus-remote", "usr/local/bin/augus-remote-gui"):
        assert os.access(os.path.join(AIROOT, rel), os.X_OK), "not executable: " + rel
    pol = open(POLICY, encoding="utf-8").read()
    assert "auto_tls=true" in pol and "auto_firewall=true" in pol and "port=8765" in pol
    pk = open(os.path.join(AIROOT, "..", "packages.jammy"), encoding="utf-8").read()
    for dep in ("python3-xlib", "xclip", "openssl", "qrencode", "iproute2"):
        assert dep in pk, "packages.jammy missing " + dep
    desk = open(os.path.join(AIROOT, "usr/share/applications/augusos-remotedesk.desktop"), encoding="utf-8").read()
    assert "AugusOS-RemoteDesk" in desk and "/usr/local/bin/augus-remote-gui" in desk
    key = open(os.path.join(AIROOT, "etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-keyboard-shortcuts.xml"), encoding="utf-8").read()
    assert "&lt;Super&gt;&lt;Shift&gt;r" in key and "/usr/local/bin/augus-remote-gui" in key
    km = open(os.path.join(LIB, "keymap_engine.py"), encoding="utf-8").read()
    assert '"action": "remote"' in km
    helper = open(os.path.join(BIN, "augus-quickuse-helper"), encoding="utf-8").read()
    assert '"remote": "打开 Augus RemoteDesk 远程桌面"' in helper and "augus-remote-gui" in helper
    lingo = open(os.path.join(LIB, "lingo_engine.py"), encoding="utf-8").read()
    assert "Augus RemoteDesk 远程桌面" in lingo and "打开远程桌面" in lingo
    print("PASS: 静态整合（运行时文件/可执行位/策略/依赖包/桌面入口/Dock/快捷键/QuickUse/Lingo）")


def test_status_and_policy():
    home = os.path.join(TMP, "h1")
    env = base_env(home)
    port = free_port()
    cfgp = prewrite_config(env, port)
    st = status(env)
    assert st["ok"] and st["version"] == "2.1.0" and not st["running"], st
    assert st["port"] == port and st["config_path"] == cfgp, st
    assert st["scheme"] == "http" and st["tls_enabled"] is False
    assert st["pair_url"].startswith("http://127.0.0.1:%d/#pair=" % port), st["pair_url"]
    assert len(st["pair_url"].split("#pair=")[1]) == 32
    assert st["policy"]["auto_tls"] is True and st["policy"]["auto_firewall"] is True
    assert st["mode"]["current"] == "work" and not st["mode"]["server_mode"]
    assert "ffmpeg" in st["dependencies"] and "xclip" in st["dependencies"]
    print("PASS: status JSON（配置隔离、版本 2.1.0、临时配对链接、策略、依赖）")

    # 自定义策略文件
    pfile = os.path.join(home, "custom.conf")
    with open(pfile, "w", encoding="utf-8") as f:
        f.write("auto_tls=false\nauto_firewall=false\nport=9911\n")
    e2 = dict(env, AUGUS_REMOTE_POLICY=pfile)
    st2 = status(e2)
    assert st2["policy"]["auto_tls"] is False and st2["policy"]["auto_firewall"] is False and st2["policy"]["port"] == 9911
    import remote_engine as re_
    old_pol = os.environ.get("AUGUS_REMOTE_POLICY")
    old_cfg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["AUGUS_REMOTE_POLICY"] = pfile
    os.environ["XDG_CONFIG_HOME"] = env["XDG_CONFIG_HOME"]
    try:
        res = re_.ensure_tls_if_needed()
        assert res.get("ok") and res.get("skipped")
    finally:
        if old_pol is None:
            os.environ.pop("AUGUS_REMOTE_POLICY", None)
        else:
            os.environ["AUGUS_REMOTE_POLICY"] = old_pol
        if old_cfg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_cfg
    # 全新 HOME + 策略 port 生效
    home_fresh = os.path.join(TMP, "h_policy_port")
    env_fresh = base_env(home_fresh, extra={"AUGUS_REMOTE_POLICY": pfile})
    st_fresh = status(env_fresh)
    assert st_fresh["ok"] and st_fresh["port"] == 9911, st_fresh.get("port")
    print("PASS: 用户可编辑集成策略（auto_tls/auto_firewall/首次端口 port）生效")

    # Server 纯命令行模式禁止启动
    env_server = base_env(os.path.join(TMP, "h_server"), mode="server")
    prewrite_config(env_server, free_port())
    rc, out = cli(env_server, "start", "--no-qr")
    assert rc != 0 and "Server 纯命令行模式" in out, (rc, out)
    st3 = status(env_server)
    assert st3["mode"]["server_mode"] and st3["running"] is False
    print("PASS: Server 纯命令行模式明确拒绝启动并说明原因")


def test_firewall():
    home = os.path.join(TMP, "h_fw")
    env = base_env(home)
    port = free_port()
    prewrite_config(env, port)
    ufw, state = make_fake_ufw(home, "inactive")
    extra = {"AUGUS_REMOTE_UFW_BIN": ufw, "AUGUS_REMOTE_PRIV_DIRECT": "1", "FAKE_UFW_STATE": state}
    env.update(extra)
    st = status(env)
    assert st["firewall"]["installed"] and st["firewall"]["active"] is False
    rc, out = cli(env, "firewall", "allow")
    assert rc == 0 and "无需添加放行规则" in out, out
    with open(state, "w", encoding="utf-8") as f:
        f.write("active")
    st = status(env)
    assert st["firewall"]["active"] and st["firewall"]["allowed"] is False
    rc, out = cli(env, "firewall", "allow")
    assert rc == 0 and "已放行 ufw %d/tcp" % port in out, out
    st = status(env)
    assert st["firewall"]["allowed"] is True
    # 幂等
    rc, out = cli(env, "firewall", "allow")
    assert rc == 0 and "已放行" in out
    rc, out = cli(env, "firewall", "remove")
    assert rc == 0 and "已移除" in out, out
    st = status(env)
    assert st["firewall"]["allowed"] is False
    print("PASS: ufw 集成（未启用跳过、未放行→放行、幂等、移除；只操作单端口）")


def test_gui_stub():
    home = os.path.join(TMP, "h_gui")
    env = base_env(home)
    port = free_port()
    prewrite_config(env, port)
    for k, v in env.items():
        os.environ[k] = v
    for k in ("DISPLAY", "WAYLAND_DISPLAY"):
        os.environ.pop(k, None)
    sys.path.insert(0, STUB)
    try:
        # 让进程内 remote_engine 重新指向隔离环境
        for mod in list(sys.modules):
            if mod in ("remote_engine", "augus_remotedesk_server", "rdgui"):
                sys.modules.pop(mod, None)
        gui = load("rdgui", os.path.join(BIN, "augus-remote-gui"))
        w = gui.RemoteDeskWindow()
        w.show_all()
        assert w.get_title() == "📱 Augus RemoteDesk"
        labels = []
        walk(w, labels)
        joined = "\n".join(labels)
        assert "Augus OS 27 January" in joined and "RemoteDesk" in joined
        assert "未运行" in w.lbl_chip.get_text()
        assert "http://127.0.0.1:%d/" % port in w.lbl_urls.get_text()
        assert "#pair=" in w.lbl_urls.get_text()
        assert "未运行" in w.lbl_status.get_text()
        old = w.lbl_password.get_text()
        assert "•" in old and "TestPass1234" not in old
        w.on_password_toggle()
        assert "TestPass1234" in w.lbl_password.get_text()
        w.on_password_toggle()
        assert "TestPass1234" not in w.lbl_password.get_text()
        w.on_control("off")
        assert w.st["allow_input"] is False and "只读" in w.lbl_security.get_text()
        w.on_control("on")
        assert w.st["allow_input"] is True
        w.on_tls()
        assert w.st["tls_enabled"] is True and "🔐 关闭 HTTPS" == w.btn_tls.get_label()
        w.on_tls()
        assert w.st["tls_enabled"] is False
        w.on_auto()
        assert w.st["autostart"] is True and w.btn_auto.get_label().endswith("开")
        w.on_auto()
        assert w.st["autostart"] is False
        w.on_doctor()
        assert "项正常" in w.msg.get_text() and len(w.lbl_diag.get_text().splitlines()) >= 8
        w.on_qr()
        assert "#pair=" in w.msg.get_text() or "二维码" in w.msg.get_text()
        w.on_copy()
        assert "复制" in w.msg.get_text()
        # 模式提示
        with open(os.path.join(env["AUGUS_MODE_STATE"], "current"), "w", encoding="utf-8") as f:
            f.write("server\n")
        w.refresh()
        assert "Server 纯命令行模式" in w.lbl_mode.get_text()
        with open(os.path.join(env["AUGUS_MODE_STATE"], "current"), "w", encoding="utf-8") as f:
            f.write("root\n")
        w.refresh()
        assert "Root" in w.lbl_mode.get_text() and "无护栏" in w.lbl_mode.get_text()
        print("PASS: GTK stub 控制中心（状态/密码显隐/只读切换/HTTPS/自启/自检/二维码/复制/模式提示）")
    finally:
        if STUB in sys.path:
            sys.path.remove(STUB)


def test_lingo_remote():
    home = os.path.join(TMP, "h_lingo")
    os.makedirs(home, exist_ok=True)
    fake = os.path.join(home, "fake-remote")
    log = os.path.join(home, "calls.log")
    state = os.path.join(home, "state")
    os.makedirs(state, exist_ok=True)
    with open(os.path.join(state, "allow"), "w", encoding="utf-8") as f:
        f.write("true")
    script = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_REMOTE_LOG"
st="$FAKE_REMOTE_STATE"
case "$1" in
  status) allow=$(cat "$st/allow" 2>/dev/null || echo true); echo "{\"ok\": true, \"allow_input\": $allow}" ;;
  start) echo "  ✓ 🔐 已自动生成并启用 HTTPS/WSS 自签证书"; echo "RemoteDesk 已启动（PID 1234）" ;;
  stop) echo "RemoteDesk 已停止（PID 1234）" ;;
  control) if [ "$2" = off ]; then echo false > "$st/allow"; else echo true > "$st/allow"; fi; echo "已切换（$2）" ;;
  *) exit 2 ;;
esac
"""
    with open(fake, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(fake, 0o755)
    old = dict(os.environ)
    os.environ.update({
        "AUGUS_LINGO_STATE": os.path.join(home, "lingo"), "AUGUS_LINGO_REMOTE": fake,
        "FAKE_REMOTE_LOG": log, "FAKE_REMOTE_STATE": state,
    })
    try:
        lm = load("lm_remote_test", os.path.join(LIB, "lingo_engine.py"))
        r = lm.preview("启动远程桌面")
        assert r["ok"] and r["plan"]["actions"][0]["kind"] == "remote.start", r
        assert any("图形会话" in n or "ufw" in n for n in r["plan"]["notes"]), r["plan"]["notes"]
        ex = lm.execute(r["plan"]["plan_id"])
        assert ex["ok"] and ex["undo_available"], ex
        calls = open(log, encoding="utf-8").read()
        assert "start --no-qr" in calls, calls
        u = lm.undo(ex["plan_id"])
        assert u["ok"] and "stop" in open(log, encoding="utf-8").read(), u

        r = lm.preview("把远程控制设为只读")
        assert r["ok"] and r["plan"]["actions"][0]["kind"] == "remote.control" and r["plan"]["actions"][0]["allow"] is False
        ex = lm.execute(r["plan"]["plan_id"])
        assert ex["ok"] and ex["undo_available"], ex
        assert "control off" in open(log, encoding="utf-8").read()
        assert open(os.path.join(state, "allow"), encoding="utf-8").read().strip() == "false"
        u = lm.undo(ex["plan_id"])
        assert u["ok"] and "control on" in open(log, encoding="utf-8").read(), u
        assert open(os.path.join(state, "allow"), encoding="utf-8").read().strip() == "true"

        r = lm.preview("停止远程桌面")
        assert r["ok"] and r["plan"]["actions"][0]["kind"] == "remote.stop"
        ex = lm.execute(r["plan"]["plan_id"])
        assert ex["ok"] and ex["undo_available"], ex
        u = lm.undo(ex["plan_id"])
        assert u["ok"], u
        calls = open(log, encoding="utf-8").read()
        assert calls.count("start --no-qr") >= 2 and calls.count("stop") >= 2
        print("PASS: Lingo 远程桌面语令（启动/停止/只读/恢复允许操作，预览→确认→可撤销，调用真实 augus-remote 接口）")
    finally:
        os.environ.clear(); os.environ.update(old)


def start_xvfb():
    global Xvfb
    if not shutil.which("Xvfb"):
        return ""
    for n in range(90, 120):
        if os.path.exists("/tmp/.X%d-lock" % n):
            continue
        p = subprocess.Popen(["Xvfb", ":%d" % n, "-screen", "0", "1280x800x24", "-ac",
                              "+extension", "XTEST", "+extension", "RANDR", "-nolisten", "tcp"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.8)
        if p.poll() is None:
            Xvfb = p
            return ":%d" % n
        try:
            p.terminate()
        except Exception:
            pass
    return ""


def test_e2e():
    display = start_xvfb()
    if not display:
        print("SKIP: 本机没有 Xvfb，跳过真实 X11 抓屏 E2E（其余测试已完成）")
        return
    home = os.path.join(TMP, "h_e2e")
    env = base_env(home, display=display)
    port = free_port()
    prewrite_config(env, port)
    ufw, state = make_fake_ufw(home, "active")
    env.update({"AUGUS_REMOTE_UFW_BIN": ufw, "AUGUS_REMOTE_PRIV_DIRECT": "1", "FAKE_UFW_STATE": state})
    assert os.access(os.path.join(LIB, "remotedesk", "remotedesk"), os.X_OK)
    st = status(env)
    assert st["ok"] and not st["running"] and not st["tls_enabled"]
    assert st["firewall"]["active"] and st["firewall"]["allowed"] is False
    assert st["dependencies"]["x11_display"] == display
    assert st["dependencies"]["ffmpeg"] and st["dependencies"]["openssl"]

    # 一键启动：自动 TLS + 自动放行 ufw 端口
    rc, out = cli(env, "start", "--no-qr")
    assert rc == 0, out
    assert "已自动生成并启用 HTTPS/WSS 自签证书" in out and "已放行 ufw %d/tcp" % port in out, out
    st = status(env)
    assert st["running"] and st["pid"] > 0 and st["scheme"] == "https" and st["tls_enabled"]
    assert st["allow_input"] is True and st["firewall"]["allowed"] is True
    assert st["pair_url"].startswith("https://127.0.0.1:%d/#pair=" % port)
    assert os.path.exists(st["tls_cert"]) and os.path.exists(st["tls_key"])
    assert oct(os.stat(st["tls_key"]).st_mode & 0o777) == "0o600"
    SERVERS.append((env, home))
    # doctor JSON：启动后所有必需项与防火墙均应通过
    rc, out = cli(env, "doctor", "--json")
    dj = json.loads(out)
    assert any("ffmpeg" in i["title"] for i in dj["items"])
    assert any("X11 屏幕" in i["title"] and i["ok"] is True for i in dj["items"]), dj["items"]
    assert any("防火墙" in i["title"] and i["ok"] is True for i in dj["items"]), dj["items"]
    assert rc == 0 and dj["ok"], dj
    print("PASS: 一键启动（Xvfb + ffmpeg + 自动自签 HTTPS + 自动放行 ufw 单端口 + 运行状态 + 自检全通过）")

    # 二维码 PNG
    import remote_engine as re_
    old_env = dict(os.environ)
    os.environ.update({k: env[k] for k in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
                                          "AUGUS_REMOTE_STATE", "AUGUS_REMOTEDESK_LIB", "AUGUS_REMOTE_POLICY")})
    try:
        png = re_.make_qr_png(st["pair_url"])
        assert png and os.path.exists(png) and os.path.getsize(png) > 100
        with open(png, "rb") as f:
            assert f.read(8) == b"\x89PNG\r\n\x1a\n"
    finally:
        os.environ.clear(); os.environ.update(old_env)
    print("PASS: 扫码直达链接生成真实 PNG 二维码（#pair 临时凭证不进入 HTTP 请求）")

    # 真实 HTTPS 请求：自签证书下登录、/api/info、#pair 配对自动登录
    import http.cookiejar, ssl, urllib.request
    ctx = ssl._create_unverified_context()
    base = "https://127.0.0.1:%d" % port

    def make_opener():
        cj = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                           urllib.request.HTTPCookieProcessor(cj),
                                           urllib.request.HTTPSHandler(context=ctx)), cj

    op, cj = make_opener()
    with op.open(base + "/", timeout=8) as r:
        html = r.read().decode("utf-8", "replace")
        assert r.status == 200 and "RemoteDesk" in html
    req = urllib.request.Request(base + "/api/login", data=json.dumps({"password": "TestPass1234"}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with op.open(req, timeout=8) as r:
        lj = json.loads(r.read().decode())
        assert r.status == 200 and lj.get("ok") is True and len(list(cj)) >= 1, lj
    with op.open(base + "/api/info", timeout=8) as r:
        ij = json.loads(r.read().decode())
        assert r.status == 200 and ij.get("allow_input") is True and ij.get("port") == port, ij
    op2, cj2 = make_opener()
    token = st["pair_url"].split("#pair=")[1]
    req = urllib.request.Request(base + "/api/pair", data=json.dumps({"token": token}).encode(),
                                 headers={"Content-Type": "application/json", "Origin": base}, method="POST")
    with op2.open(req, timeout=8) as r:
        pj = json.loads(r.read().decode())
        assert r.status == 200 and pj.get("ok") is True and len(list(cj2)) >= 1, pj
    req = urllib.request.Request(base + "/api/pair", data=json.dumps({"token": "0" * 32}).encode(),
                                 headers={"Content-Type": "application/json", "Origin": base}, method="POST")
    try:
        op2.open(req, timeout=8)
        raise AssertionError("错误配对凭证不应成功")
    except urllib.error.HTTPError as he:
        assert he.code == 401
    print("PASS: 真实 HTTPS 自签服务（首页 200、密码登录 Cookie、/api/info、#pair 配对自动登录、错误凭证 401）")

    # 只读锁定 / 恢复
    rc, out = cli(env, "control", "off")
    assert rc == 0 and "只读查看" in out, out
    assert status(env)["allow_input"] is False
    rc, out = cli(env, "control", "on")
    assert rc == 0 and status(env)["allow_input"] is True

    # TLS 关闭 / 开启（运行中自动重启）
    rc, out = cli(env, "tls", "disable")
    assert rc == 0, out
    st = status(env)
    assert st["running"] and not st["tls_enabled"] and st["scheme"] == "http"
    rc, out = cli(env, "tls", "enable")
    assert rc == 0, out
    st = status(env)
    assert st["running"] and st["tls_enabled"] and st["scheme"] == "https"
    print("PASS: 只读查看切换（即时生效）+ HTTPS 运行中切换自动重启")

    # 修改密码（会重启服务，并让旧 Cookie 失效由上游验证）
    rc, out = cli(env, "password", "NewStrongPass123")
    assert rc == 0 and "NewStrongPass123" in out and "所有已登录设备" in out, out
    st = status(env)
    assert st["password"] == "NewStrongPass123" and st["running"]
    rc, out = cli(env, "password", "short")
    assert rc != 0 and "至少 8 位" in out, out
    print("PASS: 重置密码（≥8 位校验、运行中自动重启、提示旧会话失效）")

    # 登录自启
    rc, out = cli(env, "autostart", "on")
    assert rc == 0 and os.path.exists(st["autostart_file"])
    body = open(st["autostart_file"], encoding="utf-8").read()
    assert "augus-remote autostart-run" in body and "OnlyShowIn=XFCE" in body
    rc, out = cli(env, "autostart", "status")
    assert "已开启" in out
    rc, out = cli(env, "autostart", "off")
    assert rc == 0 and not os.path.exists(st["autostart_file"])
    print("PASS: 登录自启（XDG autostart，仅 XFCE 图形会话，可开可关）")

    # 停止 + 移除防火墙 + autostart-run 自启路径
    rc, out = cli(env, "stop")
    assert rc == 0 and not status(env)["running"]
    rc, out = cli(env, "firewall", "remove")
    assert rc == 0 and status(env)["firewall"]["allowed"] is False
    rc, out = cli(env, "autostart-run")
    assert rc == 0, out
    st = status(env)
    assert st["running"] and st["scheme"] == "https", st
    log = open(os.path.join(env["AUGUS_REMOTE_STATE"], "autostart.log"), encoding="utf-8").read()
    assert "已自动启动" in log and "访问地址：" in log and "TestPass" not in log and "NewStrongPass123" not in log and "pair=" not in log, log
    print("PASS: 停止 / 移除防火墙 / 登录自启静默启动并写日志（不记录密码与配对凭证）")
    cli(env, "stop")


def cleanup():
    for env, home in SERVERS:
        try:
            cli(env, "stop", timeout=15)
        except Exception:
            pass
        try:
            cli(env, "firewall", "remove", timeout=15)
        except Exception:
            pass
    if Xvfb is not None:
        try:
            Xvfb.terminate()
            Xvfb.wait(timeout=5)
        except Exception:
            try:
                Xvfb.kill()
            except Exception:
                pass


if __name__ == "__main__":
    try:
        static_checks()
        test_status_and_policy()
        test_firewall()
        test_gui_stub()
        test_lingo_remote()
        test_e2e()
        print("\nALL AUGUS REMOTEDESK INTEGRATION TESTS PASSED")
    finally:
        cleanup()
        shutil.rmtree(TMP, ignore_errors=True)
