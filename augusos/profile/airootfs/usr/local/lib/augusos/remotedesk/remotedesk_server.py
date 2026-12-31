#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RemoteDesk for Linux — 服务端（Linux 深度优化版）

特点：
  * 画面采集：ffmpeg x11grab（XCB/SHM 抓屏，C 实现）+ 内置 libjpeg-turbo MJPEG 编码，
    通过管道直接输出 JPEG 帧，Python 侧只做帧边界切分与分发（零重编码）。
    缺失 ffmpeg 时回退 python-xlib + Pillow；纯 Wayland 可用 grim 轮询（实验）。
  * 输入注入：XTest 扩展直连（python-xlib），无进程启动开销；缺 python-xlib 时回退 xdotool。
  * 网络：asyncio 单线程事件循环 + 自研 WebSocket（无第三方依赖），每客户端只保留最新一帧，
    按客户端请求帧率节流，画面静止时只每秒保活一帧，带宽近零。
  * 资源：没有观众时自动停掉采集管线（不占 CPU）；有观众时按需拉起。
  * 协议：与 Windows 版 / iOS 版 RemoteDesk 兼容（RDF1 帧 + JSON 指令）。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import contextlib
import hashlib
import hmac
import io
import itertools
import json
import logging
import os
import queue
import re
import secrets
import select
import shutil
import signal
import socket
import struct
import subprocess
import ssl
import sys
import threading
import time
import urllib.parse
import zlib

try:
    import wayland_compat  # type: ignore
except Exception:  # noqa: BLE001
    wayland_compat = None

try:
    import portal_backend  # type: ignore
except Exception:  # noqa: BLE001
    portal_backend = None


def _bootstrap_lib_path() -> None:
    here = os.path.dirname(os.path.realpath(__file__))
    parent = os.path.normpath(os.path.join(here, ".."))
    if parent not in sys.path:
        sys.path.insert(0, parent)


_bootstrap_lib_path()
try:
    import wayland_compat as _wc  # type: ignore
    if wayland_compat is None:
        wayland_compat = _wc
except Exception:  # noqa: BLE001
    pass
try:
    import portal_backend as _pb  # type: ignore
    if portal_backend is None:
        portal_backend = _pb
except Exception:  # noqa: BLE001
    pass

VERSION = "2.1.0"
APP_NAME = "RemoteDesk for Linux"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_PORT = 8765
MAX_FRAME_BYTES = 64 * 1024 * 1024
PAIR_BUCKET_SEC = 300          # 二维码自动登录凭证：每 5 分钟轮换，接受当前与上一时段
PAIR_TOKEN_LEN = 32

log = logging.getLogger("remotedesk")


# --------------------------------------------------------------------------
# 路径 / 配置
# --------------------------------------------------------------------------
def config_dir() -> str:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = xdg if xdg else os.path.expanduser("~/.config")
    return os.path.join(base, "remotedesk")


def state_dir() -> str:
    xdg = os.environ.get("XDG_STATE_HOME")
    base = xdg if xdg else os.path.expanduser("~/.local/state")
    return os.path.join(base, "remotedesk")


def runtime_pidfile() -> str:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg and os.path.isdir(xdg):
        return os.path.join(xdg, "remotedesk.pid")
    return os.path.join("/tmp", "remotedesk-%d.pid" % os.getuid())


def app_home() -> str:
    """安装目录（remotedesk_server.py 所在目录）。"""
    here = os.path.dirname(os.path.realpath(__file__))
    if os.path.exists(os.path.join(here, "web", "index.html")):
        return here
    for cand in (os.environ.get("REMOTEDESK_HOME"), "/opt/remotedesk",
                 os.path.expanduser("~/.local/share/remotedesk"), "/usr/lib/remotedesk"):
        if cand and os.path.exists(os.path.join(cand, "web", "index.html")):
            return cand
    return here


def gen_password(n: int = 10) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(n))


def _as_bool(v, default: bool = True) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(v)


def pair_token_for(secret: str, bucket: int | None = None) -> str:
    """按时间桶生成二维码自动登录凭证（二维码里放在 URL #fragment，不会出现在 HTTP 请求日志中）。"""
    if bucket is None:
        bucket = int(time.time() // PAIR_BUCKET_SEC)
    msg = ("remotedesk-pair-v1:%d" % int(bucket)).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:PAIR_TOKEN_LEN]


class Config:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("REMOTEDESK_CONFIG") or os.path.join(config_dir(), "config.json")
        self.port = DEFAULT_PORT
        self.bind = "::"
        self.password = ""
        self.secret = ""
        self.max_fps = 0            # 0 = 自动（按采集后端能力）
        self.idle_stop_sec = 8.0    # 没有观众后多久停掉采集管线
        self.draw_mouse = True
        self.capture_cmd = None     # 纯 Wayland 轮询截屏命令（argv 数组），缺省自动找 grim
        self.web_dir = None
        self.allow_input = True     # False = 只读查看（服务端丢弃所有输入指令）
        self.tls_cert = ""          # 可选 TLS 证书（PEM）路径
        self.tls_key = ""           # 可选 TLS 私钥（PEM）路径
        self.load_or_create()

    def load_or_create(self) -> None:
        data = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
            except Exception as e:  # 损坏的配置：备份后重建
                log.warning("config %s 读取失败(%s)，将重新生成", self.path, e)
                try:
                    os.replace(self.path, self.path + ".bad")
                except OSError:
                    pass
                data = {}
        changed = not os.path.exists(self.path)
        self.port = int(data.get("port", self.port))
        self.bind = str(data.get("bind", self.bind))
        self.password = str(data.get("password", "") or "")
        self.secret = str(data.get("secret", "") or "")
        self.max_fps = int(data.get("max_fps", self.max_fps) or 0)
        self.idle_stop_sec = float(data.get("idle_stop_sec", self.idle_stop_sec))
        self.draw_mouse = _as_bool(data.get("draw_mouse", True), True)
        self.capture_cmd = data.get("capture_cmd", self.capture_cmd)
        self.web_dir = data.get("web_dir", self.web_dir)
        self.allow_input = _as_bool(data.get("allow_input", True), True)
        self.tls_cert = str(data.get("tls_cert", "") or "")
        self.tls_key = str(data.get("tls_key", "") or "")
        if not self.password:
            self.password = gen_password()
            changed = True
        if not self.secret:
            self.secret = secrets.token_hex(24)
            changed = True
        if changed:
            try:
                self.save()
            except Exception as e:
                log.warning("配置写入 %s 失败: %s", self.path, e)

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        data = {
            "port": self.port, "bind": self.bind,
            "password": self.password, "secret": self.secret,
            "max_fps": self.max_fps, "idle_stop_sec": self.idle_stop_sec,
            "draw_mouse": self.draw_mouse, "capture_cmd": self.capture_cmd,
            "web_dir": self.web_dir, "allow_input": self.allow_input,
            "tls_cert": self.tls_cert, "tls_key": self.tls_key,
        }
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, self.path)

    def sid_token(self) -> str:
        # 把密码纳入签名：remotedesk password 修改密码后，所有旧设备 Cookie 自动失效
        msg = ("remotedesk-sid-v2\0" + self.password).encode("utf-8")
        return hmac.new(self.secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()

    def pair_token(self) -> str:
        return pair_token_for(self.secret)

    def pair_tokens(self) -> set[str]:
        bucket = int(time.time() // PAIR_BUCKET_SEC)
        return {pair_token_for(self.secret, bucket), pair_token_for(self.secret, bucket - 1)}

    def url_scheme(self) -> str:
        return "https" if (self.tls_cert and self.tls_key) else "http"

    def web_path(self) -> str:
        if self.web_dir and os.path.exists(os.path.join(self.web_dir, "index.html")):
            return self.web_dir
        return os.path.join(app_home(), "web")


# --------------------------------------------------------------------------
# 系统信息：地址 / 显示器
# --------------------------------------------------------------------------
_VIRTUAL_IFACE_KEYS = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "wg", "tailscale",
                       "zt", "utun", "cni", "flannel", "kube", "podman", "vmnet", "vboxnet",
                       "anyconnect", "ppp", "sing-box", "singbox", "dummy")


def _is_virtual_iface(name: str) -> bool:
    n = name.lower()
    if n == "lo":
        return True
    return any(k in n for k in _VIRTUAL_IFACE_KEYS if k != "lo")


def get_addresses(port: int, scheme: str = "http") -> dict:
    """返回 {"ipv6": [...], "ipv4": [...]}，每项 {ip, iface, note, url}。"""
    v6, v4 = [], []
    try:
        out = subprocess.run(["ip", "-o", "addr", "show"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        out = ""
    rx = re.compile(r"^\d+:\s+(\S+)\s+(inet6?)\s+([0-9a-fA-F:.]+)/(\d+)\s+scope\s+(\S+)(.*)$")
    for line in out.splitlines():
        m = rx.match(line.strip())
        if not m:
            continue
        iface, fam, ip, _plen, scope, rest = m.groups()
        if scope != "global" or _is_virtual_iface(iface):
            continue
        if fam == "inet6":
            if ip.lower().startswith("fe80"):
                continue
            is_temp = "temporary" in rest.split()
            v6.append({"ip": ip, "iface": iface, "url": "%s://[%s]:%d/" % (scheme, ip, port),
                       "note": "临时地址(会变)" if is_temp else "稳定地址", "_temp": is_temp})
        else:
            if ip.startswith("169.254.") or ip.startswith("127."):
                continue
            v4.append({"ip": ip, "iface": iface, "url": "%s://%s:%d/" % (scheme, ip, port), "note": iface})
    v6.sort(key=lambda a: a["_temp"])
    for a in v6:
        a.pop("_temp", None)
    return {"ipv6": v6, "ipv4": v4}


def os_pretty_name() -> str:
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return "Linux"


def xauth_fix() -> None:
    """python-xlib 在 ~/.Xauthority 不存在时会抛 XauthError；必要时指向空文件。"""
    if os.environ.get("XAUTHORITY"):
        return
    home = os.path.expanduser("~")
    if not os.path.exists(os.path.join(home, ".Xauthority")):
        p = os.path.join(state_dir(), "xauthority.empty")
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "a").close()
            os.environ["XAUTHORITY"] = p
        except OSError:
            pass


def _xlib_display():
    """打开 X11 连接（屏蔽 python-xlib 在无 Xauthority 条目时打印的无关警告）。"""
    xauth_fix()
    import Xlib.display  # noqa
    with contextlib.redirect_stdout(io.StringIO()):
        return Xlib.display.Display()


def probe_x11() -> dict:
    """探测 X11：整屏尺寸 + xrandr 显示器列表。不依赖 Xlib 成功与否。"""
    info = {"ok": False, "w": 0, "h": 0, "monitors": []}
    disp = os.environ.get("DISPLAY", "")
    if not disp:
        return info
    try:
        d = _xlib_display()
        scr = d.screen()
        info["w"], info["h"] = int(scr.width_in_pixels), int(scr.height_in_pixels)
        info["ok"] = True
        try:
            d.close()
        except Exception:
            pass
    except Exception:
        pass
    if not info["w"]:
        try:
            out = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"current\s+(\d+)\s*x\s*(\d+)", out)
            if m:
                info["w"], info["h"] = int(m.group(1)), int(m.group(2))
                info["ok"] = True
        except Exception:
            pass
    try:
        out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=3).stdout
        rx = re.compile(r"^\s*(\d+):\s+(\S+)\s+(\d+)/\d+x(\d+)/\d+\+(\d+)\+(\d+)\s*(.*)$")
        for line in out.splitlines():
            m = rx.match(line)
            if not m:
                continue
            idx, marks, w, h, x, y, name = m.groups()
            info["monitors"].append({
                "id": int(idx) + 1, "name": name.strip() or marks.lstrip("+*"),
                "w": int(w), "h": int(h), "x": int(x), "y": int(y), "primary": "*" in marks,
            })
    except Exception:
        pass
    return info


