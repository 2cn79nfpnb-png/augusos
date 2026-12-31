#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus RemoteDesk 深度整合引擎。

把内置的 RemoteDesk for Linux（v2.1.0）接入 Augus OS：
  * 运行时位于 /usr/local/lib/augusos/remotedesk，命令 `remotedesk` 直接可用；
  * 统一策略 /etc/augusos/remote.conf（用户可编辑）：首次启动自动启用 HTTPS/WSS、
    自动放行 ufw 远程桌面端口、是否默认登录自启；
  * 本模块为 `augus-remote` 与 `augus-remote-gui` 提供状态、启停、只读锁定、
    TLS、登录自启、防火墙、二维码与自检逻辑；所有系统改动均调用真实组件，不伪造。
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

APP_NAME = "Augus RemoteDesk"
AUGUS_VERSION = "V1.0.0"
HERE = os.path.dirname(os.path.realpath(__file__))

try:
    import wayland_compat as _wc  # noqa: E402
except Exception:  # noqa: BLE001
    _wc = None


def _wayland_plan(requested: str = "auto") -> dict:
    """RemoteDesk 后端选择建议（wayland_compat 诚实判定）。"""
    if _wc is not None:
        try:
            return _wc.remote_desk_plan(env=os.environ, requested=requested)
        except Exception as exc:  # noqa: BLE001
            return {"session": "none", "backend": "none",
                    "capture": {"supported": False, "reason": "兼容判定异常：%s" % exc},
                    "input": {"supported": False, "reason": ""},
                    "degrade": [str(exc)], "note": ""}
    return {"session": "none", "backend": "none",
            "capture": {"supported": False, "reason": "wayland_compat 未加载"},
            "input": {"supported": False, "reason": ""}, "degrade": [], "note": ""}


def _find_rd_dir() -> str:
    cand = os.environ.get("AUGUS_REMOTEDESK_LIB", "").strip()
    if cand and os.path.isfile(os.path.join(cand, "remotedesk_server.py")):
        return cand
    here_cand = os.path.join(HERE, "remotedesk")
    if os.path.isfile(os.path.join(here_cand, "remotedesk_server.py")):
        return here_cand
    return "/usr/local/lib/augusos/remotedesk"


RD_DIR = _find_rd_dir()


def _load_rd():
    path = os.path.join(RD_DIR, "remotedesk_server.py")
    if not os.path.isfile(path):
        raise RuntimeError("找不到内置 RemoteDesk 运行时：%s" % path)
    # 使用独立模块名加载，避免与同名的 pip/系统模块冲突，也便于测试指向临时副本。
    spec = importlib.util.spec_from_file_location("augus_remotedesk_server", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 RemoteDesk 运行时：%s" % path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["augus_remotedesk_server"] = mod
    spec.loader.exec_module(mod)
    return mod


try:
    rd = _load_rd()
    RD_LOAD_ERROR = ""
except Exception as exc:  # noqa: BLE001
    rd = None
    RD_LOAD_ERROR = str(exc)

POLICY_DEFAULTS = {
    "auto_tls": True,
    "auto_firewall": True,
    "port": 8765,
}


# ---------------------------------------------------------------------------
# 策略文件 / 路径
# ---------------------------------------------------------------------------
def policy_path() -> str:
    env = os.environ.get("AUGUS_REMOTE_POLICY", "").strip()
    if env:
        return env
    installed = "/etc/augusos/remote.conf"
    if os.path.exists(installed):
        return installed
    repo = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "etc", "augusos", "remote.conf"))
    if os.path.exists(repo):
        return repo
    return installed


def _as_bool(v, default=False) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on", "y")


def load_policy() -> dict:
    p = dict(POLICY_DEFAULTS)
    path = policy_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip()
                if k in ("auto_tls", "auto_firewall"):
                    p[k] = _as_bool(v, p[k])
                elif k == "port":
                    try:
                        p[k] = int(v)
                    except ValueError:
                        pass
                else:
                    p[k] = v
    except OSError:
        pass
    return p


def state_dir() -> str:
    env = os.environ.get("AUGUS_REMOTE_STATE", "").strip()
    if env:
        return env
    xdg = os.environ.get("XDG_STATE_HOME")
    base = xdg if xdg else os.path.expanduser("~/.local/state")
    return os.path.join(base, "augusos", "remotedesk")


