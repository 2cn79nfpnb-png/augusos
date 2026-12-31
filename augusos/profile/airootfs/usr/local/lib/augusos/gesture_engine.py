#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus Gesture 手势鼠标引擎（V1.0.0）。

把摄像头前的手部关键点变成鼠标事件：
  关键点源（本地 tracker 进程，JSON 行协议）
      → 手势分类（点指 / 捏合 / 剪刀手 / 握拳 / 张开）
      → 状态机（移动 / 左键按住与松开 / 右键单击 / 紧急停止）
      → uinput 虚拟鼠标（/dev/uinput）或测试用假 uinput（JSONL 记录）

诚实边界：
  · 默认关闭（/etc/augusos/gesture.conf enabled=false），必须显式 enable 才工作。
  · 本仓库不包含关键点模型与摄像头采集器：需要在配置里指定本机可用的本地 tracker 命令
    （tracker_cmd，输出 21 个手部关键点的 JSON 行，格式见下）。未配置 / 找不到时 doctor
    与 enable 如实报告「不可用」，不假装能识别手势。
  · uinput 需要 /dev/uinput 写权限（root 或 uinput 组）；不可用时如实报错。
  · 急停：写入 STOP 文件（augus-gesture stop）或向进程发 SIGINT/SIGTERM，立即释放按键并停用。

tracker JSON 行协议（每行一帧）：
  {"landmarks": [[x, y, z], ... 21 个点 ...]}
  坐标与 MediaPipe Hands 一致：0=手腕，4=拇指尖，8=食指尖，12=中指尖，16=无名指尖，20=小指尖，
  5/9/13/17 为对应掌指关节，6/10/14/18 为近端指间关节；x、y 归一化到 [0,1]（y 向下），z 相对深度。
