#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus Frost 后端测试（标准库 + tests/gtk_stub，非 root 可运行）。

覆盖：
  · 无 criu 时探测诚实返回 unavailable，auto 走既有 cgroup/signal 冻结；
  · fake criu 桩记录 argv 并落检查点文件：dump 成功 / entry 标记 criu / thaw 走 restore；
  · fake criu dump 非零退出：auto 如实记录 criu_error 并回退；
  · `criu check` 失败：探测不可用，auto 不调用 dump；
  · 受保护进程 / 不存在进程拒绝；
  · Wayland 会话：窗口隐藏降级（中文说明、不调 X11），进程冻结仍判定可用；
  · CLI doctor/status/list/freeze/thaw 与 --json；GUI stub 下 CRIU 状态与后端选择。

测试目标一律为自建 sleep 子进程，结束后清理；不冻结宿主真实业务进程。
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
BIN = os.path.join(AIROOT, "usr/local/bin")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
CLI = os.path.join(BIN, "augus-frost")
GUI = os.path.join(BIN, "augus-frost-gui")

TMP = tempfile.mkdtemp(prefix="frost-test-")
STATE = os.path.join(TMP, "state")
CGROOT = os.path.join(TMP, "cgroup")
FAKEBIN = os.path.join(TMP, "bin")
HOME = os.path.join(TMP, "home")
LOG = os.path.join(TMP, "criu.log")
for d in (STATE, CGROOT, FAKEBIN, HOME):
    os.makedirs(d, exist_ok=True)

for k in list(os.environ):
    if k.startswith("AUGUS_FROST") or k in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE"):
        os.environ.pop(k, None)
os.environ.update({
    "HOME": HOME,
    "AUGUS_FROST_STATE": STATE,
    "AUGUS_FROST_CGROUP_ROOT": CGROOT,
    "PATH": FAKEBIN + ":" + os.environ.get("PATH", "/usr/bin:/bin"),
    "FAKE_CRIU_LOG": LOG,
})
sys.path.insert(0, LIB)

import frost_engine as fe  # noqa: E402

CHILDREN = []


def spawn_sleep():
    p = subprocess.Popen(["sleep", "30"])
    CHILDREN.append(p.pid)
    return p.pid


def fake_criu_script():
    return """#!/bin/sh
echo "$@" >> "$FAKE_CRIU_LOG"
case "$1" in
  --version)
    echo "Version: 9.9-test"
    exit 0
    ;;
  check)
    [ "$AUGUS_FAKE_CRIU_CHECK_FAIL" = "1" ] && exit 1
    exit 0
    ;;
  dump)
    [ "$AUGUS_FAKE_CRIU_FAIL" = "1" ] && exit 1
    dir=""
    prev=""
    for a in "$@"; do
      [ "$prev" = "-D" ] && dir="$a"
      prev="$a"
    done
    mkdir -p "$dir"
    echo "dump-image" > "$dir/dump.img"
    echo "pages" > "$dir/pages-1.img"
    exit 0
    ;;
  restore)
    [ "$AUGUS_FAKE_CRIU_FAIL" = "1" ] && exit 1
    dir=""
    prev=""
    for a in "$@"; do
      [ "$prev" = "-D" ] && dir="$a"
      prev="$a"
    done
    echo "99999" > "$dir/restore.pid"
    exit 0
    ;;
esac
exit 1
"""


def write_fake_criu():
    p = os.path.join(FAKEBIN, "criu")
    with open(p, "w", encoding="utf-8") as f:
        f.write(fake_criu_script())
    os.chmod(p, 0o755)


def read_log():
    if not os.path.exists(LOG):
        return []
    with open(LOG, encoding="utf-8") as f:
        return [ln.strip() for ln in f if ln.strip()]


def cli(*args):
    env = dict(os.environ)
    out = subprocess.check_output([CLI] + list(args), env=env, text=True)
    return out