def autostart_path() -> str:
    env = os.environ.get("AUGUS_REMOTE_AUTOSTART", "").strip()
    if env:
        return env
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = xdg if xdg else os.path.expanduser("~/.config")
    return os.path.join(base, "autostart", "augusos-remotedesk.desktop")


def _cli_exec() -> str:
    return os.environ.get("AUGUS_REMOTE_CLI", "/usr/local/bin/augus-remote")


# ---------------------------------------------------------------------------
# 调用真实 RemoteDesk CLI
# ---------------------------------------------------------------------------
def remotedesk_argv() -> list:
    env_bin = os.environ.get("AUGUS_REMOTEDESK_BIN", "").strip()
    if env_bin:
        return [env_bin]
    installed = "/usr/local/bin/remotedesk"
    if os.path.exists(installed):
        return [installed]
    return [sys.executable, os.path.join(RD_DIR, "remotedesk")]


def run_remotedesk(args, timeout=45, capture=True):
    """执行 RemoteDesk CLI，返回 (returncode, stdout, stderr)。"""
    env = dict(os.environ)
    env["REMOTEDESK_HOME"] = RD_DIR
    env.setdefault("PYTHONUTF8", "1")
    argv = remotedesk_argv() + list(args)
    try:
        if capture:
            r = subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, errors="replace", timeout=timeout)
            return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
        r = subprocess.run(argv, env=env, timeout=timeout)
        return r.returncode, "", ""
    except FileNotFoundError as exc:
        return 127, "", "找不到 RemoteDesk 命令：%s" % exc
    except subprocess.TimeoutExpired:
        return 124, "", "RemoteDesk 操作超时（%ss）" % timeout
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


# ---------------------------------------------------------------------------
# 配置 / 运行状态
# ---------------------------------------------------------------------------
def get_config():
    if rd is None:
        raise RuntimeError(RD_LOAD_ERROR or "RemoteDesk 运行时不可用")
    path = os.environ.get("REMOTEDESK_CONFIG") or os.path.join(rd.config_dir(), "config.json")
    existed = os.path.exists(path)
    cfg = rd.Config(None)
    if not existed:
        # 首次生成配置时尊重 /etc/augusos/remote.conf 里的 port（用户可编辑策略）
        try:
            pport = int(load_policy().get("port", 8765))
        except (TypeError, ValueError):
            pport = 8765
        if 1 <= pport <= 65535 and pport != cfg.port:
            cfg.port = pport
            try:
                cfg.save()
            except OSError:
                pass
    return cfg


def _tls_enabled(cfg) -> bool:
    return bool(cfg.tls_cert and cfg.tls_key and os.path.exists(cfg.tls_cert) and os.path.exists(cfg.tls_key))


