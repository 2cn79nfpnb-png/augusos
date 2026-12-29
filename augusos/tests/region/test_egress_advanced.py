#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus 区域模拟 · 第二轮真实出口进阶测试（Kill-Switch / 城市校验 / 档案 / 自动停机 / 体检 / 守护 / GUI）。"""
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
BINDIR = os.path.join(ROOT, "profile", "airootfs", "usr", "local", "bin")
CLI = os.path.join(BINDIR, "augus-region")
GUI = os.path.join(BINDIR, "augus-region-gui")
EGRESSD = os.path.join(BINDIR, "augus-region-egressd")
GTK_STUB = os.path.join(ROOT, "tests", "gtk_stub")
CATALOG = os.path.join(ROOT, "profile", "airootfs", "etc", "augusos", "region", "regions.json")

sys.path.insert(0, ENGINE_DIR)
sys.path.insert(0, HERE)
import region_engine as re_  # noqa: E402
from mock_net import GeoServer, Socks5Server  # noqa: E402

TMP = tempfile.mkdtemp(prefix="augus_region_egress_adv_")
HOME = os.path.join(TMP, "home")
FAKEBIN = os.path.join(TMP, "fakebin")
os.makedirs(HOME, exist_ok=True)
os.makedirs(FAKEBIN, exist_ok=True)
os.environ["HOME"] = HOME
os.environ["AUGUS_REGION_CATALOG"] = CATALOG
os.environ["AUGUS_REGION_EGRESS_TIMEOUT"] = "3.0"
os.environ["AUGUS_REGION_EGRESSD"] = EGRESSD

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