# --------------------------------------------------------------------------
# ffmpeg 探测
# --------------------------------------------------------------------------
def ffmpeg_version() -> tuple[int, str]:
    try:
        out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=3).stdout
        first = out.splitlines()[0] if out else ""
        m = re.search(r"ffmpeg version (\d+)\.(\d+)", first)
        if m:
            return int(m.group(1)), first.replace("ffmpeg version ", "").split(" ")[0]
    except Exception:
        pass
    return 0, ""


def ffmpeg_has_x11grab() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-devices"], capture_output=True, text=True, timeout=5).stdout
        return "x11grab" in out
    except Exception:
        return False


def quality_to_qscale(q: int) -> int:
    """网页/协议里的画质 30..95（越大越好）→ ffmpeg mjpeg 的 -q:v 31..2（越小越好）。"""
    q = max(30, min(95, int(q)))
    return max(2, min(31, int(round(31 - (q - 30) * 29.0 / 65.0))))


def even_dim(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


# --------------------------------------------------------------------------
# 采集管线
# --------------------------------------------------------------------------
class Frame:
    __slots__ = ("fid", "data", "out_w", "out_h", "sx", "sy", "ox", "oy", "crc")

    def __init__(self, fid, data, out_w, out_h, sx, sy, ox, oy, crc):
        self.fid = fid
        self.data = data
        self.out_w = out_w
        self.out_h = out_h
        self.sx = sx      # 原始像素 / 帧像素（x 方向）
        self.sy = sy
        self.ox = ox      # 采集区域在整屏上的偏移
        self.oy = oy
        self.crc = crc


class MjpegParser:
    """从 ffmpeg 的 mjpeg 管道字节流中切出完整 JPEG（SOI FFD8 … EOI FFD9）。"""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, chunk: bytes) -> list[bytes]:
        self.buf += chunk
        out = []
        while True:
            s = self.buf.find(b"\xff\xd8")
            if s < 0:
                if len(self.buf) > 2:
                    del self.buf[:-2]
                break
            if s > 0:
                del self.buf[:s]
            e = self.buf.find(b"\xff\xd9", 2)
            if e < 0:
                if len(self.buf) > MAX_FRAME_BYTES:
                    self.buf.clear()
                break
            out.append(bytes(self.buf[:e + 2]))
            del self.buf[:e + 2]
        return out


class FrameHub:
    def __init__(self, loop: asyncio.AbstractEventLoop, cfg: Config):
        self.loop = loop
        self.cfg = cfg
        self.lock = threading.RLock()
        self.latest: Frame | None = None
        self.clients: dict[int, "Client"] = {}
        self.view_owner: int | None = None
        self.desired: dict | None = None
        self.pipeline_wake = threading.Event()
        self.fid = 0
        self.cap_fps = 0.0
        self._cnt = 0
        self._t0 = time.monotonic()
        self.backend = "none"
        self.backend_kind = "none"
        self.max_fps = 60
        self.input_ok = False
        self.input_error = ""
        self.pipeline_error = ""
        self.display_name = os.environ.get("DISPLAY", "")
        self.x11 = {"ok": False, "w": 0, "h": 0, "monitors": []}
        self.screen_size = (0, 0)
        self.monitors: list[dict] = []
        self.input_worker: "InputWorker | None" = None
        self.allow_input = _as_bool(cfg.allow_input, True)
        self.plan: dict = {}
        self.backend_requested = "auto"

    # ---- 屏幕 ----
    def screens(self) -> list[dict]:
        sw, sh = self.screen_size
        res = [{"id": 0, "name": "全部屏幕", "w": sw, "h": sh, "x": 0, "y": 0, "primary": True}]
        res.extend(self.monitors)
        return res

    def screen_for(self, mon: int) -> dict:
        if mon:
            for m in self.monitors:
                if m["id"] == mon:
                    return {"x": m["x"], "y": m["y"], "w": m["w"], "h": m["h"]}
        sw, sh = self.screen_size
        return {"x": 0, "y": 0, "w": sw, "h": sh}

    # ---- 客户端 / 目标参数 ----
    def add_client(self, c: "Client") -> None:
        with self.lock:
            self.clients[c.id] = c
            if self.view_owner is None:
                self.view_owner = c.id
        self.recompute()

    def remove_client(self, c: "Client") -> None:
        with self.lock:
            self.clients.pop(c.id, None)
            if self.view_owner == c.id:
                self.view_owner = next(iter(self.clients), None)
        self.recompute()

    def touch_view(self, c: "Client") -> None:
        with self.lock:
            self.view_owner = c.id
        self.recompute()

    def recompute(self) -> None:
        with self.lock:
            cs = list(self.clients.values())
            if not cs:
                desired = None
            else:
                owner = self.clients.get(self.view_owner) if self.view_owner is not None else None
                if owner is None:
                    owner = cs[0]
                v = owner.view
                scale = round(max(0.2, min(1.0, float(v.get("scale", 0.5)))), 2)
                q = max(30, min(95, int(v.get("q", 65))))
                fps_req = max(1, int(v.get("fps", 15)))
                for c in cs:
                    fps_req = max(fps_req, int(c.view.get("fps", 15)))
                fps_req = min(fps_req, self.max_fps)
                desired = {"scale": scale, "q": q, "fps": fps_req, "mon": int(v.get("mon", 0))}
            if desired != self.desired:
                self.desired = desired
                self.pipeline_wake.set()

    # ---- 发布帧（采集线程调用） ----
    def publish(self, jpeg: bytes, info: dict, backend: str | None = None) -> None:
        with self.lock:
            self.fid += 1
            fid = self.fid
            ow, oh = info["out_w"], info["out_h"]
            hdr = struct.pack("<4sIHHiiii", b"RDF1", fid, ow, oh, info["ox"], info["oy"], -1, -1)
            fr = Frame(fid, hdr + jpeg, ow, oh, info["sx"], info["sy"], info["ox"], info["oy"],
                       zlib.crc32(jpeg, len(jpeg)))
            self.latest = fr
            if backend:
                self.backend = backend
            self._cnt += 1
            now = time.monotonic()
            if now - self._t0 >= 1.0:
                self.cap_fps = round(self._cnt / (now - self._t0), 1)
                self._cnt = 0
                self._t0 = now
            clients = list(self.clients.values())
        for c in clients:
            try:
                self.loop.call_soon_threadsafe(c.notify)
            except RuntimeError:
                pass

    def info_msg(self) -> dict:
        with self.lock:
            fr = self.latest
            res = [fr.out_w, fr.out_h] if fr else list(self.screen_size)
        return {
            "t": "info", "ver": VERSION, "app": APP_NAME,
            "host": socket.gethostname(), "os": os_pretty_name(),
            "backend": self.backend, "backend_kind": self.backend_kind,
            "session": (self.plan or {}).get("session", ""),
            "degrade": (self.plan or {}).get("degrade", []),
            "input": self.input_ok, "input_error": self.input_error,
            "error": self.pipeline_error,
            "screen": {"w": self.screen_size[0], "h": self.screen_size[1]},
            "screens": self.screens(),
            "res": res,
            "caps": {"max_fps": self.max_fps, "max_w": self.screen_size[0],
                     "max_h": self.screen_size[1], "backend": self.backend},
            "allow_input": bool(self.allow_input),
        }