def _port_open(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        try:
            fam = socket.AF_INET6 if ":" in host else socket.AF_INET
            s = socket.socket(fam, socket.SOCK_STREAM)
            s.settimeout(0.35)
            ok = s.connect_ex((host, port)) == 0
            s.close()
            if ok:
                return True
        except OSError:
            pass
    return False


def _read_pid() -> int:
    if rd is None:
        return 0
    try:
        with open(rd.runtime_pidfile(), "r", encoding="utf-8") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                cmd = f.read().decode("utf-8", "replace")
            if "remotedesk_server.py" not in cmd:
                return 0
        except OSError:
            pass
        return pid
    except (OSError, ValueError):
        return 0


def _current_mode() -> str:
    env = os.environ.get("AUGUS_MODE_STATE", "").strip()
    base = env if env else "/run/augusos/mode"
    try:
        with open(os.path.join(base, "current"), "r", encoding="utf-8") as f:
            m = f.read().strip().lower()
        return m or "work"
    except OSError:
        return "work"


MODE_LABELS = {
    "work": "💼 Work 工作模式",
    "game": "🎮 Game 游戏模式",
    "studio": "🎬 Studio 工作站模式",
    "root": "🔓 Root 开发者模式（无护栏）",
    "server": "🖥️ Server 纯命令行模式",
}


def _which(name: str) -> str:
    p = shutil.which(name)
    if p:
        return p
    for cand in ("/usr/local/bin/" + name, "/usr/bin/" + name):
        if os.path.exists(cand):
            return cand
    return ""


def dependencies() -> dict:
    disp = os.environ.get("DISPLAY", "")
    wl = os.environ.get("WAYLAND_DISPLAY", "")
    ff = _which("ffmpeg")
    fv_major, fv = (rd.ffmpeg_version() if (rd and ff) else (0, ""))
    plan = _wayland_plan()
    caps = {}
    if _wc is not None:
        try:
            caps = _wc.capabilities()
        except Exception:  # noqa: BLE001
            caps = {}
    portal = caps.get("portal", {}) if caps else {}
    consumer = caps.get("pipewire_consumer", {}) if caps else {}
    deps = {
        "ffmpeg": bool(ff),
        "ffmpeg_version": fv,
        "ffmpeg_x11grab": bool(rd and ff and rd.ffmpeg_has_x11grab()),
        "x11_display": disp,
        "wayland_display": wl,
        "x11_session": bool(disp),
        "xdotool": bool(_which("xdotool")),
        "python_xlib": _has_python_xlib(),
        "xrandr": bool(_which("xrandr")),
        "xclip": _which("xclip") or _which("xsel") or _which("wl-paste"),
        "openssl": bool(_which("openssl")),
        "qrencode": bool(_which("qrencode")),
        "qrcode_module": _has_qrcode_module(),
        "ip": bool(_which("ip")),
        "ufw": bool(_which("ufw")),
        # ---- Wayland / portal 兼容判定（只增不删既有键） ----
        "session_type": plan.get("session", "none"),
        "recommended_backend": plan.get("backend", "none"),
        "backend_note": plan.get("note", ""),
        "backend_degrade": plan.get("degrade", []),
        "portal_screencast": bool(plan.get("portal", {}).get("screencast")),
        "portal_remotedesktop": bool(plan.get("portal", {}).get("remotedesktop")),
        "portal_available": portal.get("available"),
        "portal_reason": portal.get("reason", ""),
        "pipewire_consumer": consumer.get("ok", False),
        "pipewire_consumer_detail": consumer.get("detail", ""),
        "capture_supported": bool(plan.get("capture", {}).get("supported")),
        "input_supported": bool(plan.get("input", {}).get("supported")),
    }
    return deps


def _has_python_xlib() -> bool:
    try:
        import Xlib  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _has_qrcode_module() -> bool:
    try:
        import qrcode  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 防火墙：只放行 RemoteDesk 自己的 TCP 端口
# ---------------------------------------------------------------------------
def _ufw_bin() -> str:
    return os.environ.get("AUGUS_REMOTE_UFW_BIN", "").strip() or _which("ufw")


def _can_direct_priv() -> bool:
    return os.geteuid() == 0 or os.environ.get("AUGUS_REMOTE_PRIV_DIRECT") == "1"


def _ufw_run(args, timeout=12, privilege=False, allow_pkexec=True):
    """执行 ufw。privilege=True 时按 root -> sudo -n -> pkexec 的顺序提权。

    allow_pkexec=False 用于只读状态查询：不弹授权框，读不到就返回未知。
    """
    ufw = _ufw_bin()
    if not ufw:
        return 127, "", "未安装 ufw"
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    cmd = [ufw] + list(args)
    attempts = []
    if privilege and not _can_direct_priv():
        sudo = _which("sudo")
        if sudo and os.environ.get("AUGUS_REMOTE_NO_SUDO") != "1":
            attempts.append([sudo, "-n"] + cmd)
        if allow_pkexec and os.environ.get("DISPLAY"):
            pk = _which("pkexec")
            if pk and os.environ.get("AUGUS_REMOTE_NO_PKEXEC") != "1":
                attempts.append([pk] + cmd)
    attempts.append(cmd)
    last = (1, "", "无法执行 ufw")
    for argv in attempts:
        try:
            r = subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, errors="replace", timeout=timeout)
            last = (r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip())
            combined = last[1] + "\n" + last[2]
            if last[0] == 0 and "ERROR" not in combined.upper():
                return last
            if "PASSWORD" in combined.upper() or "AUTHENTICATION" in combined.upper():
                continue
            if "YOU NEED TO BE ROOT" in combined.upper():
                continue
            # 其它错误（例如 ufw 未启用）直接返回
            return last
        except subprocess.TimeoutExpired:
            last = (124, "", "ufw 操作超时")
        except Exception as exc:  # noqa: BLE001
            last = (1, "", str(exc))
    return last