"""
from __future__ import annotations

import datetime
import fcntl
import json
import math
import os
import shutil
import signal
import struct
import subprocess
import sys
import time

APP_NAME = "Augus Gesture"
VERSION = "V1.0.0"

DEFAULT_CONF = "/etc/augusos/gesture.conf"
DEFAULT_STATE_DIR = "/run/augusos/gesture"
ROOT_CONF = "/etc/augusos/gesture.conf"

CONFIG_SPEC = {
    "enabled": ("bool", False),
    "tracker_cmd": ("str", ""),        # 例: /usr/local/bin/augus-hand-tracker（本地关键点模型进程）
    "uinput_device": ("str", "/dev/uinput"),
    "sensitivity": ("float", 1.6),     # 光标速度倍率（1.0~4.0）
    "smoothing": ("float", 0.45),      # 指数平滑系数（0.1~0.9，越大越跟手但越抖）
    "deadzone": ("int", 1),            # 光标位移死区（像素）
    "pinch_threshold": ("float", 0.30),  # 捏合距离阈值（相对手掌尺寸）
    "mirror": ("bool", True),          # 镜像（摄像头画面左右翻转）
    "screen_w": ("int", 1920),
    "screen_h": ("int", 1080),
}

# ---- Linux input 常量（uinput 虚拟鼠标）--------------------------------------
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566

EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
SYN_REPORT = 0x00
REL_X = 0x00
REL_Y = 0x01
BTN_LEFT = 0x110
BTN_RIGHT = 0x111


class GestureError(Exception):
    pass


class UinputError(GestureError):
    pass


# ---------------------------------------------------------------------------
# 配置与路径
# ---------------------------------------------------------------------------
def conf_path():
    return os.environ.get("AUGUS_GESTURE_CONF") or DEFAULT_CONF


def state_dir():
    return os.environ.get("AUGUS_GESTURE_STATE") or DEFAULT_STATE_DIR


def stop_flag_path():
    return os.path.join(state_dir(), "STOP")


def _parse_bool(v):
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def load_conf(path=None):
    path = path or conf_path()
    raw = {}
    try:
        for line in open(path, encoding="utf-8"):
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            raw[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    conf = {}
    for k, (typ, default) in CONFIG_SPEC.items():
        if k not in raw:
            conf[k] = default
            continue
        try:
            if typ == "bool":
                conf[k] = _parse_bool(raw[k])
            elif typ == "int":
                conf[k] = int(raw[k])
            elif typ == "float":
                conf[k] = float(raw[k])
            else:
                conf[k] = raw[k]
        except ValueError:
            conf[k] = default
    return conf


def save_conf(conf, path=None):
    path = path or conf_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("# Augus OS 27 January —— Augus Gesture 手势鼠标（默认关闭）\n")
            fh.write("# tracker_cmd = 本机手部关键点 tracker 命令；留空表示未配置（不可用）\n")
            for k in CONFIG_SPEC:
                v = conf.get(k, CONFIG_SPEC[k][1])
                if isinstance(v, bool):
                    v = "true" if v else "false"
                fh.write("%s=%s\n" % (k, v))
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _which(cmd):
    if not cmd:
        return ""
    if os.path.isabs(cmd):
        return cmd if os.path.isfile(cmd) and os.access(cmd, os.X_OK) else ""
    return shutil.which(cmd) or ""


def tracker_available(conf=None):
    conf = conf or load_conf()
    return bool(_which(conf.get("tracker_cmd", "")))


def uinput_available(conf=None):
    conf = conf or load_conf()
    if os.environ.get("AUGUS_GESTURE_UINPUT"):
        return True, "测试假 uinput：%s" % os.environ["AUGUS_GESTURE_UINPUT"]
    dev = conf.get("uinput_device", "/dev/uinput")
    if os.path.exists(dev) and os.access(dev, os.W_OK):
        return True, dev
    return False, "无法写入 %s（需要 root 或 uinput 组权限）" % dev


# ---------------------------------------------------------------------------
# 手势分类（纯几何，基于 21 个关键点）
# ---------------------------------------------------------------------------
def _dist(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2)


def _palm_size(hand):
    return max(_dist(hand[0], hand[9]), 1e-6)


def fingers_extended(hand):
    """返回 (index, middle, ring, pinky, thumb) 是否伸直（基于指尖相对近端指间关节到腕的距离）。"""
    out = []
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        out.append(_dist(hand[tip], hand[0]) > _dist(hand[pip], hand[0]) * 1.15)
    thumb = _dist(hand[4], hand[0]) > _dist(hand[2], hand[0]) * 1.25
    out.append(thumb)
    return tuple(out)


def classify(hand, pinch_threshold=0.30):
    """把 21 个关键点分类为 open / point / pinch / peace / fist / unknown。"""
    if not hand or len(hand) < 21:
        return "unknown"
    palm = _palm_size(hand)
    if _dist(hand[4], hand[8]) < pinch_threshold * palm:
        return "pinch"
    index, middle, ring, pinky, _thumb = fingers_extended(hand)
    if index and middle and not ring and not pinky:
        return "peace"
    if index and not middle and not ring and not pinky:
        return "point"
    if not (index or middle or ring or pinky):
        return "fist"
    if index and middle and ring and pinky:
        return "open"
    return "unknown"


# ---------------------------------------------------------------------------
# 状态机：关键点序列 → 鼠标事件
# ---------------------------------------------------------------------------
class GestureMouse:
    """把逐帧关键点变成鼠标事件。

    事件形状：
      {"type": "move",  "dx": int, "dy": int}
      {"type": "down",  "button": "left"}
      {"type": "up",    "button": "left"}
      {"type": "click", "button": "right"}
    规则：
      · 点指（只伸食指）：移动光标（食指尖位置）
      · 捏合（拇指+食指）：按住左键并继续跟随移动；松开捏合即释放（按住期间没移动=单击）
      · 剪刀手（食指+中指）：右键单击（仅在进入该手势的那一帧触发一次）
      · 握拳：按住左键（不移动）；张开或其它手势时释放
      · 急停（STOP 文件）：立即释放所有按键并停用，直到 clear_stop()
    """

    def __init__(self, conf=None):
        self.conf = conf or load_conf()
        self.screen_w = int(self.conf.get("screen_w", 1920))
        self.screen_h = int(self.conf.get("screen_h", 1080))
        self.sensitivity = float(self.conf.get("sensitivity", 1.6))
        self.smoothing = min(0.95, max(0.05, float(self.conf.get("smoothing", 0.45))))
        self.deadzone = int(self.conf.get("deadzone", 1))
        self.pinch_threshold = float(self.conf.get("pinch_threshold", 0.30))
        self.mirror = bool(self.conf.get("mirror", True))
        self.pose = None
        self.left_down = False
        self.last_pt = None
        self.smooth = None
        self.accum_x = 0.0
        self.accum_y = 0.0
        self.pinch_moved = False
        self.total_events = 0
        self.last_pose = "unknown"
        self.stopped = False

    # ---- 内部 ----
    def _pointer(self, hand, pose):
        """当前手势的指针对应位置（归一化坐标）。"""
        if pose in ("point", "peace"):
            return hand[8][0], hand[8][1]
        if pose == "pinch":
            return (hand[4][0] + hand[8][0]) / 2.0, (hand[4][1] + hand[8][1]) / 2.0
        return None

    def _release_left(self, events):
        if self.left_down:
            self.left_down = False
            events.append({"type": "up", "button": "left"})

    def _press_left(self, events):
        if not self.left_down:
            self.left_down = True
            events.append({"type": "down", "button": "left"})

    # ---- 对外 ----
    def stop_requested(self):
        return os.path.exists(stop_flag_path())

    def clear_stop(self):
        try:
            os.remove(stop_flag_path())
        except OSError:
            pass
        self.stopped = False

    def feed(self, landmarks):
        events = []
        hand = landmarks
        if not hand or len(hand) < 21:
            self._release_left(events)
            self.pose = None
            self.last_pt = None
            self.last_pose = "unknown"
            self._count(events)
            return events
        if self.stop_requested():
            self._release_left(events)
            self.stopped = True
            self.last_pose = "stopped"
            self._count(events)
            return events
        self.stopped = False
        pose = classify(hand, self.pinch_threshold)
        prev = self.pose
        pt = self._pointer(hand, pose)

        # 光标移动（点指 / 捏合 / 剪刀手 跟随食指尖）
        if pt is not None and pose in ("point", "pinch", "peace"):
            px, py = pt[0], pt[1]
            if self.mirror:
                px = 1.0 - px
            if self.last_pt is None:
                self.smooth = (px, py)
            else:
                sx = self.smooth[0] + (px - self.smooth[0]) * self.smoothing
                sy = self.smooth[1] + (py - self.smooth[1]) * self.smoothing
                raw_dx = (sx - self.smooth[0]) * self.screen_w * self.sensitivity
                raw_dy = (sy - self.smooth[1]) * self.screen_h * self.sensitivity
                self.smooth = (sx, sy)
                self.accum_x += raw_dx
                self.accum_y += raw_dy
                dx = int(self.accum_x)
                dy = int(self.accum_y)
                if abs(dx) >= self.deadzone or abs(dy) >= self.deadzone:
                    self.accum_x -= dx
                    self.accum_y -= dy
                    if dx or dy:
                        events.append({"type": "move", "dx": dx, "dy": dy})
                        if self.left_down:
                            self.pinch_moved = True
            self.last_pt = pt
        else:
            self.last_pt = None
            self.smooth = None
            self.accum_x = self.accum_y = 0.0

        # 按键状态机
        if pose == "pinch":
            if prev != "pinch":
                self.pinch_moved = False
            self._press_left(events)
            self.pose = pose
        elif pose == "fist":
            if prev != "fist":
                self._press_left(events)
            self.pose = pose
        elif pose in ("point", "peace"):
            if prev in ("pinch", "fist"):
                self._release_left(events)
            if pose == "peace" and prev != "peace":
                events.append({"type": "click", "button": "right"})
            self.pose = pose
        else:  # open / unknown
            self._release_left(events)
            self.pose = pose

        self.last_pose = pose
        self._count(events)
        return events

    def _count(self, events):
        self.total_events += len(events)

    def release_all(self):
        events = []
        self._release_left(events)
        self.pose = None
        self.last_pt = None
        self.smooth = None
        self._count(events)
        return events

    def status(self):
        return {
            "pose": self.last_pose, "left_down": self.left_down, "stopped": self.stopped,
            "total_events": self.total_events,
        }


# ---------------------------------------------------------------------------
# uinput 虚拟鼠标
# ---------------------------------------------------------------------------
class UinputMouse:
    """Linux uinput 虚拟鼠标（EV_REL + BTN_LEFT/BTN_RIGHT）。

    AUGUS_GESTURE_UINPUT 指向文件路径时进入「测试假 uinput」：事件以 JSON 行追加到该文件，
    不做任何 ioctl，也不触碰 /dev/uinput；用于无 root 的自动化测试。
    """

    EVENT_FMT = "llHHi"
    EVENT_STRUCT = struct.Struct(EVENT_FMT)  # timeval(2×long) + type + code + value = 24 字节（64 位）

    def __init__(self, conf=None):
        conf = conf or load_conf()
        self.fake_path = os.environ.get("AUGUS_GESTURE_UINPUT") or ""
        self.fd = None
        self.device = conf.get("uinput_device", "/dev/uinput")
        self._events = []
        if self.fake_path:
            return
        if not os.path.exists(self.device):
            raise UinputError("找不到 %s：内核未启用 uinput 或设备不存在" % self.device)
        if not os.access(self.device, os.W_OK):
            raise UinputError("没有 %s 的写权限（需要 root 或 uinput 组）" % self.device)
        try:
            self.fd = os.open(self.device, os.O_WRONLY | os.O_NONBLOCK)
            self._ioctl(UI_SET_EVBIT, EV_KEY)
            self._ioctl(UI_SET_EVBIT, EV_REL)
            self._ioctl(UI_SET_EVBIT, EV_SYN)
            for key in (BTN_LEFT, BTN_RIGHT):
                self._ioctl(UI_SET_KEYBIT, key)
            for rel in (REL_X, REL_Y):
                self._ioctl(UI_SET_RELBIT, rel)
            self._ioctl(UI_DEV_CREATE)
        except Exception as exc:  # noqa: BLE001
            self.close()
            raise UinputError("创建 uinput 虚拟鼠标失败：%s" % exc)

    def _ioctl(self, req, arg=0):
        buf = struct.pack("i", arg) if not isinstance(arg, bytes) else arg
        fcntl.ioctl(self.fd, req, buf)

    def _emit(self, etype, code, value):
        if self.fake_path:
            self._events.append({"type": etype, "code": code, "value": value})
            return
        ev = self.EVENT_STRUCT.pack(0, 0, etype, code, value)
        os.write(self.fd, ev)

    def _sync(self):
        self._emit(EV_SYN, SYN_REPORT, 0)

    def apply(self, events):
        """把 GestureMouse 事件写入虚拟鼠标；返回写入条数。"""
        n = 0
        for e in events:
            t = e.get("type")
            if t == "move":
                self._emit(EV_REL, REL_X, int(e.get("dx", 0)))
                self._emit(EV_REL, REL_Y, int(e.get("dy", 0)))
                self._sync()
                n += 3
            elif t == "down":
                self._emit(EV_KEY, BTN_LEFT if e.get("button") == "left" else BTN_RIGHT, 1)
                self._sync()
                n += 2
            elif t == "up":
                self._emit(EV_KEY, BTN_LEFT if e.get("button") == "left" else BTN_RIGHT, 0)
                self._sync()
                n += 2
            elif t == "click":
                code = BTN_LEFT if e.get("button") == "left" else BTN_RIGHT
                self._emit(EV_KEY, code, 1)
                self._sync()
                self._emit(EV_KEY, code, 0)
                self._sync()
                n += 4
        if self.fake_path and self._events:
            os.makedirs(os.path.dirname(self.fake_path) or ".", exist_ok=True)
            with open(self.fake_path, "a", encoding="utf-8") as fh:
                for ev in self._events:
                    fh.write(json.dumps(ev) + "\n")
            self._events = []
        return n

    def close(self):
        if self.fd is not None:
            try:
                self._ioctl(UI_DEV_DESTROY)
            except Exception:  # noqa: BLE001
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


# ---------------------------------------------------------------------------
# 合成关键点（dry-run 测试 / 演示用；不是真实摄像头数据）
# ---------------------------------------------------------------------------
_BASE_HAND = [
    (0.00, 0.00, 0.0),    # 0  wrist
    (-0.25, -0.15, 0.0),  # 1  thumb cmc
    (-0.38, -0.30, 0.0),  # 2  thumb mcp
    (-0.50, -0.42, 0.0),  # 3  thumb ip
    (-0.58, -0.52, 0.0),  # 4  thumb tip
    (-0.15, -0.50, 0.0),  # 5  index mcp
    (-0.16, -0.68, 0.0),  # 6  index pip
    (-0.17, -0.82, 0.0),  # 7  index dip
    (-0.18, -0.95, 0.0),  # 8  index tip
    (0.02, -0.55, 0.0),   # 9  middle mcp
    (0.02, -0.74, 0.0),   # 10 middle pip
    (0.02, -0.90, 0.0),   # 11 middle dip
    (0.02, -1.02, 0.0),   # 12 middle tip
    (0.17, -0.50, 0.0),   # 13 ring mcp
    (0.18, -0.68, 0.0),   # 14 ring pip
    (0.19, -0.82, 0.0),   # 15 ring dip
    (0.20, -0.94, 0.0),   # 16 ring tip
    (0.30, -0.42, 0.0),   # 17 pinky mcp
    (0.33, -0.56, 0.0),   # 18 pinky pip
    (0.35, -0.68, 0.0),   # 19 pinky dip
    (0.37, -0.78, 0.0),   # 20 pinky tip
]
_FINGERS = {
    "thumb": (1, 2, 3, 4),
    "index": (5, 6, 7, 8),
    "middle": (9, 10, 11, 12),
    "ring": (13, 14, 15, 16),
    "pinky": (17, 18, 19, 20),
}
POSE_EXTENDED = {
    "open": {"thumb", "index", "middle", "ring", "pinky"},
    "point": {"index"},
    "peace": {"index", "middle"},
    "pinch": {"index"},
    "fist": set(),
}
POSE_NAMES = ("open", "point", "pinch", "peace", "fist")


def synthetic_hand(pose="open", cx=0.5, cy=0.6, scale=1.0):
    """生成 21 个合成关键点（归一化坐标），仅供 dry-run / 测试；不代表真实摄像头画面。"""
    pts = [list(p) for p in _BASE_HAND]
    ext = POSE_EXTENDED.get(pose, set())
    for name, (mcp, pip, dip, tip) in _FINGERS.items():
        if name == "thumb":
            if "thumb" not in ext:
                pts[4] = [pts[2][0] + 0.04, pts[2][1] + 0.04, 0.0]
            continue
        m = pts[mcp]
        if name not in ext:
            # 蜷曲：指尖收回掌指关节附近（距腕更近）
            pts[dip] = [m[0], m[1] + 0.08, 0.0]
            pts[tip] = [m[0], m[1] + 0.12, 0.0]
    if pose == "pinch":
        # 拇指尖贴住食指尖
        pts[4] = [pts[8][0] - 0.02, pts[8][1] + 0.01, 0.0]
    out = []
    for x, y, z in pts:
        out.append([round(cx + x * scale, 4), round(cy + y * scale, 4), z])
    return out


def synthetic_script():
    """内置 dry-run 脚本：张开 → 点指移动 → 捏合左键(按住移动后松开) → 剪刀手右键 → 握拳按住 → 张开。"""
    frames = []
    frames.append(("open", 0.50, 0.55, 0.60, 0.60))
    for i in range(6):  # 点指：向右下移动
        frames.append(("point", 0.50 + 0.01 * (i + 1), 0.55 + 0.008 * (i + 1), 0.45 + 0.02 * (i + 1), 0.60 + 0.02 * (i + 1)))
    for i in range(4):  # 捏合：按住并向左移动
        frames.append(("pinch", 0.55, 0.60, 0.40 - 0.02 * i, 0.62 - 0.01 * i))
    frames.append(("point", 0.42, 0.58, 0.40, 0.62))
    frames.append(("peace", 0.45, 0.58, 0.45, 0.60))
    frames.append(("fist", 0.45, 0.58, 0.45, 0.60))
    frames.append(("open", 0.45, 0.58, 0.45, 0.60))
    return [{"pose": p, "landmarks": synthetic_hand(p, cx, cy)} for p, _x1, _y1, cx, cy in frames]


def dry_run(script=None):
    """回放合成关键点脚本，返回 (事件列表, 每帧摘要)。不触碰 uinput。"""
    script = script or synthetic_script()
    mouse = GestureMouse()
    events, trace = [], []
    for i, frame in enumerate(script):
        pose = frame.get("pose") if isinstance(frame, dict) else None
        marks = frame.get("landmarks") if isinstance(frame, dict) else frame
        evs = mouse.feed(marks)
        events.extend(evs)
        trace.append({"frame": i, "expected": pose, "classified": mouse.last_pose,
                      "events": evs})
    return events, trace


# ---------------------------------------------------------------------------
# 运行时（真实使用：tracker 子进程 → 状态机 → uinput）
# ---------------------------------------------------------------------------
class GestureDaemon:
    def __init__(self, conf=None):
        self.conf = conf or load_conf()
        self.mouse = GestureMouse(self.conf)
        self.uinput = None
        self.tracker = None
        self.should_stop = False

    def open(self):
        if not tracker_available(self.conf):
            raise GestureError("未配置可用的本地关键点 tracker（tracker_cmd=%r）：请先安装并配置本机手部关键点模型"
                               % self.conf.get("tracker_cmd", ""))
        self.uinput = UinputMouse(self.conf)
        cmd = self.conf["tracker_cmd"]
        try:
            self.tracker = subprocess.Popen([cmd] if isinstance(cmd, str) else list(cmd),
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                            text=True, bufsize=1)
        except OSError as exc:
            self.close()
            raise GestureError("无法启动 tracker：%s" % exc)
        os.makedirs(state_dir(), exist_ok=True)
        with open(os.path.join(state_dir(), "active"), "w", encoding="utf-8") as fh:
            fh.write("%d %s\n" % (os.getpid(), datetime.datetime.now().isoformat(timespec="seconds")))

    def close(self):
        if self.uinput is not None:
            try:
                self.uinput.apply(self.mouse.release_all())
            except Exception:  # noqa: BLE001
                pass
            self.uinput.close()
            self.uinput = None
        if self.tracker is not None:
            try:
                self.tracker.terminate()
            except Exception:  # noqa: BLE001
                pass
            self.tracker = None
        try:
            os.remove(os.path.join(state_dir(), "active"))
        except OSError:
            pass

    def _parse_line(self, line):
        line = (line or "").strip()
        if not line:
            return None
        try:
            d = json.loads(line)
        except ValueError:
            return None
        if isinstance(d, dict):
            lm = d.get("landmarks")
            if isinstance(lm, list) and len(lm) >= 21:
                return lm
        return None

    def run(self, max_frames=None):
        self.open()
        frames = 0
        try:
            for line in self.tracker.stdout:
                if self.should_stop or self.mouse.stop_requested():
                    break
                lm = self._parse_line(line)
                if lm is None:
                    continue
                evs = self.mouse.feed(lm)
                if evs:
                    self.uinput.apply(evs)
                frames += 1
                if max_frames and frames >= max_frames:
                    break
        finally:
            self.close()
        return frames


def doctor(conf=None):
    conf = conf or load_conf()
    tr_ok = tracker_available(conf)
    ui_ok, ui_detail = uinput_available(conf)
    items = [
        {"ok": True, "title": "默认关闭", "detail": "启用状态：%s" % ("开启" if conf.get("enabled") else "关闭（默认）")},
        {"ok": tr_ok, "title": "本地关键点 tracker",
         "detail": ("可用：%s" % conf.get("tracker_cmd")) if tr_ok else
                   "不可用：未配置 tracker_cmd 或命令不存在（需要本机手部关键点模型进程）"},
        {"ok": ui_ok, "title": "uinput 虚拟鼠标", "detail": ui_detail},
        {"ok": not os.path.exists(stop_flag_path()), "title": "急停标记",
         "detail": "已触发急停（augus-gesture stop），需 clear-stop 解除" if os.path.exists(stop_flag_path()) else "未触发"},
    ]
    return {"items": items, "ready": bool(tr_ok and ui_ok)}


def status(conf=None):
    conf = conf or load_conf()
    doc = doctor(conf)
    return {
        "app": APP_NAME, "version": VERSION,
        "enabled": bool(conf.get("enabled")),
        "ready": doc["ready"],
        "tracker_cmd": conf.get("tracker_cmd", ""),
        "tracker_available": tracker_available(conf),
        "uinput_available": uinput_available(conf)[0],
        "uinput_detail": uinput_available(conf)[1],
        "stop_flag": os.path.exists(stop_flag_path()),
        "active": os.path.exists(os.path.join(state_dir(), "active")),
        "config_path": conf_path(),
        "items": doc["items"],
    }


if __name__ == "__main__":
    print(json.dumps(status(), ensure_ascii=False, indent=2))