def build_ffmpeg_cmd(display: str, cap: dict, out_w: int, out_h: int, fps: int,
                     qscale: int, draw_mouse: bool = True) -> list[str]:
    src = "%s+%d,%d" % (display, cap["x"], cap["y"])
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-fflags", "nobuffer", "-flags", "low_delay",
           "-f", "x11grab", "-draw_mouse", "1" if draw_mouse else "0",
           "-framerate", str(int(fps)),
           "-video_size", "%dx%d" % (cap["w"], cap["h"]),
           "-i", src]
    if out_w != cap["w"] or out_h != cap["h"]:
        cmd += ["-vf", "scale=%d:%d:flags=fast_bilinear" % (out_w, out_h)]
    cmd += ["-an", "-c:v", "mjpeg", "-q:v", str(int(qscale)), "-pix_fmt", "yuvj420p", "-f", "mjpeg", "pipe:1"]
    return cmd


class FfmpegPipeline(threading.Thread):
    """管理 ffmpeg x11grab 子进程：参数变化/空闲时自动重启或停止。"""

    def __init__(self, hub: FrameHub):
        super().__init__(daemon=True, name="rd-ffmpeg")
        self.hub = hub
        self.stop_evt = threading.Event()
        self.wake = hub.pipeline_wake
        self.proc: subprocess.Popen | None = None
        self.cur_key = None
        self.parser = MjpegParser()
        self._err_tail: collections.deque = collections.deque(maxlen=8)
        self.backend_name = "ffmpeg-x11grab"
        self._last_start = 0.0

    def stop(self) -> None:
        self.stop_evt.set()
        self.wake.set()

    def _drain_err(self, proc: subprocess.Popen) -> None:
        try:
            for line in iter(proc.stderr.readline, b""):
                s = line.decode("utf-8", "replace").strip()
                if s:
                    self._err_tail.append(s)
        except Exception:
            pass

    def _stop_proc(self) -> None:
        p, self.proc = self.proc, None
        self.cur_key = None
        if not p:
            return
        try:
            p.terminate()
        except Exception:
            pass
        try:
            p.wait(timeout=0.6)
        except Exception:
            try:
                p.kill()
                p.wait(timeout=0.3)
            except Exception:
                pass
        for s in (p.stdout, p.stderr):
            try:
                if s:
                    s.close()
            except Exception:
                pass

    def _start(self, p: dict) -> None:
        hub = self.hub
        cap = hub.screen_for(p["mon"])
        if cap["w"] <= 0 or cap["h"] <= 0:
            return
        ow = max(2, min(cap["w"], even_dim(cap["w"] * p["scale"])))
        oh = max(2, min(cap["h"], even_dim(cap["h"] * p["scale"])))
        qscale = quality_to_qscale(p["q"])
        cmd = build_ffmpeg_cmd(hub.display_name, cap, ow, oh, p["fps"], qscale, hub.cfg.draw_mouse)
        self.parser = MjpegParser()
        self._err_tail.clear()
        info = {"out_w": ow, "out_h": oh, "sx": cap["w"] / ow, "sy": cap["h"] / oh,
                "ox": cap["x"], "oy": cap["y"]}
        self._out_info = info
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, bufsize=0)
        except Exception as e:
            hub.pipeline_error = "ffmpeg 启动失败: %s" % e
            self.proc = None
            return
        self._last_start = time.monotonic()
        threading.Thread(target=self._drain_err, args=(self.proc,), daemon=True).start()

    def run(self) -> None:
        hub = self.hub
        while not self.stop_evt.is_set():
            desired = hub.desired
            if desired is None:
                if self.proc:
                    self._stop_proc()
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            key = (desired["scale"], desired["q"], desired["fps"], desired["mon"])
            if key != self.cur_key or self.proc is None:
                self._stop_proc()
                if time.monotonic() - self._last_start < 0.25:  # 防止参数抖动导致狂重启
                    time.sleep(0.25)
                self.cur_key = key
                self._start(desired)
                if self.proc is None:
                    self.wake.wait(0.5)
                    self.wake.clear()
                    continue
            # 读取管道
            fd = self.proc.stdout.fileno()
            try:
                r, _, _ = select.select([fd], [], [], 0.1)
            except (OSError, ValueError):
                r = []
            if not r:
                if self.proc.poll() is not None:
                    code = self.proc.returncode
                    tail = " | ".join(list(self._err_tail)[-2:])
                    hub.pipeline_error = "ffmpeg 退出(%s): %s" % (code, tail)
                    log.warning("%s", hub.pipeline_error)
                    self._stop_proc()
                    time.sleep(0.5)
                continue
            try:
                chunk = os.read(fd, 262144)
            except OSError:
                chunk = b""
            if not chunk:
                self._stop_proc()
                time.sleep(0.2)
                continue
            for jpg in self.parser.feed(chunk):
                hub.publish(jpg, self._out_info, self.backend_name)


class XlibPipeline(threading.Thread):
    """无 ffmpeg 时的回退：python-xlib get_image + Pillow JPEG（较慢，~5-10fps）。"""

    def __init__(self, hub: FrameHub):
        super().__init__(daemon=True, name="rd-xlib")
        self.hub = hub
        self.stop_evt = threading.Event()
        self.wake = hub.pipeline_wake

    def stop(self) -> None:
        self.stop_evt.set()
        self.wake.set()

    def run(self) -> None:
        from PIL import Image
        import Xlib.X as X
        try:
            d = _xlib_display()
        except Exception as e:
            self.hub.pipeline_error = "Xlib 打开失败: %s" % e
            return
        root = d.screen().root
        cur_key = None
        last = 0.0
        while not self.stop_evt.is_set():
            p = self.hub.desired
            if p is None:
                cur_key = None
                self.wake.wait(0.3)
                self.wake.clear()
                continue
            key = (p["scale"], p["q"], p["fps"], p["mon"])
            if key != cur_key:
                cur_key = key
                cap = self.hub.screen_for(p["mon"])
                ow = max(2, min(cap["w"], even_dim(cap["w"] * p["scale"])))
                oh = max(2, min(cap["h"], even_dim(cap["h"] * p["scale"])))
                info = {"out_w": ow, "out_h": oh, "sx": cap["w"] / ow, "sy": cap["h"] / oh,
                        "ox": cap["x"], "oy": cap["y"]}
            interval = 1.0 / max(1, min(15, p["fps"]))
            now = time.monotonic()
            if now - last < interval:
                time.sleep(min(interval - (now - last), 0.1))
                continue
            last = now
            try:
                raw = root.get_image(info["ox"], info["oy"], cap["w"], cap["h"], X.ZPixmap, 0xffffffff)
                img = Image.frombuffer("RGB", (cap["w"], cap["h"]), raw.data, "raw", "BGRX", 0, 1)
                if (ow, oh) != (cap["w"], cap["h"]):
                    img = img.resize((ow, oh), Image.BILINEAR)
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=int(p["q"]), subsampling=2)
                self.hub.publish(buf.getvalue(), info, "xlib-pillow")
            except Exception as e:
                self.hub.pipeline_error = "Xlib 抓屏失败: %s" % e
                time.sleep(0.5)


class PollPipeline(threading.Thread):
    """纯 Wayland / 无 X11 环境的实验性方案：定时跑截屏命令（默认 grim）取 PNG → 转 JPEG。"""

    def __init__(self, hub: FrameHub, cmd: list[str] | None):
        super().__init__(daemon=True, name="rd-poll")
        self.hub = hub
        self.cmd = cmd or ["grim", "-t", "png", "-"]
        self.stop_evt = threading.Event()
        self.wake = hub.pipeline_wake

    def stop(self) -> None:
        self.stop_evt.set()
        self.wake.set()

    def run(self) -> None:
        from PIL import Image
        cur_key = None
        last = 0.0
        while not self.stop_evt.is_set():
            p = self.hub.desired
            if p is None:
                cur_key = None
                self.wake.wait(0.3)
                self.wake.clear()
                continue
            key = (p["scale"], p["q"], p["fps"], p["mon"])
            interval = 1.0 / max(1, min(10, p["fps"]))
            now = time.monotonic()
            if key == cur_key and now - last < interval:
                time.sleep(min(interval - (now - last), 0.1))
                continue
            last = now
            try:
                r = subprocess.run(self.cmd, capture_output=True, timeout=5)
                if r.returncode != 0 or not r.stdout:
                    raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[:200] or "empty output")
                img = Image.open(io.BytesIO(r.stdout)).convert("RGB")
                W, H = img.size
                ow = max(2, min(W, even_dim(W * p["scale"])))
                oh = max(2, min(H, even_dim(H * p["scale"])))
                if (ow, oh) != (W, H):
                    img = img.resize((ow, oh), Image.BILINEAR)
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=int(p["q"]), subsampling=2)
                info = {"out_w": ow, "out_h": oh, "sx": W / ow, "sy": H / oh, "ox": 0, "oy": 0}
                if cur_key != key:
                    with self.hub.lock:
                        self.hub.screen_size = (W, H)
                    cur_key = key
                self.hub.publish(buf.getvalue(), info, "poll:" + os.path.basename(self.cmd[0]))
            except Exception as e:
                self.hub.pipeline_error = "轮询截屏失败: %s" % e
                time.sleep(1.0)