def firewall_status(port=None) -> dict:
    if port is None:
        try:
            port = get_config().port
        except Exception:  # noqa: BLE001
            port = 8765
    ufw = _ufw_bin()
    if not ufw:
        return {"installed": False, "available": False, "active": False, "allowed": None,
                "port": port, "detail": "未安装 ufw（无需放行）"}
    rc, out, err = _ufw_run(["status"], privilege=False)
    if rc != 0 or "Status:" not in out:
        # 只读查询不触发 pkexec 授权弹窗，避免 Settings/Hub 刷新时反复弹框
        rc, out, err = _ufw_run(["status"], privilege=True, allow_pkexec=False)
    if rc != 0 or "Status:" not in out:
        detail = (err or out or "无法读取防火墙状态").splitlines()[-1] if (err or out) else "无法读取防火墙状态"
        return {"installed": True, "available": True, "active": None, "allowed": None,
                "port": port, "detail": detail[:160]}
    active = bool(re.search(r"Status:\s*active", out))
    allowed = False
    if active:
        allowed = bool(re.search(r"(?m)^\s*%d/tcp(?:\s+\(v6\))?\s+ALLOW\b" % int(port), out))
    return {
        "installed": True, "available": True, "active": active, "allowed": allowed,
        "port": port, "detail": ("已启用" if active else "未启用") + (" · 已放行 %d/tcp" % port if allowed else " · 未放行 %d/tcp" % port),
    }


def firewall_allow(port=None) -> dict:
    if port is None:
        try:
            port = get_config().port
        except Exception:  # noqa: BLE001
            port = 8765
    st = firewall_status(port)
    if not st["installed"]:
        return {"ok": True, "skipped": True, "message": "系统未安装 ufw，无需添加放行规则"}
    if st["active"] is False:
        return {"ok": True, "skipped": True, "message": "ufw 未启用，无需添加放行规则"}
    if st["allowed"]:
        return {"ok": True, "already": True, "message": "ufw 已放行 %d/tcp" % port}
    rc, out, err = _ufw_run(["allow", "%d/tcp" % port, "comment", "Augus RemoteDesk"], privilege=True)
    if rc != 0:
        detail = (err or out or "ufw allow 失败").splitlines()[-1]
        return {"ok": False, "message": "放行 ufw %d/tcp 失败：%s（可运行 sudo augus-remote firewall allow）" % (port, detail[:160])}
    st2 = firewall_status(port)
    if st2.get("allowed") is False:
        return {"ok": False, "message": "ufw allow 返回成功，但未能确认 %d/tcp 规则已生效" % port}
    return {"ok": True, "message": "🛡 已放行 ufw %d/tcp（仅 RemoteDesk 端口）" % port}


def firewall_remove(port=None) -> dict:
    if port is None:
        try:
            port = get_config().port
        except Exception:  # noqa: BLE001
            port = 8765
    st = firewall_status(port)
    if not st["installed"]:
        return {"ok": True, "skipped": True, "message": "系统未安装 ufw"}
    if st["allowed"] is False:
        return {"ok": True, "already": True, "message": "ufw 当前没有 %d/tcp 的放行规则" % port}
    rc, out, err = _ufw_run(["delete", "allow", "%d/tcp" % port], privilege=True)
    if rc != 0:
        detail = (err or out or "ufw delete 失败").splitlines()[-1]
        return {"ok": False, "message": "移除 ufw 放行规则失败：%s（可运行 sudo augus-remote firewall remove）" % detail[:160]}
    return {"ok": True, "message": "已移除 ufw %d/tcp 放行规则" % port}


# ---------------------------------------------------------------------------
# 登录自启（XDG autostart，仅图形会话）
# ---------------------------------------------------------------------------
def autostart_enabled() -> bool:
    return os.path.exists(autostart_path())


def set_autostart(enabled: bool) -> dict:
    p = autostart_path()
    if enabled:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            body = (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Augus RemoteDesk Autostart\n"
                "Name[zh_CN]=Augus RemoteDesk 登录自启\n"
                "Comment=登录图形桌面后自动启动 Augus RemoteDesk 远程桌面\n"
                "Exec=%s autostart-run\n"
                "OnlyShowIn=XFCE;\n"
                "NoDisplay=true\n"
                "X-GNOME-Autostart-enabled=true\n" % _cli_exec()
            )
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
            return {"ok": True, "enabled": True, "message": "已开启登录后自动启动（%s）" % p}
        except OSError as exc:
            return {"ok": False, "enabled": autostart_enabled(), "message": "写入自启文件失败：%s" % exc}
    try:
        if os.path.exists(p):
            os.unlink(p)
        return {"ok": True, "enabled": False, "message": "已关闭登录后自动启动"}
    except OSError as exc:
        return {"ok": False, "enabled": autostart_enabled(), "message": "删除自启文件失败：%s" % exc}


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------
def _mode_state() -> dict:
    cur = _current_mode()
    return {
        "current": cur,
        "label": MODE_LABELS.get(cur, cur),
        "server_mode": cur == "server",
        "root_mode": cur == "root",
    }


