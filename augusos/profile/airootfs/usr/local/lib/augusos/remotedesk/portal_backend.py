#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— xdg-desktop-portal 远程桌面后端（ScreenCast / RemoteDesktop）。

本模块通过会话 D-Bus 真实调用 xdg-desktop-portal 的：
  * org.freedesktop.portal.ScreenCast  : CreateSession → SelectSources → Start →
    OpenPipeWireRemote，拿到 PipeWire 流的 node_id 与远端 fd；
  * org.freedesktop.portal.RemoteDesktop: CreateSession → SelectSources → Start →
    NotifyPointerMotionAbsolute / NotifyPointerButton / NotifyKeyboardKeycode /
    NotifyKeyboardKeysym 注入键鼠输入。

诚实边界（务必如实理解，不要把这里当成已经跑通真实采集）：
  1. 所有 D-Bus 调用都经由真实子进程（gdbus 或 busctl，可用 AUGUS_PORTAL_GDBUS /
     AUGUS_PORTAL_BUSCTL 或 PATH / AUGUS_WAYLAND_TOOL_PATH 注入 fake 二进制测试）。
  2. CreateSession 的标准流程是：调用返回一个 Request 对象路径，门户随后在该 Request
     的 Response 信号里回传 session_handle。一次性 CLI 工具不便长期挂起监听信号，
     本实现的做法是：先解析 CreateSession 回复里直接给出的 session_handle；若只拿到
     Request 路径，则在超时窗口内轮询 `/org/freedesktop/portal/desktop/session/`
     前缀下新出现的会话对象。真实合成器下该轮询通常立刻命中；若门户实现只走信号、
     不在对象树提前暴露会话，这里会如实返回超时失败，而不是伪造一个会话句柄。
  3. OpenPipeWireRemote 返回的 fd 是 PipeWire 远端文件描述符；能否产出真实帧还取决于
     系统里是否存在 PipeWire 帧消费端（gst-launch-1.0 + pipewiresrc / ffmpeg
     pipewire 输入）。缺少消费端时，采集阶段必须诚实返回 unavailable，不允许用
     X11 抓屏冒充 portal 抓屏。
  4. 纯标准库，不依赖 dbus-python / GTK / python-xlib。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

PORTAL_DEST = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
IFACE_SCREENCAST = "org.freedesktop.portal.ScreenCast"
IFACE_REMOTEDESKTOP = "org.freedesktop.portal.RemoteDesktop"

CURSOR_MODE_HIDDEN = 1
CURSOR_MODE_EMBEDDED = 2
CAPABILITY_POINTER = 1
CAPABILITY_KEYBOARD = 2
CAPABILITY_TOUCH = 4

SESSION_PREFIX = "/org/freedesktop/portal/desktop/session/"
REQUEST_PREFIX = "/org/freedesktop/portal/desktop/request/"

_DEFAULT_TIMEOUT = 6.0


# ---------------------------------------------------------------------------
# 工具探测与 D-Bus 调用
# ---------------------------------------------------------------------------
def _which(name: str, env: dict) -> str:
    tool_path = env.get("AUGUS_WAYLAND_TOOL_PATH")
    if tool_path:
        for d in tool_path.split(os.pathsep):
            if d:
                cand = os.path.join(d, name)
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    return cand
    return shutil.which(name, path=env.get("PATH") or None) or ""


def detect_tool(env: dict | None = None) -> tuple[str, str]:
    """返回 (工具路径, 'gdbus'|'busctl')；找不到返回 ('', '')。"""
    env = env or os.environ
    gdbus = env.get("AUGUS_PORTAL_GDBUS") or _which("gdbus", env)
    if gdbus:
        return gdbus, "gdbus"
    busctl = env.get("AUGUS_PORTAL_BUSCTL") or _which("busctl", env)
    if busctl:
        return busctl, "busctl"
    return "", ""