# --------------------------------------------------------------------------
# Portal（xdg-desktop-portal ScreenCast / RemoteDesktop）后端
# --------------------------------------------------------------------------
class PortalPipeline(threading.Thread):
    """portal ScreenCast 采集管线。

    真实流程：CreateSession → SelectSources → Start → OpenPipeWireRemote 拿 fd；
    帧消费端（gst pipewiresrc / ffmpeg pipewire）存在时再消费 fd 产出 JPEG。
    缺少消费端或门户授权失败时，本管线如实把错误写入 hub.pipeline_error，
    不发布任何伪造帧，也不回退 X11 抓屏冒充 portal 采集。
    """

    def __init__(self, hub: FrameHub, need_input: bool):
        super().__init__(daemon=True, name="rd-portal")
        self.hub = hub
        self.need_input = need_input
        self.stop_evt = threading.Event()
        self.session = None
        self.session_ok = False

    def stop(self) -> None:
        self.stop_evt.set()
        try:
            if self.session is not None:
                self.session.close()
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> None:
        if portal_backend is None:
            self.hub.pipeline_error = "portal 后端模块未加载（缺少 portal_backend.py）"
            return
        mode = "both" if self.need_input else "screencast"
        sess = portal_backend.PortalSession.open(mode=mode, env=os.environ)
        self.session = sess
        self.hub.portal_session = sess
        if not sess.ok:
            self.hub.pipeline_error = "portal 会话不可用：%s" % sess.reason
            log.warning("portal 会话不可用：%s", sess.reason)
            return
        try:
            sess.select_sources()
            sess.start()
            consumer = portal_backend.consumer_available(os.environ)
            if not consumer.get("ok"):
                self.hub.pipeline_error = "portal 会话已建立，但 %s" % consumer.get("detail", "缺少 PipeWire 帧消费端")
                log.warning("portal 采集缺少消费端：%s", consumer.get("detail"))
                return
            try:
                sess.open_pipewire_remote()
            except Exception as e:  # noqa: BLE001
                self.hub.pipeline_error = "OpenPipeWireRemote 失败：%s" % e
                return
            self.session_ok = True
            if sess.width and sess.height:
                with self.hub.lock:
                    self.hub.screen_size = (sess.width, sess.height)
            self.hub.backend = "portal:ScreenCast (PipeWire, node %s)" % sess.node_id
            # 真实帧消费在具备 PipeWire 消费端的桌面环境接入；此处保持空闲，
            # 不向客户端推送伪造帧。
            while not self.stop_evt.is_set():
                time.sleep(0.5)
        except Exception as e:  # noqa: BLE001
            self.hub.pipeline_error = "portal 采集管线异常：%s" % e


# 常见键名 → X11 keysym 数值（portal NotifyKeyboardKeysym 使用）
_KEYSYM = {
    "Return": 0xff0d, "Escape": 0xff1b, "Tab": 0xff09, "BackSpace": 0xff08,
    "Delete": 0xffff, "Home": 0xff50, "End": 0xff57, "Left": 0xff51,
    "Up": 0xff52, "Right": 0xff53, "Down": 0xff54, "space": 0x0020,
    "spacebar": 0x0020, "F1": 0xffbe, "F2": 0xffbf, "F3": 0xffc0, "F4": 0xffc1,
    "F5": 0xffc2, "F6": 0xffc3, "F7": 0xffc4, "F8": 0xffc5, "F9": 0xffc6,
    "F10": 0xffc7, "F11": 0xffc8, "F12": 0xffc9,
}


class PortalInput:
    """RemoteDesktop 键鼠注入后端（接口与 XlibInput 对齐，供 InputWorker 调用）。"""

    def __init__(self, session):
        self.session = session
        if session is None or not getattr(session, "ok", False):
            raise RuntimeError("portal RemoteDesktop 会话不可用，无法注入输入")

    def _keysym(self, name: str) -> int:
        n = name.strip()
        if n in _KEYSYM:
            return _KEYSYM[n]
        if len(n) == 1:
            return ord(n)
        return 0

    def move(self, x: int, y: int) -> None:
        self.session.notify_pointer_motion_absolute(float(x), float(y))

    def move_rel(self, dx: int, dy: int) -> None:
        # RemoteDesktop 的相对移动接口为 NotifyPointerMotion；此处会话句柄未暴露时如实报错
        raise RuntimeError("portal 后端暂未实现相对指针移动")

    def button(self, b: int, down: bool) -> None:
        self.session.notify_pointer_button(b, down)

    def click(self, b: int, n: int = 1) -> None:
        for _ in range(max(1, n)):
            self.button(b, True)
            time.sleep(0.008)
            self.button(b, False)
            time.sleep(0.008)

    def wheel(self, dy: float = 0, dx: float = 0) -> None:
        raise RuntimeError("portal 后端暂未实现滚轮注入")

    def press_key(self, name: str) -> None:
        ks = self._keysym(name)
        if not ks:
            raise RuntimeError("无法识别按键名：%s" % name)
        self.session.notify_keyboard_keysym(ks, True)
        time.sleep(0.006)
        self.session.notify_keyboard_keysym(ks, False)

    def hotkey(self, combo: str) -> None:
        parts = [p.strip() for p in combo.replace("+", " ").split() if p.strip()]
        mods = [self._keysym(_MOD_ALIASES.get(p.lower(), p)) for p in parts[:-1]]
        key = self._keysym(parts[-1]) if parts else 0
        if not key:
            raise RuntimeError("无法识别热键：%s" % combo)
        for m in mods:
            if m:
                self.session.notify_keyboard_keysym(m, True)
        self.session.notify_keyboard_keysym(key, True)
        time.sleep(0.006)
        self.session.notify_keyboard_keysym(key, False)
        for m in reversed(mods):
            if m:
                self.session.notify_keyboard_keysym(m, False)

    def type_text(self, s: str) -> None:
        for ch in s[:2000]:
            self.session.notify_keyboard_keysym(ord(ch), True)
            time.sleep(0.004)
            self.session.notify_keyboard_keysym(ord(ch), False)


# --------------------------------------------------------------------------
# 输入注入
# --------------------------------------------------------------------------
_MOD_ALIASES = {
    "ctrl": "Control_L", "control": "Control_L", "alt": "Alt_L", "shift": "Shift_L",
    "super": "Super_L", "win": "Super_L", "meta": "Super_L", "cmd": "Super_L",
}
_BTN = {"l": 1, "m": 2, "r": 3}


class XlibInput:
    """XTest 直连（推荐）：绝对/相对移动、按键、热键、Unicode 文本。"""

    def __init__(self):
        xauth_fix()
        import Xlib.display
        import Xlib.ext.xtest as xtest
        import Xlib.XK as XK
        import Xlib.X as X
        self.X, self.XK, self.xt = X, XK, xtest
        self.d = _xlib_display()
        if not self.d.query_extension("XTEST"):
            raise RuntimeError("X 服务器缺少 XTEST 扩展")
        self.kbmap = [tuple(x) for x in self.d.get_keyboard_mapping(8, 248)]
        self._scratch_kc = None
        self._scratch_busy = False

    # --- 键位 ---
    def _lookup(self, ks: int):
        for i, syms in enumerate(self.kbmap):
            if not syms:
                continue
            if syms[0] == ks:
                return i + 8, False
            if len(syms) > 1 and syms[1] == ks:
                return i + 8, True
        return 0, False

    def _find_scratch(self) -> int:
        if self._scratch_kc is not None:
            return self._scratch_kc
        for i, syms in enumerate(self.kbmap):
            kc = i + 8
            if kc >= 255:
                continue
            if syms and all(s == 0 for s in syms):
                self._scratch_kc = kc
                return kc
        raise RuntimeError("找不到空闲 keycode，无法注入 Unicode 字符")

    def _key_event(self, kc: int, down: bool) -> None:
        self.xt.fake_input(self.d, self.X.KeyPress if down else self.X.KeyRelease, kc)
        self.d.sync()

    def _tap(self, kc: int) -> None:
        self._key_event(kc, True)
        time.sleep(0.006)
        self._key_event(kc, False)

    def _ks(self, name: str) -> int:
        ks = self.XK.string_to_keysym(name)
        if ks == 0 and len(name) == 1:
            ks = ord(name)
        return ks

    def _press_ks(self, ks: int, mods=()) -> None:
        mod_kcs = []
        for m in mods:
            mk = self.d.keysym_to_keycode(self._ks(_MOD_ALIASES.get(m.lower(), m)))
            if mk:
                mod_kcs.append(mk)
        kc, shift = self._lookup(ks)
        scratch = False
        if kc == 0:
            kc = self._find_scratch()
            self.d.change_keyboard_mapping(kc, [[ks] * 7])
            self.d.sync()
            time.sleep(0.02)
            scratch = True
            shift = False
        if shift and not any(m.lower() in ("shift",) for m in mods):
            sk = self.d.keysym_to_keycode(self.XK.string_to_keysym("Shift_L"))
            if sk:
                mod_kcs.append(sk)
        for mk in mod_kcs:
            self._key_event(mk, True)
        self._tap(kc)
        for mk in reversed(mod_kcs):
            self._key_event(mk, False)
        if scratch:
            self.d.change_keyboard_mapping(kc, [[0] * 7])
            self.d.sync()
            time.sleep(0.005)

    def press_key(self, name: str) -> None:
        ks = self._ks(name)
        if ks == 0:
            raise ValueError("未知按键: %r" % name)
        self._press_ks(ks)

    def hotkey(self, combo: str) -> None:
        parts = [p.strip() for p in combo.split("+") if p.strip()]
        if not parts:
            return
        ks = self._ks(parts[-1])
        if ks == 0:
            raise ValueError("未知热键: %r" % combo)
        self._press_ks(ks, mods=parts[:-1])

    def type_text(self, s: str) -> None:
        for ch in s:
            if ch == "\n":
                self._press_ks(self.XK.string_to_keysym("Return"))
                time.sleep(0.01)
                continue
            if ch == "\t":
                self._press_ks(self.XK.string_to_keysym("Tab"))
                time.sleep(0.01)
                continue
            ks = self.XK.string_to_keysym(ch)
            if ks == 0:
                o = ord(ch)
                ks = o if o < 0x100 else 0x01000000 + o
            self._press_ks(ks)
            time.sleep(0.006)

    # --- 鼠标 ---
    def move(self, x: int, y: int) -> None:
        self.xt.fake_input(self.d, self.X.MotionNotify, x=int(x), y=int(y))
        self.d.sync()

    def move_rel(self, dx: int, dy: int) -> None:
        self.xt.fake_input(self.d, self.X.MotionNotify, detail=1, x=int(dx), y=int(dy))
        self.d.sync()

    def button(self, b: int, down: bool) -> None:
        self.xt.fake_input(self.d, self.X.ButtonPress if down else self.X.ButtonRelease, int(b))
        self.d.sync()

    def click(self, b: int, n: int = 1) -> None:
        for _ in range(max(1, min(3, int(n)))):
            self.button(b, True)
            time.sleep(0.012)
            self.button(b, False)
            time.sleep(0.035)

    def wheel(self, dy: float = 0, dx: float = 0) -> None:
        for _ in range(min(15, int(abs(dy)))):
            b = 5 if dy > 0 else 4
            self.button(b, True)
            self.button(b, False)
            time.sleep(0.006)
        for _ in range(min(15, int(abs(dx)))):
            b = 7 if dx > 0 else 6
            self.button(b, True)
            self.button(b, False)
            time.sleep(0.006)