def status() -> dict:
    out = {
        "ok": False, "app": APP_NAME, "augus_version": AUGUS_VERSION,
        "version": getattr(rd, "VERSION", "") if rd else "",
        "policy": load_policy(), "policy_path": policy_path(),
        "mode": _mode_state(), "autostart": autostart_enabled(), "autostart_file": autostart_path(),
    }
    if rd is None:
        out["error"] = RD_LOAD_ERROR or "RemoteDesk 运行时不可用"
        out["dependencies"] = {}
        out["doctor"] = []
        out["firewall"] = {"installed": False, "active": False, "allowed": None, "detail": "运行时不可用"}
        return out
    try:
        cfg = get_config()
    except Exception as exc:  # noqa: BLE001
        out["error"] = "读取配置失败：%s" % exc
        return out
    tls_on = _tls_enabled(cfg)
    scheme = "https" if tls_on else "http"
    try:
        addrs = rd.get_addresses(cfg.port, scheme)
    except Exception:  # noqa: BLE001
        addrs = {"ipv6": [], "ipv4": []}
    local_url = "%s://127.0.0.1:%d/" % (scheme, cfg.port)
    primary = local_url
    if addrs.get("ipv6"):
        primary = addrs["ipv6"][0]["url"]
    elif addrs.get("ipv4"):
        primary = addrs["ipv4"][0]["url"]
    pair_url = primary + "#pair=" + cfg.pair_token()
    pid = _read_pid()
    busy = _port_open(cfg.port)
    running = bool(pid) and busy
    out.update({
        "ok": True, "running": running, "pid": pid if running else 0,
        "port": cfg.port, "bind": cfg.bind, "scheme": scheme, "tls_enabled": tls_on,
        "tls_cert": cfg.tls_cert, "tls_key": cfg.tls_key,
        "allow_input": bool(cfg.allow_input),
        "password": cfg.password, "config_path": cfg.path,
        "log_path": os.path.join(rd.state_dir(), "server.log"),
        "port_busy": busy and not running,
        "addresses": {
            "ipv6": addrs.get("ipv6", []), "ipv4": addrs.get("ipv4", []),
            "local": local_url, "primary": primary,
        },
        "pair_url": pair_url,
        "firewall": firewall_status(cfg.port),
        "dependencies": dependencies(),
        "backend_plan": _wayland_plan(),
    })
    out["recommended_backend"] = out["backend_plan"]["backend"]
    out["backend_degrade"] = out["backend_plan"]["degrade"]
    return out


# ---------------------------------------------------------------------------
# 行为
# ---------------------------------------------------------------------------
def ensure_tls_if_needed(no_tls=False) -> dict:
    """按策略在首次启动前生成自签证书（不重启服务，因为此时通常尚未启动）。"""
    if no_tls:
        return {"ok": True, "skipped": True, "message": "已跳过自动 HTTPS 证书生成"}
    pol = load_policy()
    if not pol.get("auto_tls", True):
        return {"ok": True, "skipped": True, "message": "策略 auto_tls=false，跳过自动 HTTPS"}
    cfg = get_config()
    if _tls_enabled(cfg):
        return {"ok": True, "already": True, "message": "🔐 HTTPS/WSS 已启用"}
    rc, out, err = run_remotedesk(["tls", "enable"], timeout=90)
    if rc != 0:
        detail = (err or out or "tls enable 失败").splitlines()[-1]
        return {"ok": False, "message": "生成 HTTPS 自签证书失败：%s（请安装 openssl，或使用 --no-tls）" % detail[:180]}
    return {"ok": True, "message": "🔐 已自动生成并启用 HTTPS/WSS 自签证书"}