def _session_bus(env: dict) -> str:
    addr = (env.get("DBUS_SESSION_BUS_ADDRESS") or "").strip()
    if addr:
        return addr
    rt = (env.get("XDG_RUNTIME_DIR") or "").strip()
    if rt and os.path.exists(os.path.join(rt, "bus")):
        return "unix:path=" + os.path.join(rt, "bus")
    return ""


def _gvariant_dict(options: dict) -> str:
    """把选项字典序列化为 gdbus/busctl 可读的 GVariant dict 字符串（尽力而为）。"""
    parts = []
    for k, v in options.items():
        if isinstance(v, bool):
            parts.append("%s: %s" % (k, "true" if v else "false"))
        elif isinstance(v, int):
            parts.append("%s: %d" % (k, v))
        elif isinstance(v, str):
            parts.append("%s: '%s'" % (k, v.replace("'", "\\'")))
        else:
            parts.append("%s: %s" % (k, v))
    return "{" + ", ".join(parts) + "}"


def _build_argv(tool: str, kind: str, method: str, iface: str,
                object_path: str, options: dict, signal: str) -> list[str]:
    if kind == "gdbus":
        argv = [tool, "call", "--session", "--dest", PORTAL_DEST,
                "--object-path", object_path, "--method", "%s.%s" % (iface, method)]
        if options:
            argv.append(_gvariant_dict(options))
        return argv
    # busctl: busctl --user call DEST IFACE METHOD <sig> <args...>
    argv = [tool, "--user", "call", PORTAL_DEST, iface, method]
    if options:
        argv.append(signal or "a{sv}")
        for k, v in options.items():
            argv += [k, _gvariant_dict({"v": v})]
    return argv


def _run(argv: list[str], env: dict, timeout: float) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, errors="replace", timeout=timeout, env=env)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except FileNotFoundError as exc:
        return 127, "", "找不到 D-Bus 工具：%s" % exc
    except subprocess.TimeoutExpired:
        return 124, "", "D-Bus 调用超时（%.1fs）" % timeout
    except Exception as exc:  # noqa: BLE001
        return 1, "", "%s: %s" % (type(exc).__name__, exc)


# ---------------------------------------------------------------------------
# 回复解析（兼容 gdbus 输出形态）
# ---------------------------------------------------------------------------
_OBJ_RE = re.compile(r"/org/freedesktop/portal/desktop/(?:session|request)/[A-Za-z0-9_/.-]+")


def parse_objectpath(text: str) -> str:
    m = _OBJ_RE.search(text or "")
    return m.group(0) if m else ""


def _split_top(body: str) -> list:
    """按顶层逗号切分 GVariant 文本（尊重括号与引号嵌套）。"""
    parts, cur, depth, quote = [], [], 0, None
    for ch in body or "":
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            cur.append(ch)
            continue
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def _parse_scalar(token: str):
    """解析单个 GVariant 标量：支持 <...> 变体包装、uint32 等数值、引号字符串、元组/数组。"""
    token = (token or "").strip()
    while len(token) >= 2 and token[0] == "<" and token[-1] == ">":
        token = token[1:-1].strip()
    if len(token) >= 2 and token[0] == "'" and token[-1] == "'":
        return token[1:-1]
    m = re.fullmatch(r"(?:uint32|int32|uint16|int16|uint64|int64|byte|objectpath|double)\s+(.+)", token, re.S)
    if m:
        return _parse_scalar(m.group(1))
    if token in ("true", "false"):
        return token == "true"
    if re.fullmatch(r"-?\d+", token):
        return int(token)
    if len(token) >= 2 and token[0] == "(" and token[-1] == ")":
        return [_parse_scalar(p) for p in _split_top(token[1:-1])]
    if len(token) >= 2 and token[0] == "[" and token[-1] == "]":
        return [_parse_scalar(p) for p in _split_top(token[1:-1])]
    return token


