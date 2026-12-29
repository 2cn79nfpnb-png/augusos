#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus 区域模拟 · 真实出口模式隔离测试（mock SOCKS5 / HTTP / SSH / WireGuard / OpenVPN）。"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
ENGINE_DIR = os.path.join(ROOT, "profile", "airootfs", "usr", "local", "lib", "augusos")
CLI = os.path.join(ROOT, "profile", "airootfs", "usr", "local", "bin", "augus-region")
GUI = os.path.join(ROOT, "profile", "airootfs", "usr", "local", "bin", "augus-region-gui")
GTK_STUB = os.path.join(ROOT, "tests", "gtk_stub")
CATALOG = os.path.join(ROOT, "profile", "airootfs", "etc", "augusos", "region", "regions.json")

sys.path.insert(0, ENGINE_DIR)
sys.path.insert(0, HERE)
import region_engine as re_  # noqa: E402
from mock_net import GeoServer, Socks5Server, HttpProxyServer  # noqa: E402

TMP = tempfile.mkdtemp(prefix="augus_region_egress_test_")
HOME = os.path.join(TMP, "home")
FAKEBIN = os.path.join(TMP, "fakebin")
os.makedirs(HOME, exist_ok=True)
os.makedirs(FAKEBIN, exist_ok=True)
os.environ["HOME"] = HOME
os.environ["AUGUS_REGION_CATALOG"] = CATALOG
os.environ["AUGUS_REGION_EGRESS_TIMEOUT"] = "3.0"

FAILS = []
TOTAL = 0