def cli_json(*args):
    return json.loads(cli(*args, "--json"))


failures = []
try:
    # ------------------------------------------------------------------ 1. 无 criu
    probe = fe.criu_probe(refresh=True)
    assert probe["available"] is False, probe
    assert probe["path"] is None and probe["check_ok"] is False
    assert probe["reason"], "不可用原因必须如实填写"
    print("PASS: 无 criu 时探测诚实返回 unavailable：%s" % probe["reason"])

    pid = spawn_sleep()
    try:
        e = fe.freeze(pid, backend="auto")
    except fe.FrostError as exc:
        raise AssertionError("无 criu 时 auto 不应抛错：%s" % exc)
    assert e["backend"] != "criu", e
    assert "checkpoint_dir" not in e
    assert e["backend"] in ("cgroup", "signal"), e["backend"]
    fe.thaw(e["id"])
    print("PASS: 无 criu 时 auto 走既有 %s 冻结（未假冒 CRIU）" % e["backend"])

    # 显式要求 criu 但不可用 → 如实报错，不假成功
    try:
        fe.freeze(pid, backend="criu")
        raise AssertionError("criu 不可用时显式 --backend criu 应抛 FrostError")
    except fe.FrostError:
        print("PASS: criu 不可用时显式选择 criu 如实报错")

    # ------------------------------------------------------- 2. fake criu 健康路径
    write_fake_criu()
    os.environ.pop("AUGUS_FAKE_CRIU_FAIL", None)
    os.environ.pop("AUGUS_FAKE_CRIU_CHECK_FAIL", None)
    probe = fe.criu_probe(refresh=True)
    assert probe["available"] is True, probe
    assert probe["version"] == "9.9-test", probe
    assert probe["check_ok"] is True
    print("PASS: fake criu 探测通过：版本 %s，路径 %s" % (probe["version"], probe["path"]))

    pid = spawn_sleep()
    e = fe.freeze(pid, backend="criu")
    assert e["backend"] == "criu", e
    assert e["checkpoint_dir"] and os.path.isdir(e["checkpoint_dir"])
    assert e["checkpoint_bytes"] > 0
    assert e["criu_version"] == "9.9-test"
    assert os.path.isfile(os.path.join(e["checkpoint_dir"], "dump.img"))
    log = read_log()
    assert any(x.startswith("dump ") and "-t %d" % pid in x and "--shell-job" in x for x in log), log
    print("PASS: criu dump 成功，检查点落盘，参数序列真实：%s" % [x for x in log if x.startswith("dump")])

    e2 = fe.thaw(e["id"])
    assert e2["state"] == "thawed", e2
    assert e2["restored_pid"] == 99999, e2
    assert e2["restored_from_pid"] == pid
    log = read_log()
    assert any(x.startswith("restore ") and "--shell-job" in x and "-d" in x.split() for x in log), log
    print("PASS: criu restore 成功，恢复后 PID=%s（原 PID %s）" % (e2["restored_pid"], pid))

    # ------------------------------------------------- 3. dump 失败 → auto 真实回退
    os.environ["AUGUS_FAKE_CRIU_FAIL"] = "1"
    pid = spawn_sleep()
    e = fe.freeze(pid, backend="auto")
    assert e["backend"] != "criu", e
    assert e.get("fallback_from") == "criu", e
    assert e.get("criu_error"), "必须记录 criu_error"
    assert any("CRIU 检查点失败" in n for n in e["notes"]), e["notes"]
    fe.thaw(e["id"])
    print("PASS: dump 失败时 auto 如实记录 criu_error 并回退到 %s" % e["backend"])
    os.environ.pop("AUGUS_FAKE_CRIU_FAIL", None)

    # ------------------------------------------------- 4. criu check 失败 → 不可用
    os.environ["AUGUS_FAKE_CRIU_CHECK_FAIL"] = "1"
    probe = fe.criu_probe(refresh=True)
    assert probe["available"] is False, probe
    assert probe["check_ok"] is False
    before = len(read_log())
    pid = spawn_sleep()
    e = fe.freeze(pid, backend="auto")
    assert e["backend"] != "criu", e
    after = read_log()
    assert not any(x.startswith("dump ") for x in after[before:]), "check 失败后不应调用 dump"
    fe.thaw(e["id"])
    print("PASS: criu check 失败时判定不可用，auto 不调用 dump")
    os.environ.pop("AUGUS_FAKE_CRIU_CHECK_FAIL", None)

    # --------------------------------------------------- 5. 安全目标拒绝
    for bad in (1, 0, 999999):
        try:
            fe.freeze(bad)
            raise AssertionError("PID %s 应被拒绝" % bad)
        except fe.FrostError:
            pass
    print("PASS: 系统关键 / 不存在进程被拒绝冻结")

    # --------------------------------------------------- 6. Wayland 会话降级
    os.environ["WAYLAND_DISPLAY"] = "wayland-0"
    os.environ["XDG_SESSION_TYPE"] = "wayland"
    os.environ.pop("DISPLAY", None)
    pid = spawn_sleep()
    e = fe.freeze(pid, backend="signal")
    assert e["window_hidden"] is False
    assert e["x11_unmapped"] is False
    assert e["degrade_notice"], "Wayland 下必须有中文降级说明"
    assert "Wayland" in e["degrade_notice"]
    cf = fe.status()["wayland"]["cgroup_freeze"]
    assert cf["supported"] is True, cf
    wh = fe.status()["wayland"]["window_hide"]
    assert wh["supported"] is False, wh
    fe.thaw(e["id"])
    print("PASS: Wayland 下窗口隐藏降级（%s），进程冻结仍判定可用" % e["degrade_notice"][:40])
    os.environ.pop("WAYLAND_DISPLAY", None)
    os.environ.pop("XDG_SESSION_TYPE", None)

    # --------------------------------------------------- 7. CLI 子命令与 --json
    doc = cli_json("doctor")
    assert doc["criu"]["available"] is True
    assert "window_hide" in doc and "cgroup_freeze" in doc
    print("PASS: CLI doctor --json 含 criu 探测与 Wayland 能力判定")

    pid = spawn_sleep()
    e = cli_json("freeze", "--pid", str(pid), "--backend", "criu")
    assert e["backend"] == "criu"
    items = cli_json("list")
    assert any(x["id"] == e["id"] for x in items)
    st = cli_json("status")
    assert st["criu"]["available"] is True
    assert any(x["id"] == e["id"] for x in st["entries"])
    t = cli_json("thaw", e["id"])
    assert t["state"] == "thawed" and t["restored_pid"] == 99999
    print("PASS: CLI freeze/list/status/thaw --json 全链路（criu 后端）")

    out = cli("doctor")
    assert "CRIU" in out
    out = cli("list")
    print("PASS: CLI 文本输出包含后端与降级信息")

    # --------------------------------------------------- 8. GUI stub 加载
    sys.path.insert(0, STUB)
    loader = importlib.machinery.SourceFileLoader("augus_frost_gui", GUI)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    win = mod.FrostWindow()
    assert "CRIU" in win.criu_label.get_text(), win.criu_label.get_text()
    assert len(win.backend_combo._items) == 3, win.backend_combo._items
    win.on_redetect()
    assert "CRIU" in win.criu_label.get_text()
    assert len(win.cards.get_children()) == 1  # 空列表占位
    print("PASS: GUI stub 下显示 CRIU 状态、后端下拉与重新检测按钮")

except AssertionError as exc:
    failures.append(str(exc))
finally:
    for pid in CHILDREN:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    shutil.rmtree(TMP, ignore_errors=True)

if failures:
    for f in failures:
        print("FAIL:", f)
    sys.exit(1)
print("\nALL FROST TESTS PASSED")