def ensure_firewall_if_needed(no_firewall=False) -> dict:
    if no_firewall:
        return {"ok": True, "skipped": True, "message": "已跳过自动放行防火墙"}
    pol = load_policy()
    if not pol.get("auto_firewall", True):
        return {"ok": True, "skipped": True, "message": "策略 auto_firewall=false，跳过自动放行防火墙"}
    return firewall_allow()


def start(no_qr=False, no_pair=False, no_tls=False, no_firewall=False, quiet=False,
          backend: str = "auto") -> dict:
    """准备 TLS/防火墙后调用真实 `remotedesk start`。返回 {ok, output, steps}。"""
    steps = []
    if rd is None:
        return {"ok": False, "output": "", "error": RD_LOAD_ERROR or "RemoteDesk 运行时不可用", "steps": steps}
    # 先检查端口/状态，避免在已有服务时无谓重启 TLS
    try:
        st = status()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "output": "", "error": str(exc), "steps": steps}
    if not st.get("ok"):
        return {"ok": False, "output": "", "error": st.get("error", "状态读取失败"), "steps": steps}
    if st.get("mode", {}).get("server_mode"):
        steps.append({"ok": False, "message": "当前是 Server 纯命令行模式：没有图形会话可供抓屏。请先 `sudo augus mode work` 返回桌面。"})
        return {"ok": False, "output": "", "error": "Server 纯命令行模式无法启动远程桌面抓屏", "steps": steps}
    plan = _wayland_plan(requested=backend)
    if plan["backend"] == "none":
        raw = [r for r in plan.get("degrade") or [plan.get("capture", {}).get("reason", "当前会话无可用抓屏后端")] if r]
        reasons = "；".join(dict.fromkeys(raw))
        steps.append({"ok": False, "message": "当前会话无法启动远程桌面：%s" % reasons})
        return {"ok": False, "output": "", "error": reasons or plan.get("note", "无可用抓屏后端"), "steps": steps}
    backend_argv = ["--backend", plan["backend"]] if plan["backend"] in ("portal", "x11", "none") else []
    if st.get("running"):
        # 已运行：直接把当前地址/二维码交给上游 CLI 输出即可
        args = ["start"] + backend_argv + (["--no-qr"] if no_qr else []) + (["--no-pair"] if no_pair else [])
        rc, out, err = run_remotedesk(args, timeout=30)
        return {"ok": rc == 0, "output": out, "error": err if rc else "", "steps": steps}
    prep_tls = ensure_tls_if_needed(no_tls=no_tls)
    steps.append({"ok": prep_tls.get("ok", False), "message": prep_tls.get("message", "")})
    if not prep_tls.get("ok", False):
        return {"ok": False, "output": "", "error": prep_tls.get("message", "TLS 准备失败"), "steps": steps}
    prep_fw = ensure_firewall_if_needed(no_firewall=no_firewall)
    steps.append({"ok": prep_fw.get("ok", False), "message": prep_fw.get("message", "")})
    if not prep_fw.get("ok", False):
        # 防火墙规则失败不阻止本机监听，但必须让用户看到，避免“启动了但手机连不上”
        pass
    args = ["start"] + backend_argv + (["--no-qr"] if no_qr else []) + (["--no-pair"] if no_pair else [])
    rc, out, err = run_remotedesk(args, timeout=35)
    return {"ok": rc == 0, "output": out, "error": err if rc else "", "steps": steps}


def stop() -> dict:
    rc, out, err = run_remotedesk(["stop"], timeout=20)
    return {"ok": rc == 0, "output": out, "error": err if rc else ""}


def restart(no_qr=False, no_pair=False, no_tls=False, no_firewall=False) -> dict:
    stop()
    return start(no_qr=no_qr, no_pair=no_pair, no_tls=no_tls, no_firewall=no_firewall)


def set_control(action: str) -> dict:
    if action not in ("on", "off", "status"):
        return {"ok": False, "output": "", "error": "control 只能是 on / off / status"}
    rc, out, err = run_remotedesk(["control", action], timeout=20)
    return {"ok": rc == 0, "output": out, "error": err if rc else ""}


def set_tls(action: str) -> dict:
    if action not in ("enable", "disable", "status"):
        return {"ok": False, "output": "", "error": "tls 只能是 enable / disable / status"}
    rc, out, err = run_remotedesk(["tls", action], timeout=90)
    return {"ok": rc == 0, "output": out, "error": err if rc else ""}


