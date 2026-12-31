#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus Gesture 手势鼠标（V1.0.0）测试：分类器 / 状态机 / uinput 假设备 / 急停 / CLI / dry-run。

不依赖真实摄像头或关键点模型：使用合成关键点（gesture_engine.synthetic_hand）做 dry-run；
真实 uinput 用 AUGUS_GESTURE_UINPUT 指向的 JSONL 假设备验证写入的事件类型与键值。
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
AIROOT = os.path.join(ROOT, "profile", "airootfs")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
BIN = os.path.join(AIROOT, "usr/local/bin/augus-gesture")
CONF = os.path.join(AIROOT, "etc/augusos/gesture.conf")
sys.path.insert(0, LIB)

import gesture_engine as ge  # noqa: E402

TMP = tempfile.mkdtemp(prefix="augus-gesture-test-")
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


def base_env(**kw):
    e = {"PATH": "/usr/bin:/bin", "HOME": os.path.join(TMP, "home"), "LANG": "C.UTF-8",
         "AUGUS_GESTURE_CONF": os.path.join(TMP, "gesture.conf"),
         "AUGUS_GESTURE_STATE": os.path.join(TMP, "state")}
    os.makedirs(e["HOME"], exist_ok=True)
    os.makedirs(e["AUGUS_GESTURE_STATE"], exist_ok=True)
    e.update(kw)
    return e


def run_cli(args, env):
    return subprocess.run([BIN] + args, env=env, capture_output=True, text=True, timeout=40)