def check(cond, msg=""):
    if not cond:
        raise AssertionError(msg or "check failed")


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def reset_env():
    shutil.rmtree(os.path.join(TMP, "region"), ignore_errors=True)
    os.environ["AUGUS_REGION_DIR"] = os.path.join(TMP, "region")
    for k in ("AUGUS_REGION_EGRESS_CHECK_URL", "AUGUS_REGION_TEST_ALLOW_NONROOT", "AUGUS_REGION_PORT",
              "FAKE_SSH_ARGS_LOG", "FAKE_WG_LOG", "FAKE_OPENVPN_LOG", "MOCK_NET_PY"):
        os.environ.pop(k, None)
    os.environ["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                                         if os.path.abspath(p or ".") != os.path.abspath(FAKEBIN))
    re_.set_origin("hk")


def make_fakebin():
    os.makedirs(FAKEBIN, exist_ok=True)
    mock_py = os.path.join(HERE, "mock_net.py")
    for name, body in {
        "ssh": ('''#!/bin/sh
echo "$@" >> "$FAKE_SSH_ARGS_LOG"
addr=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-D" ]; then addr="$a"; fi
  prev="$a"
done
port="${addr##*:}"
exec python3 "$MOCK_NET_PY" socks5 --port "$port"
'''),
        "wg-quick": ('''#!/bin/sh
echo "$@" >> "$FAKE_WG_LOG"
exit 0
'''),
        "openvpn": ('''#!/bin/sh
echo "$@" >> "$FAKE_OPENVPN_LOG"
pidfile=""
prev=""
for a in "$@"; do
  if [ "$prev" = "--writepid" ]; then pidfile="$a"; fi
  prev="$a"
done
sh -c 'echo $$ > "$1"; trap "rm -f \\"$1\\"; exit 0" TERM INT; while :; do sleep 1; done' sh "$pidfile" >/dev/null 2>&1 &
exit 0
'''),
    }.items():
        path = os.path.join(FAKEBIN, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(path, 0o755)
    return mock_py


def run_cli(args, env_extra=None, timeout=25):
    env = os.environ.copy()
    env["HOME"] = HOME
    env["AUGUS_REGION_CATALOG"] = CATALOG
    env["AUGUS_REGION_EGRESS_TIMEOUT"] = "3.0"
    env.pop("AUGUS_REGION_TEST_ALLOW_NONROOT", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, CLI] + list(args), env=env, cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)


def test(name):
    def deco(fn):
        global TOTAL
        TOTAL += 1
        try:
            fn()
            print("PASS:", name)
        except Exception as exc:  # noqa: BLE001
            FAILS.append((name, exc))
            print("FAIL:", name, "-", exc)
            traceback.print_exc()
        return fn
    return deco


@test("legacy local simulation without egress config remains honest")
def t_legacy():
    reset_env()
    geo = GeoServer().start()
    port = free_port()
    os.environ["AUGUS_REGION_PORT"] = str(port)
    try:
        re_.set_origin("hk")
        prof = re_.simulate("us", "los-angeles", port=port)
        srv, _t = re_.start_thread_server(port, profile=prof)
        try:
            res = re_.verify(prof)
            check(res["ok"], "verify should pass with mock server: %s" % res)
            check(res["egress"]["configured"] is False, "egress should not be configured")
            check("real_egress" not in [c["name"] for c in res["checks"]], "no egress check when unconfigured")
            env = re_.child_env(prof)
            check(not env.get("ALL_PROXY") and env.get("AUGUS_REGION_EGRESS") == "0", env.get("ALL_PROXY"))
            check(oct(os.stat(re_.env_file()).st_mode & 0o777) == "0o600", "env.sh should be 600")
        finally:
            srv.shutdown()
            srv.server_close()
            re_.stop_simulation()
    finally:
        geo.stop()


@test("SOCKS5 (auth) real egress: verify, env, Firefox prefs, online check, rollback on stop")
def t_socks5():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"}}).start()
    socks = Socks5Server(username="alice", password="s3cret").start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    port = free_port()
    os.environ["AUGUS_REGION_PORT"] = str(port)
    try:
        cfg = re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US",
                                   username="alice", password="s3cret")
        check(oct(os.stat(re_.egress_config_file()).st_mode & 0o777) == "0o600", "egress.json 600")
        st = re_.egress_status()
        check(st["configured"] and not st["active"], st)
        check("s3cret" not in json.dumps(st, ensure_ascii=False), "password leaked in status")
        res0 = re_.verify_egress()
        check(res0["ok"] and res0["ip"] == "8.8.8.8" and res0["country"] == "US", res0)
        check(any(t[0] == "127.0.0.1" and t[1] == geo.server_address[1] for t in socks.targets), socks.targets)
        check(("alice", "s3cret") in socks.auth_seen, "auth not exercised")

        prof = re_.simulate("us", "los-angeles")
        srv, _t = re_.start_thread_server(port, profile=prof)
        try:
            st = re_.status()["egress"]
            check(st["active"] and st["kind"] == "socks5", st)
            envtxt = open(re_.env_file(), encoding="utf-8").read()
            check("socks5h://alice:s3cret@127.0.0.1:%d" % socks.port in envtxt, "proxy missing in env.sh")
            check(oct(os.stat(re_.env_file()).st_mode & 0o777) == "0o600", "env.sh should be 600 when proxy creds present")
            prefs = open(os.path.join(re_.browser_profile_dir(), "user.js"), encoding="utf-8").read()
            check('user_pref("network.proxy.type", 1);' in prefs, "firefox proxy not enabled")
            check('user_pref("network.proxy.socks_remote_dns", true);' in prefs, "remote dns missing")
            check('user_pref("network.proxy.failover_direct", false);' in prefs, "failover direct missing")
            check('user_pref("media.peerconnection.enabled", false);' in prefs, "webrtc not disabled")
            env = re_.child_env(prof)
            check(env["ALL_PROXY"].startswith("socks5h://alice:s3cret@127.0.0.1:%d" % socks.port), env.get("ALL_PROXY"))
            check(env["AUGUS_REGION_EGRESS"] == "1", env.get("AUGUS_REGION_EGRESS"))
            check(env["NO_PROXY"] == "localhost,127.0.0.1,::1", env.get("NO_PROXY"))
            check(all(k in env for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy")), "proxy env incomplete")

            res = re_.verify(online=True)
            check(res["ok"], "verify should pass: %s" % res)
            check(res["online"]["ok"] and res["online"]["real_ip"] == "8.8.8.8" and res["online"]["country"] == "US", res["online"])
            check(res["online"]["via"] == "socks5" and res["online"]["egress"] is True, res["online"])
            check(res["online"]["verdict"].find("8.8.8.8") >= 0 and "US" in res["online"]["verdict"], res["online"])
        finally:
            srv.shutdown()
            srv.server_close()
            re_.stop_simulation()
        st = re_.egress_status()
        check(not st["active"], "egress should be stopped after stop_simulation")
        envtxt = open(re_.env_file(), encoding="utf-8").read()
        check("export ALL_PROXY=" not in envtxt, "proxy env leftover after stop")
        prefs = open(os.path.join(re_.browser_profile_dir(), "user.js"), encoding="utf-8").read()
        check('user_pref("network.proxy.type", 0);' in prefs, "firefox proxy not reset")
    finally:
        geo.stop()
        socks.stop()


@test("wrong country egress fails closed and leaves no active runtime")
def t_wrong_country():
    reset_env()
    geo = GeoServer({"/cn": {"ip": "1.1.1.1", "country": "CN"}}).start()
    socks = Socks5Server().start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/cn"
    try:
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US")
        v = re_.verify_egress()
        check(not v["ok"] and v["country"] == "CN" and v["expected_country"] == "US", v)
        raised = False
        try:
            re_.simulate("us", "los-angeles", port=free_port())
        except re_.RegionError as exc:
            raised = True
            check("校验失败" in str(exc), str(exc))
        check(raised, "simulate should fail when egress country mismatches")
        check(not re_.status()["enabled"], "simulation must not become enabled on egress failure")
        check(not os.path.exists(re_.egress_runtime_file()), "no runtime on failed verify")
        raised = False
        try:
            re_.start_egress()
        except re_.RegionError:
            raised = True
        check(raised, "start_egress should fail on country mismatch")
        check(not re_.egress_status()["active"], "must not be active after failure")
    finally:
        geo.stop()
        socks.stop()


@test("HTTP proxy real egress with auth and Firefox HTTP proxy prefs")
def t_http():
    reset_env()
    geo = GeoServer({"/us": {"ip": "9.9.9.9", "country": "US"}}).start()
    proxy = HttpProxyServer(username="bob", password="p@ss").start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        re_.configure_egress("http", "127.0.0.1:%d" % proxy.port, expect_country="US",
                             username="bob", password="p@ss")
        rt = re_.start_egress()
        check(re_.egress_status()["active"], "http egress should be active")
        v = re_.verify_egress()
        check(v["ok"] and v["ip"] == "9.9.9.9", v)
        check(any(m == "GET" and t.startswith("http://") for m, t in proxy.hits), proxy.hits)
        env = re_.child_env(re_.simulate("us", "los-angeles", port=free_port()))
        check(env["HTTPS_PROXY"].startswith(f"http://bob:p%40ss@127.0.0.1:{proxy.port}"), env.get("HTTPS_PROXY"))
        prefs = open(os.path.join(re_.browser_profile_dir(), "user.js"), encoding="utf-8").read()
        check('user_pref("network.proxy.http", "127.0.0.1");' in prefs, "http proxy prefs missing")
        check('user_pref("network.proxy.http_port", %d);' % proxy.port in prefs, "http proxy port missing")
        check('user_pref("network.proxy.ssl_port", %d);' % proxy.port in prefs, "ssl proxy port missing")
        re_.stop_simulation()
    finally:
        geo.stop()
        proxy.stop()


@test("SSH dynamic SOCKS tunnel: spawn, verify via local port, stop kills process")
def t_ssh():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.4.4", "country": "US"}}).start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    mock_py = make_fakebin()
    log = os.path.join(TMP, "ssh-args.log")
    os.environ["FAKE_SSH_ARGS_LOG"] = log
    os.environ["MOCK_NET_PY"] = mock_py
    os.environ["PATH"] = FAKEBIN + os.pathsep + os.environ["PATH"]
    ident = os.path.join(TMP, "id_ed25519")
    open(ident, "w").write("dummy key")
    local_port = free_port()
    try:
        re_.configure_egress("ssh", "tester@example.com", expect_country="US", ssh_port=2222,
                             identity=ident, local_port=local_port)
        rt = re_.start_egress()
        check(re_.egress_status()["active"], "ssh egress should be active")
        args = open(log, encoding="utf-8").read()
        check("-N" in args and "-D 127.0.0.1:%d" % local_port in args, args)
        check("tester@example.com" in args and "-p 2222" in args and "-i" in args, args)
        check(re_._pid_alive(rt["pid"]), "fake ssh should be alive")
        v = re_.verify_egress()
        check(v["ok"] and v["ip"] == "8.8.4.4" and v["via"] == "ssh", v)
        pid = rt["pid"]
        re_.stop_egress()
        time.sleep(0.2)
        check(not re_._pid_alive(pid), "ssh process should be terminated")
        check(not re_.egress_status()["active"], "ssh egress should be inactive")
    finally:
        geo.stop()


@test("WireGuard: root gate, fake wg-quick up/down, system-tunnel scope")
def t_wireguard():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"}}).start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    make_fakebin()
    wglog = os.path.join(TMP, "wg-quick.log")
    os.environ["FAKE_WG_LOG"] = wglog
    wgconf = os.path.join(TMP, "wg-us.conf")
    open(wgconf, "w").write("[Interface]\nPrivateKey = dummy\nAddress = 10.9.0.2/32\n")
    try:
        re_.configure_egress("wireguard", wgconf, expect_country="US")
        # 非 root 且无测试钩子必须拒绝
        if os.geteuid() != 0:
            raised = False
            try:
                re_.start_egress()
            except re_.RegionError as exc:
                raised = True
                check("root" in str(exc), str(exc))
            check(raised, "wireguard must require root")
            check(not re_.egress_status()["active"], "must not be active without root")
        os.environ["AUGUS_REGION_TEST_ALLOW_NONROOT"] = "1"
        os.environ["PATH"] = FAKEBIN + os.pathsep + os.environ["PATH"]
        rt = re_.start_egress()
        st = re_.egress_status()
        check(st["active"] and st["scope"] == "system-tunnel", st)
        v = re_.verify_egress()
        check(v["ok"] and v["ip"] == "8.8.8.8", v)
        check("up " + wgconf in open(wglog, encoding="utf-8").read(), "wg-quick up not called")
        # system tunnel 不应注入代理环境变量，但有 egress 标记
        prof = re_.simulate("us", "los-angeles", port=free_port())
        env = re_.child_env(prof)
        check(env.get("AUGUS_REGION_EGRESS") == "1" and not env.get("ALL_PROXY"), env.get("AUGUS_REGION_EGRESS"))
        re_.stop_simulation()
        check("down " + wgconf in open(wglog, encoding="utf-8").read(), "wg-quick down not called")
        check(not re_.egress_status()["active"], "wg egress should be stopped")
    finally:
        geo.stop()


@test("OpenVPN: fake daemon starts, verify, stop kills pid")
def t_openvpn():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"}}).start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    make_fakebin()
    ovlog = os.path.join(TMP, "openvpn.log")
    os.environ["FAKE_OPENVPN_LOG"] = ovlog
    conf = os.path.join(TMP, "us.ovpn")
    open(conf, "w").write("client\ndev tun\nremote 203.0.113.10 1194\n")
    os.environ["AUGUS_REGION_TEST_ALLOW_NONROOT"] = "1"
    os.environ["PATH"] = FAKEBIN + os.pathsep + os.environ["PATH"]
    try:
        re_.configure_egress("openvpn", conf, expect_country="US")
        rt = re_.start_egress()
        st = re_.egress_status()
        check(st["active"] and st["scope"] == "system-tunnel", st)
        check(re_._pid_alive(rt["pid"]), "fake openvpn daemon should be alive")
        v = re_.verify_egress()
        check(v["ok"] and v["ip"] == "8.8.8.8", v)
        args = open(ovlog, encoding="utf-8").read()
        check("--config " + conf in args and "--daemon augus-region-egress" in args, args)
        pid = rt["pid"]
        re_.stop_egress()
        time.sleep(0.3)
        check(not re_._pid_alive(pid), "fake openvpn should be killed")
        check(not re_.egress_status()["active"], "openvpn egress should be inactive")
    finally:
        geo.stop()


@test("CLI egress set/use/run/down/clear and fail-closed run when egress is down")
def t_cli():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"},
                     "/cn": {"ip": "1.1.1.1", "country": "CN"}}).start()
    socks = Socks5Server(username="alice", password="p@ss word").start()
    pwfile = os.path.join(TMP, "proxy.pass")
    with open(pwfile, "w", encoding="utf-8") as f:
        f.write("p@ss word\n")
    os.chmod(pwfile, 0o600)
    extra = {"AUGUS_REGION_EGRESS_CHECK_URL": geo.url + "/us", "PATH": os.environ["PATH"]}
    try:
        r = run_cli(["origin", "hk"], extra)
        check(r.returncode == 0, r.stderr)
        r = run_cli(["egress", "set", "socks5", "127.0.0.1:%d" % socks.port, "--country", "US",
                     "--username", "alice", "--password-file", pwfile, "--up", "--json"], extra)
        check(r.returncode == 0, r.stderr)
        data = json.loads(r.stdout)
        check(data["ok"] and data["egress"]["active"], data)
        check("p@ss word" not in r.stdout and "p%40ss%20word" not in r.stdout, "secret in set output")
        check("password" not in data["config"], "password field in set output")
        r = run_cli(["use", "us", "los-angeles", "--no-server", "--json"], extra)
        check(r.returncode == 0, r.stderr)
        st = json.loads(r.stdout)
        check(st["enabled"] and st["egress"]["active"], st)
        envtxt = open(re_.env_file(), encoding="utf-8").read()
        check(f"socks5h://alice:p%40ss%20word@127.0.0.1:{socks.port}" in envtxt, envtxt)
        r = run_cli(["run", "--no-server", "--", sys.executable, "-c",
                     "import os;print(os.environ.get('ALL_PROXY',''));print(os.environ.get('AUGUS_REGION_EGRESS',''))"], extra)
        check(r.returncode == 0, r.stderr)
        check(f"socks5h://alice:p%40ss%20word@127.0.0.1:{socks.port}" in r.stdout, r.stdout)
        check("\n1\n" in r.stdout or r.stdout.strip().endswith("1"), r.stdout)
        r = run_cli(["egress", "status", "--json"], extra)
        check(r.returncode == 0, r.stderr)
        check("p@ss" not in r.stdout and "p%40ss" not in r.stdout, "secret in egress status")
        r = run_cli(["egress", "down", "--json"], extra)
        check(r.returncode == 0, r.stderr)
        check(not json.loads(r.stdout)["egress"]["active"], r.stdout)
        check("export ALL_PROXY=" not in open(re_.env_file(), encoding="utf-8").read(), "proxy env leftover")
        # 配置了真实出口但未运行 → run 必须拒绝直连（失败关闭）
        r = run_cli(["run", "--no-server", "--", sys.executable, "-c", "print('SHOULD_NOT_RUN')"], extra)
        check(r.returncode == 2 and "SHOULD_NOT_RUN" not in r.stdout, (r.returncode, r.stdout, r.stderr))
        # 错误国家启动必须失败
        bad_extra = dict(extra, AUGUS_REGION_EGRESS_CHECK_URL=geo.url + "/cn")
        r = run_cli(["egress", "up", "--json"], bad_extra)
        check(r.returncode == 2, (r.returncode, r.stdout, r.stderr))
        check(not os.path.exists(re_.egress_runtime_file()), "runtime should not exist after failed up")
        r = run_cli(["egress", "clear", "--json"], extra)
        check(r.returncode == 0, r.stderr)
        r = run_cli(["off", "--json"], extra)
        check(r.returncode == 0, r.stderr)
    finally:
        geo.stop()
        socks.stop()