def change_password(new=None) -> dict:
    args = ["password"] + ([str(new)] if new else [])
    rc, out, err = run_remotedesk(args, timeout=40)
    return {"ok": rc == 0, "output": out, "error": err if rc else ""}


# ---------------------------------------------------------------------------
# 二维码
# ---------------------------------------------------------------------------
def make_qr_png(url: str, path: str = "") -> str:
    """生成二维码 PNG，返回路径；没有 qrencode / qrcode 模块时返回空串。"""
    if not path:
        path = os.path.join(state_dir(), "qr.png")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    except OSError:
        return ""
    qr = _which("qrencode")
    if qr:
        try:
            r = subprocess.run([qr, "-s", "8", "-m", "2", "-t", "PNG", "-o", path, url],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12)
            if r.returncode == 0 and os.path.exists(path) and os.path.getsize(path) > 0:
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
                return path
        except Exception:  # noqa: BLE001
            pass
    try:
        import qrcode  # type: ignore
        img = qrcode.make(url)
        img.save(path)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return path
    except Exception:  # noqa: BLE001
        pass
    return ""


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def doctor() -> list:
    items = []

    def add(ok, title, detail=""):
        items.append({"ok": ok, "title": title, "detail": str(detail)})

    add(sys.version_info >= (3, 8), "Python", sys.version.split()[0] + "  " + sys.executable)
    if rd is None:
        add(False, "RemoteDesk 运行时", RD_LOAD_ERROR or "无法加载")
        return items
    add(True, "系统", rd.os_pretty_name())
    add(True, "内置目录", RD_DIR)
    web_ok = os.path.exists(os.path.join(RD_DIR, "web", "index.html"))
    add(web_ok, "网页资源 web/index.html", "存在" if web_ok else "缺失！")
    try:
        cfg = get_config()
        add(os.path.exists(cfg.path), "配置文件", cfg.path)
    except Exception as exc:  # noqa: BLE001
        add(False, "配置文件", "读取失败：%s" % exc)
    disp = os.environ.get("DISPLAY", "")
    wl = os.environ.get("WAYLAND_DISPLAY", "")
    add(bool(disp), "X11 DISPLAY", disp or ("未设置" + ("（Wayland: %s）" % wl if wl else "")))

    # ---- Wayland / xdg-desktop-portal 诚实判定 ----
    plan = _wayland_plan()
    sess_label = {"wayland": "Wayland", "x11": "X11", "none": "无图形会话"}.get(plan["session"], plan["session"])
    add(None, "图形会话类型", sess_label)
    portal = plan.get("portal", {})
    avail = portal.get("available")
    if plan.get("session") != "wayland":
        # X11 会话下采集 / 注入走 x11grab / XTest，portal 属于"不适用"，不能判成失败
        add(None, "xdg-desktop-portal", "X11 会话不需要 portal（抓屏/注入走 x11grab / XTest）")
        add(None, "portal ScreenCast", "X11 会话不适用")
        add(None, "portal RemoteDesktop", "X11 会话不适用")
    else:
        if avail is True:
            add(True, "xdg-desktop-portal", portal.get("reason", "接口可用"))
        elif avail is False:
            add(False, "xdg-desktop-portal", portal.get("reason", "不可用"))
        else:
            add(None, "xdg-desktop-portal", portal.get("reason", "无法确认"))
        add(bool(portal.get("screencast")), "portal ScreenCast",
            "可用" if portal.get("screencast") else "未提供接口")
        add(bool(portal.get("remotedesktop")), "portal RemoteDesktop",
            "可用" if portal.get("remotedesktop") else "未提供接口")
    consumer = plan.get("capture", {})
    add(bool(plan.get("capture", {}).get("supported")), "portal 抓屏（含 PipeWire 消费端）",
        (plan.get("capture", {}).get("reason", "")))
    add(bool(plan.get("input", {}).get("supported")), "portal 键鼠注入",
        (plan.get("input", {}).get("reason", "")))
    backend_label = {"portal": "xdg-desktop-portal (PipeWire)", "x11": "X11 x11grab / XTest",
                     "none": "不可用"}.get(plan["backend"], plan["backend"])
    add(plan["backend"] != "none", "推荐后端", "%s · %s" % (backend_label, plan.get("note", "")))
    for reason in plan.get("degrade", []):
        add(None, "降级提示", reason)

    ff = _which("ffmpeg")
    ver_major, ver_str = rd.ffmpeg_version()
    if ff:
        add(rd.ffmpeg_has_x11grab(), "ffmpeg x11grab", "%s · %s%s" % (
            ver_str, ff, "（4.x 的 x11grab 上限 60fps）" if 0 < ver_major < 5 else ""))
    else:
        add(False, "ffmpeg", "未安装（需要 ffmpeg x11grab）")
    if disp:
        try:
            x11 = rd.probe_x11()
        except Exception as exc:  # noqa: BLE001
            x11 = {"ok": False, "w": 0, "h": 0, "monitors": [], "error": str(exc)}
        if x11.get("ok"):
            add(True, "X11 屏幕", "%d×%d，显示器 %d 个" % (x11["w"], x11["h"], len(x11.get("monitors", []))))
        else:
            add(False, "X11 屏幕", "无法连接，请检查 DISPLAY / XAUTHORITY")
        try:
            inp = rd.XlibInput()
            add(True, "输入注入 (Xlib XTest)", "可用")
            del inp
        except Exception as exc:  # noqa: BLE001
            if _which("xdotool"):
                add(None, "输入注入 (Xlib)", "不可用（%s），将回退 xdotool" % exc)
            else:
                add(False, "输入注入", "不可用（%s）；请安装 python3-xlib 或 xdotool" % exc)
        add(bool(_which("xrandr")), "xrandr", "可用（多显示器识别）" if _which("xrandr") else "未安装（将只显示整屏）")
    elif wl:
        add(bool(_which("grim")), "Wayland 抓屏 (grim)", "grim 可用（实验性轮询）" if _which("grim") else "纯 Wayland 需要 grim；推荐登录 Xorg 会话")
        add(False, "Wayland 输入注入", "不支持（请改用 Xorg / XWayland 会话）")
    try:
        st = status()
        if st.get("running"):
            add(True, "服务状态", "运行中 PID %d，端口 %d（%s）" % (st["pid"], st["port"], st["scheme"].upper()))
        elif st.get("port_busy"):
            add(False, "端口 %d" % st["port"], "被其他程序占用")
        else:
            add(None, "服务状态", "未运行（augus remote start 可一键启用）")
        if st.get("tls_enabled"):
            add(True, "HTTPS / WSS (TLS)", "已启用 · " + st.get("tls_cert", ""))
        elif st.get("tls_cert") or st.get("tls_key"):
            add(False, "HTTPS / WSS (TLS)", "配置不完整或证书缺失；运行 augus remote tls enable 修复")
        else:
            add(None, "HTTPS / WSS (TLS)", "未启用（首次启动默认自动启用）")
        fw = st.get("firewall") or {}
        if not fw.get("installed"):
            add(None, "防火墙 (ufw)", "未安装 ufw，无需端口规则")
        elif fw.get("active") is False:
            add(None, "防火墙 (ufw)", "ufw 未启用，无需端口规则")
        elif fw.get("allowed"):
            add(True, "防火墙 (ufw)", "已放行 %s/tcp" % st.get("port"))
        elif fw.get("allowed") is False:
            add(False, "防火墙 (ufw)", "ufw 已启用但未放行 %s/tcp（augus remote firewall allow）" % st.get("port"))
        else:
            add(None, "防火墙 (ufw)", fw.get("detail", "无法读取状态"))
        mode = (st.get("mode") or {}).get("current", "work")
        if mode == "server":
            add(False, "当前模式", "Server 纯命令行模式：没有图形会话，无法抓屏")
        elif mode == "root":
            add(None, "当前模式", "Root 无护栏模式：远程桌面权限较高，请确认 HTTPS/强密码/只读状态")
        else:
            add(True, "当前模式", (st.get("mode") or {}).get("label", mode))
        clip_tool = _which("xclip") or _which("xsel") or _which("wl-paste")
        add(bool(clip_tool), "剪贴板读取 (可选)", clip_tool or "未安装（可选：apt install xclip）")
        add(_has_qrcode_module() or bool(_which("qrencode")), "二维码 (qrencode / qrcode)", "可用" if (_has_qrcode_module() or _which("qrencode")) else "未安装（apt install qrencode）")
    except Exception as exc:  # noqa: BLE001
        add(False, "状态汇总", "读取失败：%s" % exc)
    return items


def doctor_exit_code(items=None) -> int:
    items = doctor() if items is None else items
    return 0 if not any(it.get("ok") is False for it in items) else 1