class XdoInput:
    """xdotool 回退实现（接口与 XlibInput 一致）。"""

    def __init__(self):
        self.bin = shutil.which("xdotool")
        if not self.bin:
            raise RuntimeError("未安装 xdotool")

    def _run(self, *args) -> None:
        subprocess.run([self.bin] + [str(a) for a in args], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False, timeout=10)

    def press_key(self, name: str) -> None:
        self._run("key", "--clearmodifiers", name)

    def hotkey(self, combo: str) -> None:
        self._run("key", "--clearmodifiers", combo.replace(" ", ""))

    def type_text(self, s: str) -> None:
        self._run("type", "--clearmodifiers", "--delay", "6", "--", s)

    def move(self, x: int, y: int) -> None:
        self._run("mousemove", int(x), int(y))

    def move_rel(self, dx: int, dy: int) -> None:
        self._run("mousemove_relative", "--", int(dx), int(dy))

    def button(self, b: int, down: bool) -> None:
        self._run("mousedown" if down else "mouseup", int(b))

    def click(self, b: int, n: int = 1) -> None:
        self._run("click", "--repeat", max(1, min(3, int(n))), "--delay", "35", int(b))

    def wheel(self, dy: float = 0, dx: float = 0) -> None:
        if int(abs(dy)):
            self._run("click", "--repeat", min(15, int(abs(dy))), "--delay", "8", 5 if dy > 0 else 4)
        if int(abs(dx)):
            self._run("click", "--repeat", min(15, int(abs(dx))), "--delay", "8", 7 if dx > 0 else 6)


class InputWorker(threading.Thread):
    """单线程串行执行输入动作：保证顺序，且不阻塞 asyncio 事件循环。"""

    def __init__(self, kind: str, session=None):
        super().__init__(daemon=True, name="rd-input")
        self.kind = kind
        self.session = session
        self.q: "queue.Queue" = queue.Queue(maxsize=1024)
        self.ready = threading.Event()
        self.error = ""
        self.backend = None

    def run(self) -> None:
        try:
            if self.kind == "xlib":
                self.backend = XlibInput()
            elif self.kind == "xdo":
                self.backend = XdoInput()
            elif self.kind == "portal":
                self.backend = PortalInput(self.session)
            else:
                raise RuntimeError("没有可用的输入后端")
        except Exception as e:
            self.error = str(e)
            self.ready.set()
            return
        self.ready.set()
        while True:
            job = self.q.get()
            if job is None:
                break
            fn, args = job
            try:
                getattr(self.backend, fn)(*args)
            except Exception as e:
                log.warning("输入动作 %s%s 失败: %s", fn, args, e)

    def submit(self, fn: str, *args) -> None:
        try:
            self.q.put_nowait((fn, args))
        except queue.Full:
            pass

    def stop(self) -> None:
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass


# --------------------------------------------------------------------------
# WebSocket 工具
# --------------------------------------------------------------------------
def ws_make_frame(opcode: int, payload: bytes) -> bytes:
    h = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        h.append(n)
    elif n < 65536:
        h.append(126)
        h += struct.pack(">H", n)
    else:
        h.append(127)
        h += struct.pack(">Q", n)
    return bytes(h) + payload