@test("HTTPS egress check via SOCKS5 and HTTP CONNECT (local TLS mock)")
def t_https():
    reset_env()
    cert = os.path.join(TMP, "geo-cert.pem")
    key = os.path.join(TMP, "geo-key.pem")
    r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-keyout", key, "-out", cert, "-days", "2", "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
    check(r.returncode == 0, r.stderr)
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"}}, certfile=cert, keyfile=key).start()
    socks = Socks5Server(username="u", password="p").start()
    proxy = HttpProxyServer(username="u", password="p").start()
    old_ssl = os.environ.get("SSL_CERT_FILE")
    os.environ["SSL_CERT_FILE"] = cert
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        check(geo.url.startswith("https://"), geo.url)
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US",
                             username="u", password="p")
        v = re_.verify_egress()
        check(v["ok"] and v["ip"] == "8.8.8.8" and v["source"].startswith("https://"), v)
        re_.configure_egress("http", "127.0.0.1:%d" % proxy.port, expect_country="US",
                             username="u", password="p")
        v = re_.verify_egress()
        check(v["ok"] and v["ip"] == "8.8.8.8" and v["source"].startswith("https://"), v)
        check(any(m == "CONNECT" and t.endswith(":%d" % geo.server_address[1]) for m, t in proxy.hits),
              "HTTP proxy CONNECT not exercised: %s" % proxy.hits)
    finally:
        if old_ssl is None:
            os.environ.pop("SSL_CERT_FILE", None)
        else:
            os.environ["SSL_CERT_FILE"] = old_ssl
        geo.stop()
        socks.stop()
        proxy.stop()