def parse_dict(text: str) -> dict:
    """尽力解析 GVariant dict 文本：{'k': <v>, ...} → dict（嵌套元组/数组转为 list）。"""
    out: dict = {}
    if not text:
        return out
    m = re.search(r"\{([^{}]*)\}", text)
    if not m:
        return out
    body = m.group(1)
    for pair in _split_top(body):
        if ":" not in pair:
            continue
        k, v = pair.split(":", 1)
        out[_parse_scalar(k.strip())] = _parse_scalar(v)
    return out


def _stream_chunk(chunk: str):
    """解析单条流：支持 (uint32 node, {...}) 与 {'node_id': ...} 两种形态。"""
    chunk = (chunk or "").strip()
    while len(chunk) >= 2 and chunk[0] == "<" and chunk[-1] == ">":
        chunk = chunk[1:-1].strip()
    if not chunk:
        return None
    node, props = None, {}
    if chunk.startswith("("):
        items = _split_top(chunk[1:-1])
        if items:
            head = _parse_scalar(items[0])
            if isinstance(head, int):
                node = head
            if len(items) > 1 and items[1].strip().startswith("{"):
                props = parse_dict(items[1])
    elif chunk.startswith("{"):
        props = parse_dict(chunk)
        node = props.get("node_id", props.get("id"))
    else:
        return None
    if node is None:
        return None
    width, height = props.get("width"), props.get("height")
    size = props.get("size")
    if isinstance(size, list) and len(size) >= 2:
        width = width if width is not None else size[0]
        height = height if height is not None else size[1]
    return {"node_id": node, "width": width, "height": height, "position": props.get("position")}


def parse_streams(text: str) -> list:
    """从 Start 回复里提取流列表（node_id / width / height / position）。

    兼容真实 gdbus 输出：({'streams': <[(uint32 42, {'size': <(uint32 1280, uint32 720)>,
    'position': <(int32 0, int32 0)>, 'id': <'augus'>})]>})。
    """
    streams = []
    text = text or ""
    m = re.search(r"streams['\"]?\s*:\s*<?\s*\[(.*)\]", text, re.S)
    body = m.group(1) if m else text
    for chunk in _split_top(body):
        item = _stream_chunk(chunk)
        if item:
            streams.append(item)
    return streams


def _denied(text: str) -> bool:
    return bool(re.search(r"[Dd]enied|Permission denied|result\s+1\b|已拒绝", text or ""))