async def ws_read_frame(reader: asyncio.StreamReader) -> tuple[bool, int, bytes]:
    b1, b2 = await reader.readexactly(2)
    fin = bool(b1 & 0x80)
    op = b1 & 0x0F
    masked = bool(b2 & 0x80)
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack(">H", await reader.readexactly(2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", await reader.readexactly(8))[0]
    if ln > 2 * 1024 * 1024:
        raise ConnectionError("websocket frame too large")
    mask = await reader.readexactly(4) if masked else None
    data = await reader.readexactly(ln) if ln else b""
    if mask:
        data = bytes(c ^ mask[i & 3] for i, c in enumerate(data))
    return fin, op, data


# --------------------------------------------------------------------------
# 客户端
# --------------------------------------------------------------------------
class Client:
    _ids = itertools.count(1)

    def __init__(self, hub: FrameHub, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, ip: str):
        self.id = next(Client._ids)
        self.hub = hub
        self.reader = reader
        self.writer = writer
        self.ip = ip
        self.view = {"mon": 0, "scale": 0.5, "q": 65, "fps": 15}
        self.frame_event = asyncio.Event()
        self.send_lock = asyncio.Lock()
        self.closed = False
        self.sent_in_sec = 0

    def notify(self) -> None:
        self.frame_event.set()

    async def send_raw(self, opcode: int, payload: bytes) -> None:
        if self.closed:
            raise ConnectionError("closed")
        data = ws_make_frame(opcode, payload)
        async with self.send_lock:
            self.writer.write(data)
            await self.writer.drain()

    async def send_json(self, obj: dict) -> None:
        await self.send_raw(1, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    async def send_binary(self, payload: bytes) -> None:
        await self.send_raw(2, payload)


def parse_btn(b) -> int:
    if isinstance(b, int):
        return b if b in (1, 2, 3) else 1
    return _BTN.get(str(b).lower(), 1)

INPUT_COMMANDS = {"m", "mr", "click", "b", "wheel", "key", "hotkey", "text"}


def read_clipboard(max_bytes: int = 65536) -> tuple[bool, str, str]:
    """读取本机 X11/Wayland 剪贴板文本，返回 (ok, text, detail)。"""
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False, "", "未检测到图形显示，无法读取电脑剪贴板"
    candidates = [
        ["xclip", "-o", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--output"],
        ["wl-paste", "--no-newline"],
    ]
    errors = []
    for cmd in candidates:
        if not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=1.5)
        except Exception as e:
            errors.append("%s: %s" % (cmd[0], e))
            continue
        if r.returncode == 0:
            return True, r.stdout[:max_bytes].decode("utf-8", "replace"), cmd[0]
        msg = r.stderr.decode("utf-8", "replace").strip()
        errors.append("%s: %s" % (cmd[0], msg or ("exit %d" % r.returncode)))
    if not errors:
        return False, "", "未安装剪贴板工具（请安装 xclip 或 xsel；Wayland 可安装 wl-clipboard）"
    return False, "", errors[-1]




async def dispatch_command(client: Client, hub: FrameHub, msg: dict) -> None:
    t = msg.get("t")
    worker = hub.input_worker
    if t == "ping":
        await client.send_json({"t": "pong", "ts": msg.get("ts")})
        return
    if t == "view":
        with hub.lock:
            try:
                if "mon" in msg:
                    client.view["mon"] = max(0, int(msg["mon"]))
                if "scale" in msg:
                    client.view["scale"] = round(max(0.2, min(1.0, float(msg["scale"]))), 2)
                if "q" in msg:
                    client.view["q"] = max(30, min(95, int(msg["q"])))
                if "fps" in msg:
                    client.view["fps"] = max(1, min(hub.max_fps, int(msg["fps"])))
            except (TypeError, ValueError):
                pass
        hub.touch_view(client)
        return
    if t == "info":
        await client.send_json(hub.info_msg())
        return
    if t == "clipboard_get":
        loop = asyncio.get_running_loop()
        ok, text, detail = await loop.run_in_executor(None, read_clipboard)
        await client.send_json({"t": "clipboard", "ok": ok, "text": text, "detail": detail})
        return
    if t in INPUT_COMMANDS and not hub.allow_input:
        now = time.monotonic()
        if now - getattr(client, "_last_locked_notice", 0.0) > 1.0:
            client._last_locked_notice = now
            try:
                await client.send_json({"t": "locked"})
            except Exception:
                pass
        return
    frame = hub.latest
    if worker is None or not worker.backend or frame is None:
        return

    def ox(x: float) -> int:
        return int(round(frame.ox + x * frame.sx))

    def oy(y: float) -> int:
        return int(round(frame.oy + y * frame.sy))

    if t == "m":
        try:
            worker.submit("move", ox(float(msg.get("x", 0))), oy(float(msg.get("y", 0))))
        except (TypeError, ValueError):
            pass
    elif t == "mr":
        try:
            worker.submit("move_rel", int(round(float(msg.get("dx", 0)) * frame.sx)),
                          int(round(float(msg.get("dy", 0)) * frame.sy)))
        except (TypeError, ValueError):
            pass
    elif t == "click":
        # 带坐标时先移动再点击（直接触摸 / iOS）；不带坐标时在光标当前位置点击（触控板）
        if msg.get("x") is not None and msg.get("y") is not None:
            try:
                worker.submit("move", ox(float(msg["x"])), oy(float(msg["y"])))
            except (TypeError, ValueError):
                pass
        try:
            n = int(msg.get("n", 1) or 1)
        except (TypeError, ValueError):
            n = 1
        worker.submit("click", parse_btn(msg.get("btn", "l")), n)
    elif t == "b":
        worker.submit("button", parse_btn(msg.get("btn", "l")), bool(msg.get("down", True)))
    elif t == "wheel":
        try:
            worker.submit("wheel", float(msg.get("dy", 0) or 0), float(msg.get("dx", 0) or 0))
        except (TypeError, ValueError):
            pass
    elif t == "key":
        k = str(msg.get("k", ""))
        if k:
            worker.submit("press_key", k)
    elif t == "hotkey":
        c = str(msg.get("combo", ""))
        if c:
            worker.submit("hotkey", c)
    elif t == "text":
        s = str(msg.get("s", ""))
        if s:
            worker.submit("type_text", s[:2000])


async def sender_loop(client: Client) -> None:
    hub = client.hub
    loop = asyncio.get_running_loop()
    last_fid = 0
    last_crc = None
    last_send = 0.0
    while not client.closed:
        frame = hub.latest
        if frame is None or frame.fid == last_fid:
            client.frame_event.clear()
            frame = hub.latest
            if frame is None or frame.fid == last_fid:
                try:
                    await asyncio.wait_for(client.frame_event.wait(), 0.5)
                except asyncio.TimeoutError:
                    pass
            continue
        now = loop.time()
        interval = 1.0 / max(1, int(client.view.get("fps", 15)))
        if last_send and now - last_send < interval:
            await asyncio.sleep(max(0.0, interval - (now - last_send)))
            continue
        if frame.crc == last_crc and now - last_send < 1.0:
            # 画面静止：跳过重复帧，每秒保活一帧
            last_fid = frame.fid
            client.frame_event.clear()
            try:
                await asyncio.wait_for(client.frame_event.wait(), 0.25)
            except asyncio.TimeoutError:
                pass
            continue
        try:
            await client.send_binary(frame.data)
        except Exception:
            break
        last_send = loop.time()
        last_fid = frame.fid
        last_crc = frame.crc
        client.sent_in_sec += 1


async def stat_loop(client: Client) -> None:
    hub = client.hub
    while not client.closed:
        await asyncio.sleep(1.0)
        n = client.sent_in_sec
        client.sent_in_sec = 0
        fr = hub.latest
        msg = {
            "t": "stat", "fps": float(n), "cap_fps": hub.cap_fps,
            "out": "%d×%d" % (fr.out_w, fr.out_h) if fr else "-",
            "res": [fr.out_w, fr.out_h] if fr else [0, 0],
            "backend": hub.backend, "want_fps": client.view.get("fps", 15),
            "scale": round(fr.out_w / hub.screen_for(client.view.get("mon", 0))["w"], 2)
            if fr and hub.screen_for(client.view.get("mon", 0))["w"] else client.view.get("scale"),
        }
        try:
            await client.send_json(msg)
        except Exception:
            break


async def ws_reader_loop(client: Client) -> None:
    hub = client.hub
    frag = b""
    frag_op = 0
    while not client.closed:
        try:
            fin, op, data = await ws_read_frame(client.reader)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            break
        if op == 8:  # close
            try:
                await client.send_raw(8, data[:2] if len(data) >= 2 else b"")
            except Exception:
                pass
            break
        if op == 9:  # ping → pong
            try:
                await client.send_raw(10, data)
            except Exception:
                break
            continue
        if op == 10:
            continue
        if op in (1, 2):
            if not fin:
                frag_op = op
                frag = data
                continue
            payload = data
        elif op == 0:
            frag += data
            if not fin:
                continue
            payload = frag
            frag = b""
        else:
            continue
        try:
            msg = json.loads(payload.decode("utf-8"))
        except Exception:
            continue
        if isinstance(msg, dict):
            try:
                await dispatch_command(client, hub, msg)
            except Exception as e:
                log.warning("dispatch %s 失败: %s", msg.get("t"), e)


async def serve_ws(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, ip: str, hub: FrameHub) -> None:
    client = Client(hub, reader, writer, ip)
    hub.add_client(client)
    sender = asyncio.create_task(sender_loop(client))
    stats = asyncio.create_task(stat_loop(client))
    try:
        await client.send_json(hub.info_msg())
    except Exception:
        pass
    try:
        await ws_reader_loop(client)
    finally:
        client.closed = True
        client.notify()
        for t in (sender, stats):
            t.cancel()
        await asyncio.gather(sender, stats, return_exceptions=True)
        hub.remove_client(client)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
_HTTP_REASONS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
                 404: "Not Found", 405: "Method Not Allowed", 413: "Payload Too Large",
                 429: "Too Many Requests", 500: "Internal Server Error"}


SECURITY_HEADERS = [
    "X-Content-Type-Options: nosniff",
    "X-Frame-Options: DENY",
    "Referrer-Policy: no-referrer",
    "Permissions-Policy: camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' ws: wss:; "
    "font-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
]


async def http_reply(writer: asyncio.StreamWriter, status: int, body: bytes = b"",
                     ctype: str = "text/plain; charset=utf-8", headers: list[str] | None = None) -> None:
    hdr = ["HTTP/1.1 %d %s" % (status, _HTTP_REASONS.get(status, "OK")),
           "Server: RemoteDesk-Linux/%s" % VERSION,
           "Content-Length: %d" % len(body),
           "Connection: close",
           "Content-Type: %s" % ctype,
           "Cache-Control: no-store"]
    hdr.extend(SECURITY_HEADERS)
    if headers:
        hdr.extend(headers)
    writer.write(("\r\n".join(hdr) + "\r\n\r\n").encode("latin-1"))
    if body:
        writer.write(body)
    await writer.drain()


async def http_json(writer, status: int, obj: dict, headers: list[str] | None = None) -> None:
    await http_reply(writer, status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                     "application/json; charset=utf-8", headers)


def _norm_hostport(netloc: str, scheme: str) -> str:
    n = netloc.strip().lower()
    if scheme == "http" and n.endswith(":80"):
        n = n[:-3]
    elif scheme == "https" and n.endswith(":443"):
        n = n[:-4]
    return n


def origin_matches(headers: dict) -> bool:
    """浏览器跨站请求/WebSocket 防护：如果带 Origin，必须与 Host 同源；无 Origin 的原生客户端放行。"""
    origin = headers.get("origin")
    if not origin:
        return True
    host = headers.get("host", "")
    if not host:
        return False
    try:
        u = urllib.parse.urlsplit(origin.strip())
    except Exception:
        return False
    if u.scheme not in ("http", "https") or not u.netloc:
        return False
    return _norm_hostport(u.netloc, u.scheme) == _norm_hostport(host, u.scheme)


class LoginGuard:
    """登录/配对限流：单 IP 5 次失败锁 120 秒；全局限流防止 IPv6 轮换绕过。"""

    def __init__(self, max_fail: int = 5, lock_sec: int = 120,
                 global_max: int = 30, global_window: int = 60):
        self.max_fail = max_fail
        self.lock_sec = lock_sec
        self.global_max = global_max
        self.global_window = global_window
        self.fails: dict[str, dict] = {}
        self.global_fails: collections.deque = collections.deque()

    def _prune(self, now: float) -> None:
        for ip, r in list(self.fails.items()):
            if r.get("until") and r["until"] <= now:
                self.fails.pop(ip, None)
            elif not r.get("until") and now - r.get("t", now) > self.lock_sec:
                self.fails.pop(ip, None)
        while self.global_fails and now - self.global_fails[0] > self.global_window:
            self.global_fails.popleft()

    def blocked(self, ip: str) -> bool:
        now = time.time()
        self._prune(now)
        if len(self.global_fails) >= self.global_max:
            return True
        r = self.fails.get(ip)
        return bool(r and r["until"] > now)

    def fail(self, ip: str) -> None:
        now = time.time()
        self._prune(now)
        self.global_fails.append(now)
        r = self.fails.setdefault(ip, {"n": 0, "until": 0.0, "t": now})
        r["n"] += 1
        r["t"] = now
        if r["n"] >= self.max_fail:
            r["until"] = now + self.lock_sec
            r["n"] = 0

    def ok(self, ip: str) -> None:
        self.fails.pop(ip, None)


def cookie_token(headers: dict) -> str:
    raw = headers.get("cookie", "")
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == "rd_sid":
            return v
    return ""


async def broadcast_json(hub: FrameHub, obj: dict) -> None:
    for c in list(hub.clients.values()):
        try:
            await c.send_json(obj)
        except Exception:
            pass


MANIFEST = {
    "name": "RemoteDesk 远程控制", "short_name": "RemoteDesk", "start_url": "/",
    "display": "standalone", "orientation": "any",
    "background_color": "#0b1220", "theme_color": "#0b1220",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}],
}

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2563eb"/><stop offset="1" stop-color="#06b6d4"/></linearGradient></defs>
<rect width="512" height="512" rx="112" fill="url(#g)"/>
<rect x="96" y="120" width="320" height="208" rx="22" fill="#0b1220"/>
<rect x="120" y="144" width="272" height="160" rx="10" fill="#e0f2fe"/>
<rect x="136" y="160" width="120" height="14" rx="7" fill="#2563eb"/>
<rect x="136" y="186" width="200" height="10" rx="5" fill="#7dd3fc"/>
<rect x="136" y="206" width="160" height="10" rx="5" fill="#7dd3fc"/>
<rect x="216" y="328" width="80" height="28" rx="8" fill="#0b1220"/>
<rect x="168" y="356" width="176" height="20" rx="10" fill="#0b1220"/>
<circle cx="384" cy="384" r="72" fill="#0b1220"/>
<path d="M350 384a34 34 0 0 1 68 0M366 384a18 18 0 0 1 36 0" stroke="#22d3ee" stroke-width="12" fill="none" stroke-linecap="round"/>
<circle cx="384" cy="384" r="8" fill="#22d3ee"/>
</svg>
"""


class HttpApp:
    def __init__(self, hub: FrameHub, cfg: Config, is_tls: bool = False):
        self.hub = hub
        self.cfg = cfg
        self.is_tls = is_tls
        self.guard = LoginGuard()
        self.pair_guard = LoginGuard(max_fail=8, lock_sec=60, global_max=60, global_window=60)

    def authed(self, headers: dict) -> bool:
        tok = cookie_token(headers)
        return bool(tok) and hmac.compare_digest(tok, self.cfg.sid_token())

    def session_cookie(self, value: str, max_age: int = 2592000) -> str:
        c = "rd_sid=%s; Path=/; HttpOnly; Max-Age=%d; SameSite=Lax" % (value, max_age)
        if self.is_tls:
            c += "; Secure"
        return c

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername") or ("?", 0)
        ip = str(peer[0])
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
            except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError, ConnectionError):
                return
            lines = head.decode("latin-1").split("\r\n")
            if not lines or not lines[0]:
                return
            parts = lines[0].split()
            if len(parts) < 2:
                await http_reply(writer, 400, b"bad request")
                return
            method, target = parts[0].upper(), parts[1]
            path, _, _query = target.partition("?")
            headers: dict[str, str] = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if not origin_matches(headers):
                await http_json(writer, 403, {"ok": False, "error": "cross-origin request blocked"})
                return

            # WebSocket 升级
            if headers.get("upgrade", "").lower() == "websocket" and path in ("/", "/ws"):
                if not self.authed(headers):
                    await http_json(writer, 401, {"ok": False, "error": "unauthorized"})
                    return
                key = headers.get("sec-websocket-key")
                if not key:
                    await http_reply(writer, 400, b"missing key")
                    return
                accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
                writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                              "Sec-WebSocket-Accept: %s\r\n\r\n" % accept).encode("latin-1"))
                await writer.drain()
                await serve_ws(reader, writer, ip, self.hub)
                return

            body = b""
            try:
                clen = int(headers.get("content-length") or 0)
            except ValueError:
                clen = -1
            if clen < 0:
                await http_reply(writer, 400, b"bad content-length")
                return
            if clen > 0:
                if clen > 1_000_000:
                    await http_reply(writer, 413, b"too large")
                    return
                try:
                    body = await asyncio.wait_for(reader.readexactly(clen), 10)
                except Exception:
                    return

            await self.route(method, path, headers, body, writer, ip)
        except (ConnectionError, OSError, asyncio.IncompleteReadError):
            pass
        except Exception as e:
            log.exception("HTTP 处理异常: %s", e)
            try:
                await http_reply(writer, 500, b"server error")
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def route(self, method: str, path: str, headers: dict, body: bytes,
                    writer: asyncio.StreamWriter, ip: str) -> None:
        cfg = self.cfg
        web = cfg.web_path()

        if method == "GET" and path in ("/", "/index.html"):
            try:
                with open(os.path.join(web, "index.html"), "rb") as f:
                    data = f.read()
            except OSError:
                await http_reply(writer, 500, b"web/index.html missing")
                return
            await http_reply(writer, 200, data, "text/html; charset=utf-8")
            return

        if method == "GET" and path == "/manifest.webmanifest":
            await http_reply(writer, 200, json.dumps(MANIFEST, ensure_ascii=False).encode("utf-8"),
                             "application/manifest+json; charset=utf-8")
            return

        if method == "GET" and path == "/icon.svg":
            await http_reply(writer, 200, ICON_SVG.encode("utf-8"), "image/svg+xml")
            return

        if method == "GET" and path == "/favicon.ico":
            await http_reply(writer, 200, ICON_SVG.encode("utf-8"), "image/svg+xml")
            return

        if path == "/api/login":
            if method != "POST":
                await http_json(writer, 405, {"ok": False, "error": "method not allowed"})
                return
            if self.guard.blocked(ip):
                await http_json(writer, 429, {"ok": False, "error": "失败次数过多，请 2 分钟后再试"})
                return
            try:
                payload = json.loads(body.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            pwd = str(payload.get("password", ""))
            if pwd and hmac.compare_digest(pwd, cfg.password):
                self.guard.ok(ip)
                await http_json(writer, 200, {"ok": True, "ver": VERSION},
                                ["Set-Cookie: " + self.session_cookie(cfg.sid_token())])
                log.info("登录成功: %s", ip)
            else:
                self.guard.fail(ip)
                await asyncio.sleep(0.35)
                await http_json(writer, 401, {"ok": False, "error": "密码错误"})
                log.warning("登录失败: %s", ip)
            return

        if path == "/api/pair":
            if method != "POST":
                await http_json(writer, 405, {"ok": False, "error": "method not allowed"})
                return
            if self.pair_guard.blocked(ip):
                await http_json(writer, 429, {"ok": False, "error": "尝试次数过多，请稍后再试"})
                return
            try:
                payload = json.loads(body.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            tok = str(payload.get("token", "") or "")
            valid = bool(tok) and any(hmac.compare_digest(tok, t) for t in cfg.pair_tokens())
            if valid:
                self.pair_guard.ok(ip)
                await http_json(writer, 200, {"ok": True, "ver": VERSION},
                                ["Set-Cookie: " + self.session_cookie(cfg.sid_token())])
                log.info("二维码自动登录成功: %s", ip)
            else:
                self.pair_guard.fail(ip)
                await asyncio.sleep(0.35)
                await http_json(writer, 401, {"ok": False, "error": "二维码已过期或无效"})
                log.warning("二维码配对失败: %s", ip)
            return

        if path == "/api/logout":
            if method != "POST":
                await http_json(writer, 405, {"ok": False, "error": "method not allowed"})
                return
            await http_json(writer, 200, {"ok": True},
                            ["Set-Cookie: " + self.session_cookie("", 0)])
            return

        if path == "/api/check":
            if self.authed(headers):
                await http_json(writer, 200, {"ok": True, "ver": VERSION, "platform": "linux",
                                              "backend": self.hub.backend, "input": self.hub.input_ok,
                                              "allow_input": bool(self.hub.allow_input)})
            else:
                await http_json(writer, 401, {"ok": False, "error": "unauthorized"})
            return

        if path == "/api/info":
            if not self.authed(headers):
                await http_json(writer, 401, {"ok": False, "error": "unauthorized"})
                return
            info = self.hub.info_msg()
            info["ok"] = True
            info["addresses"] = get_addresses(cfg.port, "https" if self.is_tls else "http")
            info["port"] = cfg.port
            await http_json(writer, 200, info)
            return

        if path == "/api/control":
            if not self.authed(headers):
                await http_json(writer, 401, {"ok": False, "error": "unauthorized"})
                return
            if method != "POST":
                await http_json(writer, 405, {"ok": False, "error": "method not allowed"})
                return
            try:
                payload = json.loads(body.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            val = payload.get("allow_input")
            if not isinstance(val, bool):
                await http_json(writer, 400, {"ok": False, "error": "allow_input 必须是 true 或 false"})
                return
            self.hub.allow_input = val
            cfg.allow_input = val
            try:
                cfg.save()
            except Exception as e:
                log.warning("保存 allow_input 失败: %s", e)
            await broadcast_json(self.hub, {"t": "control", "allow_input": val})
            log.info("远程控制开关: allow_input=%s（%s）", val, ip)
            await http_json(writer, 200, {"ok": True, "allow_input": val})
            return

        await http_reply(writer, 404, b"not found")


# --------------------------------------------------------------------------
# 主程序
# --------------------------------------------------------------------------
def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")


def _wayland_plan(requested: str = "auto") -> dict:
    if wayland_compat is not None:
        try:
            return wayland_compat.remote_desk_plan(env=os.environ, requested=requested)
        except Exception as e:  # noqa: BLE001
            return {"session": "none", "backend": "none",
                    "capture": {"supported": False, "reason": "兼容判定异常：%s" % e},
                    "input": {"supported": False, "reason": ""},
                    "degrade": [str(e)], "note": ""}
    return {"session": "none", "backend": "none",
            "capture": {"supported": False, "reason": "wayland_compat 未加载"},
            "input": {"supported": False, "reason": ""}, "degrade": [], "note": ""}


def pick_backend(hub: FrameHub, cfg: Config, requested: str = "auto") -> str:
    """决定采集管线类型并初始化 Hub 元信息。返回 'ffmpeg' / 'xlib' / 'poll' / 'portal' / 'none'。"""
    plan = _wayland_plan(requested)
    hub.plan = plan
    hub.backend_requested = requested
    disp = os.environ.get("DISPLAY", "")
    wayland = os.environ.get("WAYLAND_DISPLAY", "")
    hub.display_name = disp

    if plan["backend"] == "portal":
        hub.screen_size = (0, 0)
        hub.backend = "portal:ScreenCast / RemoteDesktop（PipeWire）"
        hub.backend_kind = "portal"
        hub.max_fps = min(30, cfg.max_fps) if cfg.max_fps > 0 else 30
        return "portal"
    if plan["backend"] == "none":
        hub.backend = "none"
        hub.backend_kind = "none"
        reason = "；".join(plan.get("degrade") or [plan["capture"].get("reason", "无可用抓屏后端")])
        hub.pipeline_error = reason or plan.get("note", "当前会话没有可用的抓屏后端")
        return "none"

    if disp:
        x11 = probe_x11()
        hub.x11 = x11
        if x11["ok"]:
            hub.screen_size = (x11["w"], x11["h"])
            hub.monitors = x11["monitors"]
        if ffmpeg_has_x11grab() and x11["ok"]:
            ver_major, ver_str = ffmpeg_version()
            # ffmpeg 4.x 的 x11grab 在 -framerate > 60 时会异常刷帧（实测 ~400fps），自动限 60
            cap = 120 if ver_major >= 5 else 60
            hub.max_fps = min(cap, cfg.max_fps) if cfg.max_fps > 0 else cap
            hub.backend = "ffmpeg-x11grab (ffmpeg %s)" % ver_str
            hub.backend_kind = "ffmpeg"
            return "ffmpeg"
        # 没有 ffmpeg：回退 Xlib
        try:
            import Xlib.display  # noqa
            import PIL  # noqa
            hub.max_fps = min(15, cfg.max_fps) if cfg.max_fps > 0 else 10
            hub.backend = "xlib-pillow (回退，帧率较低)"
            hub.backend_kind = "xlib"
            return "xlib"
        except Exception as e:
            hub.pipeline_error = "没有可用的抓屏后端: %s" % e
    if wayland or cfg.capture_cmd:
        # 注意：走到这里说明 plan 未判定为 portal；纯 Wayland 且无 portal 时不得用 grim 冒充
        if plan["session"] == "wayland":
            hub.backend = "none"
            hub.backend_kind = "none"
            hub.pipeline_error = "纯 Wayland 会话且 portal 不可用，不回退 X11/grim 抓屏：" + \
                (plan["capture"].get("reason", "") or "缺少 ScreenCast 接口或 PipeWire 消费端")
            return "none"
        cmd = cfg.capture_cmd
        if not cmd and shutil.which("grim"):
            cmd = ["grim", "-t", "png", "-"]
        if cmd:
            hub.max_fps = min(10, cfg.max_fps) if cfg.max_fps > 0 else 5
            hub.backend = "wayland-poll (%s，实验性)" % os.path.basename(cmd[0])
            hub.backend_kind = "poll"
            return "poll"
        hub.pipeline_error = "纯 Wayland 会话需要 grim（或配置 capture_cmd）；推荐改用 Xorg 会话"
    elif not disp:
        hub.pipeline_error = "未检测到 DISPLAY（X11）或 WAYLAND_DISPLAY，无法抓屏"
    hub.backend = "none"
    hub.backend_kind = "none"
    return "none"


def start_input(hub: FrameHub) -> None:
    plan = getattr(hub, "plan", {}) or {}
    if hub.backend_kind == "portal":
        inp = plan.get("input") or {}
        if not inp.get("supported"):
            hub.input_ok = False
            hub.input_error = "portal 输入不可用：" + (inp.get("reason", "RemoteDesktop 接口未提供"))
            return
        if portal_backend is None:
            hub.input_ok = False
            hub.input_error = "portal 后端模块未加载（缺少 portal_backend.py）"
            return
        sess = getattr(hub, "portal_session", None)
        if sess is None or not getattr(sess, "ok", False):
            sess = portal_backend.PortalSession.open("remotedesktop", env=os.environ)
            hub.portal_session = sess
        if not getattr(sess, "ok", False):
            hub.input_ok = False
            hub.input_error = "portal RemoteDesktop 会话不可用：" + getattr(sess, "reason", "未知错误")
            return
        w = InputWorker("portal", session=sess)
        w.start()
        w.ready.wait(3.0)
        hub.input_worker = w
        if w.backend is not None:
            hub.input_ok = True
            hub.input_error = ""
        else:
            hub.input_ok = False
            hub.input_error = w.error or "portal 输入后端初始化失败"
        return
    disp = os.environ.get("DISPLAY", "")
    if not disp:
        hub.input_ok = False
        hub.input_error = "无 X11 DISPLAY（纯 Wayland 无法注入输入，请用 Xorg 会话）"
        return
    kind = "xlib"
    try:
        import Xlib.display  # noqa
        import Xlib.ext.xtest  # noqa
    except Exception:
        kind = "xdo" if shutil.which("xdotool") else "none"
    if kind == "none":
        hub.input_ok = False
        hub.input_error = "需要 python3-xlib 或 xdotool 才能注入输入"
        return
    w = InputWorker(kind)
    w.start()
    w.ready.wait(3.0)
    hub.input_worker = w
    if w.backend is not None:
        hub.input_ok = True
        hub.input_error = ""
    else:
        hub.input_ok = False
        hub.input_error = w.error or "输入后端初始化失败"


async def amain(args) -> int:
    cfg = Config(args.config)
    if args.port:
        cfg.port = int(args.port)
    if args.bind:
        cfg.bind = args.bind
    if args.password:
        cfg.password = args.password
    setup_logging(args.log_level)

    loop = asyncio.get_running_loop()
    hub = FrameHub(loop, cfg)
    requested = getattr(args, "backend", None) or os.environ.get("AUGUS_RD_BACKEND", "auto")
    if requested not in ("auto", "portal", "x11", "none"):
        requested = "auto"
    kind = pick_backend(hub, cfg, requested=requested)
    start_input(hub)
    log.info("%s v%s 启动：后端=%s 输入=%s 屏幕=%dx%d", APP_NAME, VERSION, hub.backend,
             "可用" if hub.input_ok else ("不可用(%s)" % hub.input_error), hub.screen_size[0], hub.screen_size[1])

    pipeline = None
    if kind == "ffmpeg":
        pipeline = FfmpegPipeline(hub)
    elif kind == "xlib":
        pipeline = XlibPipeline(hub)
    elif kind == "poll":
        pipeline = PollPipeline(hub, cfg.capture_cmd)
    elif kind == "portal":
        pipeline = PortalPipeline(hub, need_input=bool(hub.plan.get("input", {}).get("supported")))
        hub.portal_session = None
    if pipeline:
        pipeline.start()

    tls_cert = args.tls_cert or cfg.tls_cert
    tls_key = args.tls_key or cfg.tls_key
    ssl_ctx = None
    if tls_cert or tls_key:
        if not (tls_cert and tls_key):
            log.error("TLS 需要同时提供证书与私钥（--tls-cert / --tls-key 或配置 tls_cert / tls_key）")
            return 4
        try:
            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ssl_ctx.load_cert_chain(tls_cert, tls_key)
        except Exception as e:
            log.error("TLS 证书/私钥加载失败: %s", e)
            return 4

    app = HttpApp(hub, cfg, is_tls=ssl_ctx is not None)
    server = None
    bind_err = None
    binds = []
    b = (cfg.bind or "::").strip()
    if b in ("::", "[::]"):
        binds = [("::", True), ("0.0.0.0", False)]
    else:
        binds = [(b.strip("[]"), False)]
    for host, dual in binds:
        kwargs = {"reuse_address": True}
        if dual and socket.has_ipv6:
            try:
                import socket as _s
                sock = _s.socket(_s.AF_INET6, _s.SOCK_STREAM)
                sock.setsockopt(_s.SOL_SOCKET, _s.SO_REUSEADDR, 1)
                sock.setsockopt(_s.IPPROTO_IPV6, _s.IPV6_V6ONLY, 0)
                sock.bind((host, cfg.port))
                sock.listen(128)
                sock.setblocking(False)
                server = await asyncio.start_server(app.handle, sock=sock, ssl=ssl_ctx)
                break
            except OSError as e:
                bind_err = e
                continue
        try:
            server = await asyncio.start_server(app.handle, host=host, port=cfg.port, ssl=ssl_ctx, **kwargs)
            break
        except OSError as e:
            bind_err = e
    if server is None:
        log.error("监听端口 %d 失败: %s（可能已有实例在运行）", cfg.port, bind_err)
        return 3

    pidfile = args.pidfile or runtime_pidfile()
    try:
        os.makedirs(os.path.dirname(pidfile), exist_ok=True)
        with open(pidfile, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError as e:
        log.warning("写 pidfile %s 失败: %s", pidfile, e)
        pidfile = None

    stop_evt = asyncio.Event()

    def _on_signal(*_a):
        try:
            loop.call_soon_threadsafe(stop_evt.set)
        except Exception:
            pass

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            loop.add_signal_handler(sig, _on_signal)
        except (NotImplementedError, RuntimeError):
            signal.signal(sig, _on_signal)

    log.info("已监听 %s:%d（%s%s）", cfg.bind, cfg.port, "IPv6+IPv4 双栈" if binds and binds[0][1] else cfg.bind,
             "，TLS/HTTPS" if ssl_ctx else "")
    try:
        await stop_evt.wait()
    finally:
        log.info("正在停止…")
        server.close()
        try:
            await server.wait_closed()
        except Exception:
            pass
        if pipeline:
            pipeline.stop()
            pipeline.join(timeout=1.5)
        if hub.input_worker:
            hub.input_worker.stop()
        if pidfile:
            try:
                with open(pidfile, "r", encoding="utf-8") as f:
                    if f.read().strip() == str(os.getpid()):
                        os.unlink(pidfile)
            except OSError:
                pass
        log.info("已退出")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="remotedesk_server.py", description="RemoteDesk for Linux server")
    ap.add_argument("--config", default=None, help="config.json 路径")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--bind", default=None)
    ap.add_argument("--password", default=None, help="临时覆盖密码（不写回配置文件）")
    ap.add_argument("--tls-cert", default=None, help="TLS 证书 PEM 路径（可选）")
    ap.add_argument("--tls-key", default=None, help="TLS 私钥 PEM 路径（可选）")
    ap.add_argument("--pidfile", default=None)
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--backend", default=None, choices=["auto", "portal", "x11", "none"],
                    help="采集/输入后端：auto 自动选择，portal 强制 xdg-desktop-portal，x11 强制 X11，none 停用")
    ap.add_argument("--version", action="version", version="RemoteDesk for Linux %s" % VERSION)
    args = ap.parse_args()
    try:
        return asyncio.run(amain(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())