def make_fakebin():
    os.makedirs(FAKEBIN, exist_ok=True)
    mock_py = os.path.join(HERE, "mock_net.py")
    files = {
        "ssh": '''#!/bin/sh
echo "$@" >> "$FAKE_SSH_ARGS_LOG"
addr=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-D" ]; then addr="$a"; fi
  prev="$a"
done
port="${addr##*:}"
exec python3 "$MOCK_NET_PY" socks5 --port "$port"
''',
        "wg-quick": '''#!/bin/sh
echo "$@" >> "$FAKE_WG_LOG"
exit 0
''',
        "nft": '''#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_NFT_ARGS_LOG"], "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if args[:1] == ["-f"]:
    data = sys.stdin.read()
    with open(os.environ["FAKE_NFT_RULES_LOG"], "a", encoding="utf-8") as f:
        f.write(data)
    fail = os.environ.get("FAKE_NFT_FAIL_FILE")
    if fail and os.path.exists(fail):
        sys.stderr.write("mock nft: simulated apply failure\\n")
        sys.exit(1)
if args[:2] == ["delete", "table"]:
    fail = os.environ.get("FAKE_NFT_DELETE_FAIL_FILE")
    if fail and os.path.exists(fail):
        sys.stderr.write("mock nft: simulated delete failure\\n")
        sys.exit(1)
sys.exit(0)
''',
        "openvpn": '''#!/bin/sh
echo "$@" >> "$FAKE_OPENVPN_LOG"
pidfile=""
prev=""
for a in "$@"; do
  if [ "$prev" = "--writepid" ]; then pidfile="$a"; fi
  prev="$a"
done
sh -c 'echo $$ > "$1"; trap "rm -f \\"$1\\"; exit 0" TERM INT; while :; do sleep 1; done' sh "$pidfile" >/dev/null 2>&1 &
exit 0
''',
    }
    for name, body in files.items():
        path = os.path.join(FAKEBIN, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(path, 0o755)
    return mock_py


MOCK_PY = make_fakebin()


def reset_env():
    try:
        re_.stop_egress_watchdog(disable_config=False)
    except Exception:
        pass
    try:
        re_.stop_egress(update_files=False, stop_watchdog=False)
    except Exception:
        pass
    shutil.rmtree(os.path.join(TMP, "region"), ignore_errors=True)
    os.environ["AUGUS_REGION_DIR"] = os.path.join(TMP, "region")
    for k in ("AUGUS_REGION_EGRESS_CHECK_URL", "AUGUS_REGION_TEST_ALLOW_NONROOT", "AUGUS_REGION_PORT",
              "FAKE_SSH_ARGS_LOG", "FAKE_WG_LOG", "FAKE_OPENVPN_LOG", "FAKE_NFT_ARGS_LOG",
              "FAKE_NFT_RULES_LOG", "FAKE_NFT_FAIL_FILE", "FAKE_NFT_DELETE_FAIL_FILE"):
        os.environ.pop(k, None)
    os.environ["PATH"] = os.pathsep.join([FAKEBIN] + [p for p in os.environ.get("PATH", "").split(os.pathsep)
                                                       if os.path.abspath(p or ".") != os.path.abspath(FAKEBIN)])
    os.environ["MOCK_NET_PY"] = MOCK_PY
    os.environ["FAKE_SSH_ARGS_LOG"] = os.path.join(TMP, "ssh_args.log")
    os.environ["FAKE_WG_LOG"] = os.path.join(TMP, "wg.log")
    os.environ["FAKE_OPENVPN_LOG"] = os.path.join(TMP, "openvpn.log")
    os.environ["FAKE_NFT_ARGS_LOG"] = os.path.join(TMP, "nft_args.log")
    os.environ["FAKE_NFT_RULES_LOG"] = os.path.join(TMP, "nft_rules.log")
    os.environ["FAKE_NFT_FAIL_FILE"] = os.path.join(TMP, "nft_apply_fail")
    os.environ["FAKE_NFT_DELETE_FAIL_FILE"] = os.path.join(TMP, "nft_delete_fail")
    for name in ("nft_args.log", "nft_rules.log", "wg.log", "ssh_args.log", "openvpn.log"):
        p = os.path.join(TMP, name)
        if os.path.exists(p):
            os.remove(p)
    for name in ("nft_apply_fail", "nft_delete_fail"):
        p = os.path.join(TMP, name)
        if os.path.exists(p):
            os.remove(p)
    re_.set_origin("hk")


def read_log(name):
    p = os.path.join(TMP, name)
    try:
        return open(p, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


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
        finally:
            try:
                re_.stop_egress_watchdog(disable_config=False)
            except Exception:
                pass
            try:
                re_.stop_egress(update_files=False, stop_watchdog=False)
            except Exception:
                pass
        return fn
    return deco


def write_wg_cfg(name="us-test"):
    path = os.path.join(TMP, name + ".conf")
    with open(path, "w", encoding="utf-8") as f:
        f.write("[Interface]\nPrivateKey = mock\nAddress = 10.0.0.2/32\n\n[Peer]\nPublicKey = mock\nEndpoint = 203.0.113.10:51820\nAllowedIPs = 0.0.0.0/0\n")
    return path


@test("Kill-Switch WireGuard: rules applied, status shows active, removed on stop, delete failure recoverable")
def t_killswitch_lifecycle():
    reset_env()
    os.environ["AUGUS_REGION_TEST_ALLOW_NONROOT"] = "1"
    geo = GeoServer({"/us": {"ip": "45.77.12.34", "country": "US", "city": "Los Angeles", "org": "MockVPN"}}).start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        path = write_wg_cfg()
        cfg = re_.configure_egress("wireguard", path, expect_country="US", expect_city="Los Angeles", killswitch=True)
        check(cfg["killswitch"] is True and cfg["expect_city"] == "洛杉矶" and cfg["expect_city_en"] == "Los Angeles", cfg)
        with open(os.path.join(TMP, "nft_args.log"), "w"):
            pass
        rt = re_.start_egress()
        rules = read_log("nft_rules.log")
        check("policy drop" in rules, rules)
        check('oifname "us-test" accept' in rules, rules)
        check("ip daddr 203.0.113.10 udp dport 51820 accept" in rules, rules)
        check((rt.get("killswitch") or {}).get("active") is True, rt)
        eg = re_.egress_status()
        check(eg["active"] and eg["scope"] == "system-tunnel" and eg["killswitch_active"], eg)
        check("Kill-Switch 已启用" in eg["note"], eg["note"])
        diag = re_.diagnose_egress(probe=False)
        check(diag["grade"] == "A", diag)
        # 规则生成器对 IPv6 endpoint 也正确使用 ip6
        rs6 = re_._killswitch_ruleset("tun0", [("2001:db8::1", 1194, "tcp")])
        check("ip6 daddr 2001:db8::1 tcp dport 1194 accept" in rs6, rs6)
        # 删除 nft 表失败：保留运行态并标记 tunnel_stopped，供手动重试，不假装已停止
        open(os.environ["FAKE_NFT_DELETE_FAIL_FILE"], "w").close()
        try:
            re_.stop_egress()
            raise AssertionError("stop should fail when nft delete fails")
        except re_.RegionError as exc:
            check("移除 Kill-Switch" in str(exc), exc)
        eg2 = re_.egress_status()
        check(eg2["active"] is False and eg2["stale"] is True, eg2)
        check(os.path.exists(re_.egress_runtime_file()), "runtime should be kept for retry")
        # 重试停止成功：再次移除表并清理运行态
        os.remove(os.environ["FAKE_NFT_DELETE_FAIL_FILE"])
        res = re_.stop_egress()
        check(res.get("stopped") is True, res)
        check(not os.path.exists(re_.egress_runtime_file()), "runtime should be cleared")
        check("delete table inet augus_egress" in read_log("nft_args.log"), read_log("nft_args.log"))
        check("down " + path in read_log("wg.log"), read_log("wg.log"))
    finally:
        geo.stop()


@test("Kill-Switch apply failure rolls back tunnel and clears runtime; only system tunnels allow it")
def t_killswitch_failure():
    reset_env()
    os.environ["AUGUS_REGION_TEST_ALLOW_NONROOT"] = "1"
    geo = GeoServer({"/us": {"ip": "45.77.12.34", "country": "US"}}).start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        try:
            re_.configure_egress("socks5", "127.0.0.1:1080", expect_country="US", killswitch=True)
            raise AssertionError("socks5 killswitch should be rejected")
        except re_.RegionError as exc:
            check("Kill-Switch 只支持" in str(exc), exc)
        path = write_wg_cfg("us-fail")
        re_.configure_egress("wireguard", path, expect_country="US", killswitch=True)
        open(os.environ["FAKE_NFT_FAIL_FILE"], "w").close()
        try:
            re_.start_egress()
            raise AssertionError("start should fail when nft fails")
        except re_.RegionError as exc:
            check("启动失败" in str(exc) or "Kill-Switch" in str(exc), exc)
        check(not os.path.exists(re_.egress_runtime_file()), "runtime must be cleared on rollback")
        eg = re_.egress_status()
        check(eg["configured"] and not eg["active"] and eg["stale"] is False, eg)
        check("down " + path in read_log("wg.log"), read_log("wg.log"))
    finally:
        geo.stop()


@test("City-level verification: mismatch fails, missing city fails, match passes, profile city gate enforces")
def t_city_verify():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US", "city": "New York", "org": "MockISP"}}).start()
    socks = Socks5Server().start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US", expect_city="Los Angeles")
        r1 = re_.verify_egress()
        check(not r1["ok"] and r1.get("expected_city"), r1)
        check("城市" in (r1.get("error") or ""), r1)
        # 接口未返回城市：设置城市校验时按失败关闭
        geo.payloads["/us"] = {"ip": "8.8.8.8", "country": "US"}
        r2 = re_.verify_egress()
        check(not r2["ok"] and "城市" in (r2.get("error") or ""), r2)
        # 城市匹配：通过并回传 city/org/latency
        geo.payloads["/us"] = {"ip": "8.8.8.8", "country": "US", "city": "Los Angeles", "org": "MockISP"}
        r3 = re_.verify_egress()
        check(r3["ok"] and r3["city"] == "Los Angeles" and r3["org"] == "MockISP", r3)
        check(r3.get("latency_ms") is not None, r3)
        # 模拟城市与配置城市不一致：运行前门禁拒绝
        prof_ny = re_.build_profile("us", "new-york")
        try:
            re_._require_egress_ready(prof_ny)
            raise AssertionError("profile city mismatch should be rejected")
        except re_.RegionError as exc:
            check("目标城市" in str(exc), exc)
        prof_la = re_.build_profile("us", "los-angeles")
        try:
            re_._require_egress_ready(prof_la)
            raise AssertionError("inactive egress should be rejected")
        except re_.RegionError as exc:
            check("未运行" in str(exc), exc)
    finally:
        socks.stop()
        geo.stop()


@test("Node profiles: private storage, redacted listing, active flag, use/delete, invalid names")
def t_profiles():
    reset_env()
    socks = Socks5Server().start()
    try:
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US",
                             expect_city="洛杉矶", username="alice", password="s3cret")
        info = re_.save_egress_profile("home-us")
        check(info["name"] == "home-us", info)
        pdir = re_.egress_profiles_dir()
        pfile = os.path.join(pdir, "home-us.json")
        check(oct(os.stat(pdir).st_mode & 0o777) == "0o700", oct(os.stat(pdir).st_mode))
        check(oct(os.stat(pfile).st_mode & 0o777) == "0o600", oct(os.stat(pfile).st_mode))
        lst = re_.list_egress_profiles()
        check(len(lst) == 1 and lst[0]["active"] is True and lst[0]["credentials_saved"] is True, lst)
        check("s3cret" not in json.dumps(lst, ensure_ascii=False), "password leaked in profile list")
        check(lst[0]["expect_city"] == "洛杉矶", lst)
        # 第二个档案
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="JP")
        re_.save_egress_profile("jp-node")
        lst2 = re_.list_egress_profiles()
        check({p["name"] for p in lst2} == {"home-us", "jp-node"}, lst2)
        check([p["name"] for p in lst2 if p["active"]] == ["jp-node"], lst2)
        # 载入档案
        cfg = re_.use_egress_profile("home-us", start=False)
        check(cfg["expect_country"] == "US" and cfg["expect_city"] == "洛杉矶", cfg)
        lst3 = re_.list_egress_profiles()
        check([p["name"] for p in lst3 if p["active"]] == ["home-us"], lst3)
        # 非法名 / 不存在 / 删除
        for bad in ("../x", "", "a b", "x" * 40):
            try:
                re_.save_egress_profile(bad)
                raise AssertionError("bad profile name should fail: %r" % bad)
            except re_.RegionError:
                pass
        try:
            re_.use_egress_profile("missing")
            raise AssertionError("missing profile should fail")
        except re_.RegionError:
            pass
        check(re_.delete_egress_profile("jp-node") is True, "delete")
        check({p["name"] for p in re_.list_egress_profiles()} == {"home-us"}, re_.list_egress_profiles())
    finally:
        socks.stop()