# ---------------------------------------------------------------------------
# 会话封装
# ---------------------------------------------------------------------------
class PortalError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class PortalSession:
    """一次 portal 远程桌面会话的真实句柄封装。

    用法（真实调用方）：
        sess = PortalSession.open("both", env=os.environ)
        if not sess.ok:
            ...  # 读 sess.reason，诚实降级
        sess.start()
        fd = sess.open_pipewire_remote()
    """

    def __init__(self, mode: str, env: dict, timeout: float = _DEFAULT_TIMEOUT):
        self.mode = mode  # "screencast" | "remotedesktop" | "both"
        self.env = env or dict(os.environ)
        self.timeout = timeout
        self.ok = False
        self.reason = ""
        self.tool = ""
        self.tool_kind = ""
        self.session_handle = ""
        self.request_path = ""
        self.streams: list[dict] = []
        self.node_id = None
        self.width = 0
        self.height = 0
        self.restore_token = ""
        self.pipewire_fd = -1
        self.calls: list[list[str]] = []  # 记录 argv，便于测试与排障
        self._closed = False

    # ---- 内部工具 ----
    def _fail(self, reason: str) -> None:
        self.ok = False
        self.reason = reason

    def _call(self, iface: str, method: str, object_path: str,
              options: dict, signal: str = "a{sv}") -> str:
        argv = _build_argv(self.tool, self.tool_kind, method, iface, object_path,
                            options, signal)
        self.calls.append(argv)
        rc, out, err = _run(argv, self.env, self.timeout)
        if rc == 127:
            raise PortalError("缺少 gdbus/busctl 命令行工具，无法调用 xdg-desktop-portal")
        if rc == 124:
            raise PortalError("portal 响应超时（%.1fs），未在授权窗口内拿到会话" % self.timeout)
        if rc != 0:
            detail = (err or out or "").strip().splitlines()[-1:]
            raise PortalError("portal 调用 %s.%s 失败：%s" % (iface.split(".")[-1], method,
                                                              detail[0] if detail else "退出码 %d" % rc))
        if _denied(out):
            raise PortalError("用户在授权弹窗中拒绝了屏幕共享 / 远程桌面授权")
        return out

    def _wait_session_handle(self, request_path: str, options: dict) -> str:
        """CreateSession 回复只给 Request 路径时，轮询会话对象树拿到 session_handle。

        边界见模块 docstring 第 2 条；拿不到就抛超时错误，不伪造句柄。
        """
        if request_path.startswith(SESSION_PREFIX):
            return request_path
        deadline = time.monotonic() + self.timeout
        introspect = self.tool
        while time.monotonic() < deadline:
            # 轮询会话前缀下是否已有新对象（真实门户会在授权后创建 session 对象）
            rc, out, _ = _run([introspect, "introspect", "--session", "--dest", PORTAL_DEST,
                                "--object-path", SESSION_PREFIX.rstrip("/")],
                               self.env, 2.0)
            if rc == 0:
                objs = _OBJ_RE.findall(out)
                for o in objs:
                    if o.startswith(SESSION_PREFIX):
                        return o
            time.sleep(0.15)
        raise PortalError("CreateSession 只返回 Request 路径，等待 session_handle 超时")

    # ---- 生命周期 ----
    @classmethod
    def open(cls, mode: str, env: dict | None = None,
             timeout: float = _DEFAULT_TIMEOUT) -> "PortalSession":
        sess = cls(mode, env or dict(os.environ), timeout=timeout)
        try:
            sess._open()
        except PortalError as exc:
            sess._fail(exc.reason)
        except Exception as exc:  # noqa: BLE001
            sess._fail("portal 会话初始化异常：%s: %s" % (type(exc).__name__, exc))
        return sess

    def _open(self) -> None:
        if not _session_bus(self.env):
            raise PortalError("无会话 D-Bus（DBUS_SESSION_BUS_ADDRESS 未设置），无法连接 xdg-desktop-portal")
        tool, kind = detect_tool(self.env)
        if not tool:
            raise PortalError("缺少 gdbus/busctl 命令行工具，无法调用 xdg-desktop-portal")
        self.tool, self.tool_kind = tool, kind

        handle_token = "augus_%d" % (int(time.time() * 1000) % 0x7FFFFFFF)
        if self.mode in ("screencast", "both"):
            self._create_screencast(handle_token)
        if self.mode in ("remotedesktop", "both"):
            self._create_remotedesktop(handle_token)
        self.ok = True

    def _create_screencast(self, handle_token: str) -> None:
        options = {"handle_token": handle_token, "session_type": "screen"}
        out = self._call(IFACE_SCREENCAST, "CreateSession", PORTAL_PATH, options)
        handle = parse_objectpath(out)
        if not handle:
            raise PortalError("ScreenCast CreateSession 回复中未找到会话/请求对象路径")
        self.request_path = handle
        if not handle.startswith(SESSION_PREFIX):
            handle = self._wait_session_handle(handle, options)
        self.session_handle = handle

    def _create_remotedesktop(self, handle_token: str) -> None:
        options = {"handle_token": handle_token, "session_type": "remote-desktop"}
        out = self._call(IFACE_REMOTEDESKTOP, "CreateSession", PORTAL_PATH, options)
        handle = parse_objectpath(out)
        if not handle:
            raise PortalError("RemoteDesktop CreateSession 回复中未找到会话/请求对象路径")
        if not handle.startswith(SESSION_PREFIX):
            handle = self._wait_session_handle(handle, options)
        if not self.session_handle:
            self.session_handle = handle

    def select_sources(self, cursor_mode: int = CURSOR_MODE_EMBEDDED) -> None:
        if self.mode in ("screencast", "both"):
            opts = {"types": 1, "cursor_mode": cursor_mode}
            self._call(IFACE_SCREENCAST, "SelectSources", self.session_handle, opts)
        if self.mode in ("remotedesktop", "both"):
            caps = CAPABILITY_POINTER | CAPABILITY_KEYBOARD | CAPABILITY_TOUCH
            opts = {"types": 1, "capabilities": caps}
            self._call(IFACE_REMOTEDESKTOP, "SelectSources", self.session_handle, opts)

    def start(self, parent_window: str = "") -> None:
        iface = IFACE_REMOTEDESKTOP if self.mode == "remotedesktop" else IFACE_SCREENCAST
        out = self._call(iface, "Start", self.session_handle,
                         {"parent_window": parent_window, "streams": True})
        streams = parse_streams(out)
        if not streams:
            d = parse_dict(out)
            if d.get("restore_token"):
                self.restore_token = str(d["restore_token"])
        m = re.search(r"restore_token\s*:\s*'([^']+)'", out)
        if m:
            self.restore_token = m.group(1)
        self.streams = streams
        if streams:
            s0 = streams[0]
            self.node_id = s0["node_id"]
            self.width = int(s0.get("width") or 0)
            self.height = int(s0.get("height") or 0)

    def open_pipewire_remote(self) -> int:
        out = self._call(IFACE_SCREENCAST, "OpenPipeWireRemote", self.session_handle, {})
        m = re.search(r"uint32\s+(\d+)|(\d+)\s*\)", out)
        if m:
            self.pipewire_fd = int(m.group(1) or m.group(2))
        if self.pipewire_fd < 0:
            raise PortalError("OpenPipeWireRemote 回复中未拿到有效的 PipeWire fd")
        return self.pipewire_fd

    # ---- 输入注入（RemoteDesktop） ----
    def _notify(self, method: str, iface: str, options: dict, signal: str) -> None:
        self._call(iface, method, self.session_handle, options, signal=signal)

    def notify_pointer_motion_absolute(self, x: float, y: float) -> None:
        if not self.width or not self.height:
            raise PortalError("会话尚无流尺寸，无法按比例映射指针坐标")
        self._notify("NotifyPointerMotionAbsolute", IFACE_REMOTEDESKTOP,
                     {"x": float(x) / self.width, "y": float(y) / self.height}, "a{sv}")

    def notify_pointer_button(self, button: int, pressed: bool) -> None:
        self._notify("NotifyPointerButton", IFACE_REMOTEDESKTOP,
                     {"button": int(button), "state": 1 if pressed else 0}, "a{sv}")

    def notify_keyboard_keycode(self, keycode: int, pressed: bool) -> None:
        self._notify("NotifyKeyboardKeycode", IFACE_REMOTEDESKTOP,
                     {"keycode": int(keycode), "state": 1 if pressed else 0}, "a{sv}")

    def notify_keyboard_keysym(self, keysym: int, pressed: bool) -> None:
        self._notify("NotifyKeyboardKeysym", IFACE_REMOTEDESKTOP,
                     {"keysym": int(keysym), "state": 1 if pressed else 0}, "a{sv}")

    def close(self) -> None:
        if self._closed or not self.session_handle:
            return
        try:
            self._call(IFACE_REMOTEDESKTOP if self.mode == "remotedesktop"
                       else IFACE_SCREENCAST, "Close", self.session_handle, {})
        except PortalError:
            pass
        self._closed = True


def consumer_available(env: dict | None = None) -> dict:
    """复用 wayland_compat 的 PipeWire 消费端探测结果。"""
    import sys
    here = os.path.dirname(os.path.realpath(__file__))
    lib = os.path.normpath(os.path.join(here, ".."))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    try:
        import wayland_compat  # noqa: E402
        return wayland_compat.pipewire_consumer(env or os.environ)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "consumer": "none",
                "detail": "消费端探测异常：%s" % exc}