@test("GUI stub initializes with real egress controls (headless)")
def t_gui():
    reset_env()
    env = os.environ.copy()
    env["PYTHONPATH"] = GTK_STUB
    env["HOME"] = HOME
    env["AUGUS_REGION_CATALOG"] = CATALOG
    code = r'''
import importlib.machinery, importlib.util
p = %r
loader = importlib.machinery.SourceFileLoader("regiongui_t", p)
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
w = m.RegionWindow()
w.refresh_all()
assert hasattr(w, "lbl_egress") and hasattr(w, "btn_egress_up")
assert "真实出口" in w.lbl_egress.get_text()
assert w.btn_egress_up.get_sensitive() is False
assert w.btn_egress_down.get_sensitive() is False
print("GUI_STUB_OK")
''' % GUI
    r = subprocess.run([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
    check(r.returncode == 0 and "GUI_STUB_OK" in r.stdout, (r.stdout, r.stderr))


def main():
    try:
        # 测试函数在装饰时已执行（Python 模块导入时运行），这里只汇总
        pass
    finally:
        pass
    print("=" * 56)
    if FAILS:
        print("FAILED %d / %d" % (len(FAILS), TOTAL))
        for name, exc in FAILS:
            print(" -", name, ":", exc)
        return 1
    print("ALL REGION EGRESS TESTS PASSED (%d)" % TOTAL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