@test("recheck_egress: failure auto-stops tunnel and leaves fail-closed state")
def t_recheck_autostop():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"}}).start()
    socks = Socks5Server().start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US")
        re_.start_egress()
        check(re_.egress_status()["active"], "should start active")
        r0 = re_.recheck_egress(stop_on_fail=True)
        check(r0["ok"] is True and not r0.get("stopped_on_fail"), r0)
        geo.payloads["/us"] = {"ip": "8.8.8.8", "country": "CN"}
        r1 = re_.recheck_egress(stop_on_fail=True)
        check(r1["ok"] is False and r1.get("stopped_on_fail") is True, r1)
        check("已自动停止" in (r1.get("stop_reason") or ""), r1)
        eg = re_.egress_status()
        check(eg["configured"] is True and eg["active"] is False, eg)
        check(not os.path.exists(re_.egress_runtime_file()), "runtime should be removed")
        prof = re_.build_profile("us", "los-angeles")
        try:
            re_.require_egress_ready(prof)
            raise AssertionError("fail-closed gate should reject after auto-stop")
        except re_.RegionError as exc:
            check("未运行" in str(exc), exc)
    finally:
        socks.stop()
        geo.stop()


@test("diagnose_egress: grades for unconfigured / per-app proxy / warnings and tips")
def t_diagnose():
    reset_env()
    d0 = re_.diagnose_egress(probe=False)
    check(d0["configured"] is False and d0["grade"] == "—", d0)
    check(any("尚未配置" in w for w in d0["warnings"]), d0)
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US", "city": "Los Angeles"}}).start()
    socks = Socks5Server().start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US")
        re_.start_egress()
        d1 = re_.diagnose_egress(probe=True)
        check(d1["ok"] is True and d1["grade"] == "B" and d1["scope"] == "per-app-proxy", d1)
        joined = "\n".join(d1["warnings"])
        check("按应用代理" in joined and "城市级校验" in joined, joined)
        check(any("WireGuard / OpenVPN" in t for t in d1["recommendations"]), d1)
        # 离线体检复用最近一次校验结果
        d2 = re_.diagnose_egress(probe=False)
        check(d2["ok"] is True and d2["grade"] == "B", d2)
    finally:
        socks.stop()
        geo.stop()