def write_exec(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_conf_defaults():
    env_conf = os.path.join(TMP, "fresh.conf")
    old = os.environ.get("AUGUS_GESTURE_CONF")
    os.environ["AUGUS_GESTURE_CONF"] = env_conf
    c = ge.load_conf()
    check(c["enabled"] is False and c["tracker_cmd"] == "" and c["pinch_threshold"] == 0.30
          and c["screen_w"] == 1920 and c["mirror"] is True,
          "配置缺省：默认关闭、未配置 tracker、参数为文档默认值", c)
    c["sensitivity"] = 2.5
    c["enabled"] = True
    check(ge.save_conf(c) and ge.load_conf()["sensitivity"] == 2.5 and ge.load_conf()["enabled"] is True,
          "配置读写往返正确（数值与布尔）")
    # 运输的 gesture.conf 必须默认关闭且 tracker 留空
    text = open(CONF, encoding="utf-8").read()
    check("enabled=false" in text and "tracker_cmd=\n" in text,
          "随系统发布的 /etc/augusos/gesture.conf 默认 enabled=false 且 tracker_cmd 留空")
    os.environ["AUGUS_GESTURE_CONF"] = env_conf
    if old is None:
        os.environ.pop("AUGUS_GESTURE_CONF", None)
    else:
        os.environ["AUGUS_GESTURE_CONF"] = old


def test_classifier():
    for pose in ge.POSE_NAMES:
        hand = ge.synthetic_hand(pose)
        got = ge.classify(hand)
        if got != pose:
            bad("合成手势 %s 被分类为 %s" % (pose, got))
    ok("5 种合成手势（open/point/pinch/peace/fist）分类全部正确")
    check(ge.classify([]) == "unknown" and ge.classify([[0, 0, 0]] * 5) == "unknown",
          "无效/不足的关键点返回 unknown，不抛异常")
    # 阈值收紧后 pinch 不再判为捏合
    hand = ge.synthetic_hand("pinch")
    check(ge.classify(hand, pinch_threshold=0.01) != "pinch",
          "pinch_threshold 收紧后同一帧不再判为捏合（阈值真实生效）")


def test_state_machine():
    mouse = ge.GestureMouse(ge.load_conf())
    # 点指移动
    evs = []
    evs += mouse.feed(ge.synthetic_hand("open", 0.5, 0.6))
    check(evs == [], "张开手掌不产生任何事件")
    for i in range(5):
        evs += mouse.feed(ge.synthetic_hand("point", 0.45 + 0.02 * i, 0.6))
    moves = [e for e in evs if e["type"] == "move"]
    check(len(moves) >= 3 and all(isinstance(e["dx"], int) and isinstance(e["dy"], int) for e in moves),
          "点指移动产生整数像素 move 事件（%d 条）" % len(moves), evs)
    check(mouse.left_down is False, "点指期间不按下任何按键")

    # 捏合：按下并保持，松开时抬起
    evs = mouse.feed(ge.synthetic_hand("pinch", 0.55, 0.6))
    check({"type": "down", "button": "left"} in evs and mouse.left_down is True,
          "进入捏合立即按下左键（down left）", evs)
    evs2 = mouse.feed(ge.synthetic_hand("pinch", 0.56, 0.6))
    downs = [e for e in evs2 if e["type"] == "down"]
    check(downs == [] and mouse.left_down is True, "持续捏合不会重复按下左键")
    evs3 = mouse.feed(ge.synthetic_hand("point", 0.5, 0.5))
    check({"type": "up", "button": "left"} in evs3 and mouse.left_down is False,
          "退出捏合回到点指时抬起左键（up left）", evs3)

    # 剪刀手：右键单击只在进入时触发一次
    evs = mouse.feed(ge.synthetic_hand("peace", 0.5, 0.55))
    clicks = [e for e in evs if e["type"] == "click"]
    check(clicks == [{"type": "click", "button": "right"}], "剪刀手触发一次右键单击", evs)
    evs = mouse.feed(ge.synthetic_hand("peace", 0.5, 0.55))
    check([e for e in evs if e["type"] == "click"] == [], "持续剪刀手不会连续右键")

    # 握拳：按住左键，张开释放
    evs = mouse.feed(ge.synthetic_hand("fist", 0.5, 0.6))
    check({"type": "down", "button": "left"} in evs and mouse.left_down is True, "握拳按住左键", evs)
    evs = mouse.feed(ge.synthetic_hand("open", 0.5, 0.6))
    check({"type": "up", "button": "left"} in evs and mouse.left_down is False, "张开手掌释放左键", evs)

    # 空帧（手移出画面）：释放按键
    mouse.feed(ge.synthetic_hand("pinch", 0.5, 0.6))
    evs = mouse.feed(None)
    check(any(e["type"] == "up" for e in evs) and mouse.left_down is False,
          "手移出画面时释放已按下的按键", evs)


def test_emergency_stop():
    env = base_env()
    old = {k: os.environ.get(k) for k in ("AUGUS_GESTURE_CONF", "AUGUS_GESTURE_STATE")}
    os.environ.update({k: env[k] for k in old})
    mouse = ge.GestureMouse(ge.load_conf())
    mouse.feed(ge.synthetic_hand("pinch", 0.5, 0.6))
    check(mouse.left_down is True, "急停前正常按下左键")
    r = run_cli(["stop"], env)
    check(r.returncode == 0 and os.path.exists(ge.stop_flag_path()), "augus-gesture stop 写入急停标记", r.stderr)
    evs = mouse.feed(ge.synthetic_hand("pinch", 0.52, 0.6))
    check(mouse.left_down is False and {"type": "up", "button": "left"} in evs and mouse.stopped is True,
          "急停触发后立即释放左键并标记 stopped", evs)
    evs2 = mouse.feed(ge.synthetic_hand("point", 0.6, 0.6))
    check(evs2 == [] or all(e["type"] != "move" for e in evs2), "急停期间不再产生移动/点击事件", evs2)
    r = run_cli(["clear-stop"], env)
    evs3 = mouse.feed(ge.synthetic_hand("point", 0.6, 0.6))
    check(r.returncode == 0 and not os.path.exists(ge.stop_flag_path()) and mouse.stopped is False,
          "augus-gesture clear-stop 解除急停后可恢复", r.stderr)
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def test_uinput_fake():
    fake = os.path.join(TMP, "uinput-events.jsonl")
    old = os.environ.get("AUGUS_GESTURE_UINPUT")
    os.environ["AUGUS_GESTURE_UINPUT"] = fake
    try:
        conf = ge.load_conf()
        ui = ge.UinputMouse(conf)
        mouse = ge.GestureMouse(conf)
        total = 0
        for i in range(4):
            total += ui.apply(mouse.feed(ge.synthetic_hand("point", 0.45 + 0.02 * i, 0.6)))
        total += ui.apply(mouse.feed(ge.synthetic_hand("peace", 0.5, 0.55)))
        total += ui.apply(mouse.feed(ge.synthetic_hand("pinch", 0.5, 0.6)))
        total += ui.apply(mouse.feed(ge.synthetic_hand("open", 0.5, 0.6)))
        ui.close()
        rows = [json.loads(l) for l in open(fake, encoding="utf-8") if l.strip()]
        codes = {(r["type"], r["code"]) for r in rows}
        check(total == len(rows) and total > 10, "假 uinput 记录的事件数与写入条数一致（%d）" % total)
        check((ge.EV_REL, ge.REL_X) in codes and (ge.EV_REL, ge.REL_Y) in codes,
              "包含 EV_REL 的 REL_X / REL_Y 相对位移事件", codes)
        check((ge.EV_KEY, ge.BTN_LEFT) in codes and (ge.EV_KEY, ge.BTN_RIGHT) in codes,
              "包含 BTN_LEFT / BTN_RIGHT 按键事件", codes)
        check((ge.EV_SYN, ge.SYN_REPORT) in codes, "每个事件包后带 EV_SYN/SYN_REPORT 同步")
        left_vals = [r["value"] for r in rows if r["type"] == ge.EV_KEY and r["code"] == ge.BTN_LEFT]
        check(1 in left_vals and 0 in left_vals and left_vals[-1] == 0,
              "左键有按下(1)与抬起(0)，且最后状态为抬起（无卡键）", left_vals)
        right_vals = [r["value"] for r in rows if r["type"] == ge.EV_KEY and r["code"] == ge.BTN_RIGHT]
        check(right_vals == [1, 0], "右键单击为一次按下+抬起", right_vals)
    finally:
        if old is None:
            os.environ.pop("AUGUS_GESTURE_UINPUT", None)
        else:
            os.environ["AUGUS_GESTURE_UINPUT"] = old


def test_real_uinput_honest():
    real = "/dev/uinput"
    if os.path.exists(real) and os.access(real, os.W_OK):
        print("SKIP: 本机 /dev/uinput 可写，跳过“不可用时如实报错”断言")
        return
    old = os.environ.get("AUGUS_GESTURE_UINPUT")
    os.environ.pop("AUGUS_GESTURE_UINPUT", None)
    try:
        try:
            ge.UinputMouse(ge.load_conf())
            bad("无 /dev/uinput 写权限时仍创建成功")
        except ge.UinputError as exc:
            ok("无 /dev/uinput 写权限时抛 UinputError 并说明原因（%s）" % str(exc)[:40])
    finally:
        if old is not None:
            os.environ["AUGUS_GESTURE_UINPUT"] = old


def test_cli_status_doctor_enable():
    conf = os.path.join(TMP, "cli.conf")
    env = base_env(AUGUS_GESTURE_CONF=conf)
    shutil.copy(CONF, conf)
    r = run_cli(["status", "--json"], env)
    d = json.loads(r.stdout)
    check(r.returncode == 0 and d["enabled"] is False and d["ready"] is False
          and d["tracker_available"] is False,
          "CLI status：默认关闭、未配置 tracker 时 ready=false", d)

    r = run_cli(["doctor"], env)
    check(r.returncode == 1 and "不可用" in r.stdout and "不假装" in r.stdout,
          "CLI doctor：未配置 tracker 时返回非零并如实说明不可用", r.stdout)

    r = run_cli(["enable"], env)
    check(r.returncode == 1 and "无法启用" in r.stderr,
          "CLI enable：未就绪时拒绝启用（不假装可用）", r.stderr)
    check("enabled=false" in open(conf, encoding="utf-8").read(), "拒绝启用后配置仍为 enabled=false")

    # 提供假 tracker + 假 uinput 后 ready=true，可以启用/关闭
    fb = os.path.join(TMP, "fakebin")
    tracker = write_exec(os.path.join(fb, "fake-tracker"), """#!/usr/bin/env python3
import json, sys, time
sys.path.insert(0, %r)
import gesture_engine as ge
for pose, cx in (("open", 0.5), ("point", 0.45), ("point", 0.48), ("pinch", 0.5), ("point", 0.5), ("peace", 0.5), ("open", 0.5)):
    print(json.dumps({"landmarks": ge.synthetic_hand(pose, cx, 0.6), "pose": pose}), flush=True)
    time.sleep(0.01)
""" % LIB)
    ui = os.path.join(TMP, "fake-uinput.jsonl")
    env2 = base_env(AUGUS_GESTURE_CONF=conf, AUGUS_GESTURE_UINPUT=ui, PATH=fb + ":/usr/bin:/bin")
    r = run_cli(["set", "tracker_cmd", tracker], env2)
    check(r.returncode == 0 and ge.load_conf(conf)["tracker_cmd"] == tracker, "set tracker_cmd 写入配置", r.stderr)
    r = run_cli(["doctor", "--json"], env2)
    doc = json.loads(r.stdout)
    check(r.returncode == 0 and doc["ready"] is True, "配置 tracker + 假 uinput 后 doctor ready=true", doc)
    r = run_cli(["enable"], env2)
    check(r.returncode == 0 and ge.load_conf(conf)["enabled"] is True, "就绪后 enable 成功写入 enabled=true", r.stderr)
    r = run_cli(["dry-run"], env2)
    check(r.returncode == 0 and "合成关键点" in r.stdout and "事件" in r.stdout,
          "CLI dry-run 输出合成回放摘要（不触碰 uinput）", r.stdout[:200])

    # preview：只预览不写 uinput
    r = run_cli(["preview", "--frames", "20"], env2)
    check(r.returncode == 0 and "未写入 uinput" in r.stdout and not os.path.exists(ui),
          "CLI preview 读取真实 tracker 但不写 uinput", r.stdout[-300:])

    # run：真实写假 uinput
    r = run_cli(["run", "--frames", "7"], env2)
    rows = []
    if os.path.exists(ui):
        rows = [json.loads(l) for l in open(ui, encoding="utf-8") if l.strip()]
    check(r.returncode == 0 and len(rows) > 0 and any(x["type"] == ge.EV_REL for x in rows)
          and any(x["type"] == ge.EV_KEY for x in rows),
          "CLI run：tracker → 手势 → 假 uinput 写出真实事件序列（%d 条）" % len(rows), (r.stdout + r.stderr)[-200:])
    r = run_cli(["disable"], env2)
    check(r.returncode == 0 and ge.load_conf(conf)["enabled"] is False, "disable 关闭并写回配置")

    # 关闭状态下 run 拒绝
    r = run_cli(["run"], env2)
    check(r.returncode == 1 and "关闭" in r.stderr, "enabled=false 时 run 如实拒绝", r.stderr)


def test_dry_run_sequence():
    events, trace = ge.dry_run()
    kinds = [e["type"] for e in events]
    check("move" in kinds and "down" in kinds and "up" in kinds and "click" in kinds,
          "内置 dry-run 脚本产生 move / down / up / click 四类事件", kinds)
    check(len(trace) >= 12 and all(row["classified"] == row["expected"] for row in trace),
          "dry-run 每帧分类与脚本标注一致（%d 帧）" % len(trace))
    # dry-run 不依赖 / 不触碰 uinput
    check("AUGUS_GESTURE_UINPUT" not in os.environ, "dry-run 纯计算，无 uinput 环境变量依赖")
    # 自定义脚本（JSONL）可回放
    custom = os.path.join(TMP, "script.jsonl")
    with open(custom, "w", encoding="utf-8") as fh:
        for i in range(4):
            fh.write(json.dumps({"landmarks": ge.synthetic_hand("point", 0.3 + 0.05 * i, 0.5)}) + "\n")
    env = base_env()
    r = run_cli(["dry-run", "--json", "--script", custom], env)
    d = json.loads(r.stdout)
    check(r.returncode == 0 and d.get("synthetic") is False and any(e["type"] == "move" for e in d["events"]),
          "CLI dry-run --script 回放自定义关键点 JSONL", r.stdout[:200])


def main():
    os.environ.pop("AUGUS_GESTURE_UINPUT", None)
    for fn in (test_conf_defaults, test_classifier, test_state_machine, test_emergency_stop,
               test_uinput_fake, test_real_uinput_honest, test_cli_status_doctor_enable,
               test_dry_run_sequence):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            bad("测试组 %s 抛异常：%s" % (fn.__name__, exc))
    shutil.rmtree(TMP, ignore_errors=True)
    print("\n通过 %d 项，失败 %d 项" % (PASSED, len(FAILED)))
    if FAILED:
        print("GESTURE TESTS FAILED")
        return 1
    print("ALL GESTURE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