@test("egress_watch_tick: periodic verify, auto-restart after disconnect, stop on verify failure, daemon start/stop")
def t_watchdog():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US"}}).start()
    socks = Socks5Server().start()
    os.environ["AUGUS_REGION_EGRESS_CHECK_URL"] = geo.url + "/us"
    try:
        re_.configure_egress("socks5", "127.0.0.1:%d" % socks.port, expect_country="US", auto_reconnect=True)
        re_.start_egress()
        t0 = re_.egress_watch_tick(verify_interval=9999)
        check(t0["ok"] and t0["action"] == "ok", t0)
        t1 = re_.egress_watch_tick(verify_interval=0.0001)
        check(t1["ok"] and t1["action"] == "verified" and t1["ip"] == "8.8.8.8", t1)
        # 模拟运行态丢失（进程退出）→ 自动重连
        re_.stop_egress(update_files=False, stop_watchdog=False)
        check(not re_.egress_status()["active"], "should be inactive")
        t2 = re_.egress_watch_tick(verify_interval=9999)
        check(t2["ok"] and t2["action"] == "restarted" and re_.egress_status()["active"], t2)
        # 周期复验失败 → 自动停隧道（保留守护配置等待重连）
        geo.payloads["/us"] = {"ip": "8.8.8.8", "country": "CN"}
        t3 = re_.egress_watch_tick(verify_interval=0.0001)
        check(t3["ok"] is False and t3["action"] == "stopped_verify_fail", t3)
        check(not re_.egress_status()["active"], "should be stopped after verify fail")
        eg = re_.egress_status()
        check(eg["auto_reconnect"] is True and eg["watchdog"]["auto_reconnect"] is True, eg)
        # 恢复出口后下轮 tick 自动重连
        geo.payloads["/us"] = {"ip": "8.8.8.8", "country": "US"}
        t4 = re_.egress_watch_tick(verify_interval=9999)
        check(t4["ok"] and t4["action"] == "restarted", t4)
        # 守护脚本：启动后台进程、写入 pid、状态 running、可停止
        st = re_.start_egress_watchdog(interval=5)
        check(st["running"] and st["pid"], st)
        time.sleep(0.3)
        wd = re_.egress_watchdog_status()
        check(wd["running"] and wd["pid"] == st["pid"] and wd["interval"] == 5, wd)
        stopped = re_.stop_egress_watchdog(disable_config=True)
        check(stopped is True, "watchdog should stop")
        time.sleep(0.2)
        wd2 = re_.egress_watchdog_status()
        check(wd2["running"] is False, wd2)
        check(re_.load_egress_config().get("auto_reconnect") is False, "disable_config should clear auto_reconnect")
    finally:
        socks.stop()
        geo.stop()


def run_cli(args, env_extra=None, timeout=25):
    env = os.environ.copy()
    env["HOME"] = HOME
    env["AUGUS_REGION_CATALOG"] = CATALOG
    env["AUGUS_REGION_EGRESS_TIMEOUT"] = "3.0"
    env["AUGUS_REGION_EGRESSD"] = EGRESSD
    env.pop("AUGUS_REGION_TEST_ALLOW_NONROOT", None)
    env["PATH"] = os.pathsep.join([FAKEBIN] + [p for p in env.get("PATH", "").split(os.pathsep)
                                               if os.path.abspath(p or ".") != os.path.abspath(FAKEBIN)])
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, CLI] + list(args), env=env, cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)


@test("CLI: set --city --up --auto-reconnect, doctor --json, profile save/list/use/delete, watchdog status/off")
def t_cli():
    reset_env()
    geo = GeoServer({"/us": {"ip": "8.8.8.8", "country": "US", "city": "Los Angeles", "org": "MockISP"}}).start()
    socks = Socks5Server().start()
    extra = {"AUGUS_REGION_EGRESS_CHECK_URL": geo.url + "/us", "AUGUS_REGION_TEST_ALLOW_NONROOT": "1"}
    try:
        r = run_cli(["egress", "set", "socks5", "127.0.0.1:%d" % socks.port, "--country", "US",
                     "--city", "洛杉矶", "--username", "alice", "--password", "s3cret",
                     "--up", "--auto-reconnect", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        data = json.loads(r.stdout)
        check(data["ok"] is True and data["egress"]["active"] is True, data)
        check(data["egress"]["expect_city"] == "洛杉矶" and data["egress"]["watchdog"]["running"] is True, data)
        check("s3cret" not in r.stdout, "password leaked in CLI output")
        r = run_cli(["egress", "doctor", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        diag = json.loads(r.stdout)
        check(diag["ok"] is True and diag["grade"] == "B" and diag["city_check"] is True, diag)
        r = run_cli(["egress", "profile", "save", "cli-us", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        check(json.loads(r.stdout)["profile"]["name"] == "cli-us", r.stdout)
        r = run_cli(["egress", "profile", "list", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        profs = json.loads(r.stdout)["profiles"]
        check(len(profs) == 1 and profs[0]["name"] == "cli-us" and profs[0]["active"] is True, profs)
        r = run_cli(["egress", "watchdog", "status", "--json"], extra)
        check(r.returncode == 0 and json.loads(r.stdout)["running"] is True, (r.stdout, r.stderr))
        r = run_cli(["egress", "watchdog", "off", "--json"], extra)
        check(r.returncode == 0 and json.loads(r.stdout)["stopped"] is True, (r.stdout, r.stderr))
        r = run_cli(["egress", "profile", "use", "cli-us", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        r = run_cli(["egress", "down", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        r = run_cli(["egress", "profile", "delete", "cli-us", "--json"], extra)
        check(r.returncode == 0, (r.stdout, r.stderr))
        r = run_cli(["egress", "status", "--json"], extra)
        st = json.loads(r.stdout)
        check(st["configured"] is True and st["active"] is False, st)
    finally:
        try:
            re_.stop_egress_watchdog(disable_config=False)
        except Exception:
            pass
        socks.stop()
        geo.stop()


@test("GUI stub: new controls, node config window saves profile and config, kind switching sensitivity")
def t_gui_advanced():
    reset_env()
    env = os.environ.copy()
    env["PYTHONPATH"] = GTK_STUB
    env["HOME"] = HOME
    env["AUGUS_REGION_CATALOG"] = CATALOG
    env["AUGUS_REGION_DIR"] = os.environ["AUGUS_REGION_DIR"]
    code = r'''
import importlib.machinery, importlib.util, os
sys_path = %r
p = %r
loader = importlib.machinery.SourceFileLoader("regiongui_adv", p)
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
re_ = m.re_
w = m.RegionWindow()
w.refresh_all()
for attr in ("btn_egress_config", "btn_egress_doctor", "btn_egress_watch", "profile_combo", "btn_profile_use"):
    assert hasattr(w, attr), attr
assert w.btn_egress_config.get_sensitive() is True
assert w.btn_egress_doctor.get_sensitive() is False
assert w.btn_egress_watch.get_sensitive() is False
assert "真实出口" in w.lbl_egress.get_text()
# 打开节点配置窗口
wnd = m.NodeConfigWindow(w, w._on_config_saved)
assert wnd.kind_combo.get_active_id() == "socks5"
assert wnd.ent_country.get_text() == ""
# 切到 wireguard 时 Kill-Switch 可勾选，切回 socks5 不可勾选
wnd.kind_combo._active = 3
wnd._on_kind_changed()
assert wnd.chk_killswitch.get_sensitive() is True, "wireguard should enable killswitch"
wnd.kind_combo._active = 0
wnd._on_kind_changed()
assert wnd.chk_killswitch.get_sensitive() is False, "socks5 should disable killswitch"
# 通过窗口保存节点与档案（不启动）
wnd.ent_endpoint.set_text("127.0.0.1:1080")
wnd.ent_country.set_text("US")
wnd.ent_city.set_text("洛杉矶")
wnd.ent_profile.set_text("gui-us")
wnd._save(False)
cfg = re_.load_egress_config()
assert cfg["kind"] == "socks5" and cfg["expect_country"] == "US" and cfg["expect_city"] == "洛杉矶", cfg
w.refresh_all()
assert w.btn_egress_doctor.get_sensitive() is True
assert w.btn_egress_watch.get_sensitive() is True
assert len(w.profile_combo._items) == 1 and w.profile_combo._items[0][0] == "gui-us"
assert "已配置" in w.lbl_egress.get_text() or "未运行" in w.lbl_egress.get_text(), w.lbl_egress.get_text()
print("GUI_ADV_OK")
''' % (ENGINE_DIR, GUI)
    r = subprocess.run([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
    check(r.returncode == 0 and "GUI_ADV_OK" in r.stdout, (r.stdout, r.stderr))


@test("Lingo: real egress intents parse into preview plans without executing, with honest notes")
def t_lingo():
    reset_env()
    env = os.environ.copy()
    env["PYTHONPATH"] = ENGINE_DIR
    env["AUGUS_REGION_DIR"] = os.environ["AUGUS_REGION_DIR"]
    env["AUGUS_LINGO_STATE"] = os.path.join(TMP, "lingo-state")
    code = r'''
import lingo_engine as le
cases = {
    "启动真实出口": ("egress.up", None),
    "断开真实出口": ("egress.down", None),
    "真实出口状态": ("egress.status", None),
    "校验真实出口": ("egress.verify", None),
    "节点体检": ("egress.doctor", None),
    "开启断线守护": ("egress.watchdog", "on"),
    "关闭断线守护": ("egress.watchdog", "off"),
    "断线守护状态": ("egress.watchdog", "status"),
}
for phrase, (kind, act) in cases.items():
    a = le.parse_part(phrase)
    assert isinstance(a, dict) and a.get("kind") == kind, (phrase, a)
    if act is not None:
        assert a.get("action") == act, (phrase, a)
p = le.preview("启动真实出口，然后节点体检")
assert p.get("ok") is True, p
kinds = [a["kind"] for a in p["plan"]["actions"]]
assert kinds == ["egress.up", "egress.doctor"], kinds
notes = "\n".join(p["plan"]["notes"])
assert "失败自动回滚关闭" in notes and "不会假装已出海" in notes, notes
assert le.preview("把地区切换到美国").get("ok") is True
print("LINGO_EGRESS_OK")
'''
    r = subprocess.run([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
    check(r.returncode == 0 and "LINGO_EGRESS_OK" in r.stdout, (r.stdout, r.stderr))


def main():
    print("=" * 56)
    if FAILS:
        print("FAILED %d / %d" % (len(FAILS), TOTAL))
        for name, exc in FAILS:
            print(" -", name, ":", exc)
        return 1
    print("ALL REGION EGRESS ADVANCED TESTS PASSED (%d)" % TOTAL)
    return 0


if __name__ == "__main__":
    rc = main()
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(rc)
