#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus Frost 冰封引擎（V1.0.0 原型）。

目标：把一个窗口对应的整组进程冻结，并尽可能把匿名内存换出到磁盘 swap，
      释放 RAM；解冻时恢复进程与窗口。

真实后端（按探测结果选择，失败如实记录并回退，绝不假报成功）：
  · criu  ：CRIU check-point/restore，把整棵进程树 dump 到检查点目录，
            restore 时从检查点恢复（进程 PID 可能变化）；
  · cgroup：cgroup v2 的 cgroup.freeze + memory.reclaim（需要可写 cgroup 与 swap）；
  · signal：SIGSTOP/SIGCONT 仅暂停进程，不释放 RAM（无 cgroup/swap 时的诚实回退）。

状态里明确 backend、checkpoint_dir、freed_bytes、criu_error / fallback_from 等字段；
Wayland 会话下窗口隐藏能力经 wayland_compat 审计，不支持时明确降级说明，不尝试 X11 调用。
"""
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid

VERSION = "V1.0.0"
STATE_DIR = os.environ.get("AUGUS_FROST_STATE") or os.path.expanduser("~/.config/augusos/frost")
CGROUP_ROOT = os.environ.get("AUGUS_FROST_CGROUP_ROOT") or "/sys/fs/cgroup"
BACKEND = os.environ.get("AUGUS_FROST_BACKEND") or "auto"
PROTECTED_NAMES = {
    "systemd", "init", "lightdm", "Xorg", "Xwayland", "dbus-daemon", "xfce4-session",
    "xfwm4", "xfdesktop", "xfce4-panel", "picom", "polkitd", "NetworkManager",
    "augus-frost", "augus-frost-gui", "augus-frost-ghost", "augus-setup", "augus-settings",
}

try:
    import wayland_compat as wc
except ImportError:  # noqa: BLE001
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import wayland_compat as wc  # type: ignore

_CRIU_PROBE_CACHE = {}


class FrostError(Exception):
    pass


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def state_dir():
    d = STATE_DIR
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return d


def _state_file(fid):
    return os.path.join(state_dir(), "%s.json" % fid)


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _write_json(path, data):
    d = os.path.dirname(path)
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError:
        pass
    tmp = path + ".tmp.%d" % os.getpid()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _proc_stat(pid):
    """返回 (state, ppid, comm)。"""
    try:
        with open("/proc/%d/stat" % int(pid), "r", encoding="utf-8", errors="replace") as f:
            raw = f.read().strip()
        rp = raw.rfind(")")
        lp = raw.find("(")
        comm = raw[lp + 1:rp] if lp >= 0 and rp > lp else ""
        rest = raw[rp + 2:].split() if rp >= 0 else []
        st = rest[0] if rest else "?"
        ppid = int(rest[1]) if len(rest) > 1 else 0
        return st, ppid, comm
    except Exception:  # noqa: BLE001
        return None


def _cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as f:
            raw = f.read()
        parts = [p.decode("utf-8", "replace") for p in raw.split(b"\0") if p]
        return " ".join(parts).strip()
    except Exception:  # noqa: BLE001
        return ""


def _uid(pid):
    try:
        for line in open("/proc/%d/status" % int(pid), "r", encoding="utf-8", errors="replace"):
            if line.startswith("Uid:"):
                return int(line.split()[1])
    except Exception:  # noqa: BLE001
        pass
    return None


def _all_ppids():
    out = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return out
    for name in names:
        if name.isdigit():
            info = _proc_stat(int(name))
            if info:
                out[int(name)] = info[1]
    return out


def process_tree(pid):
    ppids = _all_ppids()
    children = {}
    for p, pp in ppids.items():
        children.setdefault(pp, []).append(p)
    seen, out, stack = set(), [], [int(pid)]
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
        stack.extend(children.get(p, []))
    return out


def _ancestors():
    out, p = [], os.getpid()
    for _ in range(64):
        info = _proc_stat(p)
        if not info:
            break
        p = info[1]
        if p <= 0:
            break
        out.append(p)
    return out


def _safe_target(pid):
    try:
        pid = int(pid)
    except Exception:  # noqa: BLE001
        raise FrostError("PID 无效")
    if pid <= 1:
        raise FrostError("拒绝冻结 PID 1/0（系统关键进程）")
    info = _proc_stat(pid)
    if not info:
        raise FrostError("进程 %d 不存在" % pid)
    if info[0] == "Z":
        raise FrostError("进程 %d 已是僵尸进程" % pid)
    if pid == os.getpid() or pid in _ancestors():
        raise FrostError("拒绝冻结当前进程或其祖先进程")
    comm = info[2]
    if comm in PROTECTED_NAMES:
        raise FrostError("拒绝冻结受保护进程：%s" % comm)
    uid = _uid(pid)
    if uid is not None and uid != os.getuid() and os.geteuid() != 0:
        raise FrostError("不能冻结其他用户的进程（需要 root 或同用户）")
    for p in process_tree(pid):
        info_p = _proc_stat(p)
        if info_p and info_p[2] in PROTECTED_NAMES:
            raise FrostError("进程树包含受保护进程：%s" % info_p[2])
    return pid, info


def _display_title(pid, title=None):
    if title:
        return str(title)[:120]
    return _cmdline(pid)[:120] or "PID %d" % pid


def _x11_info(pid, title=None):
    """在 X11 下尝试找到窗口并取几何信息（xdotool 存在时）。失败返回 None。"""
    if os.environ.get("AUGUS_FROST_NO_X11") or not os.environ.get("DISPLAY"):
        return None
    xdo = shutil.which("xdotool")
    if not xdo:
        return None
    try:
        p = subprocess.run([xdo, "search", "--onlyvisible", "--pid", str(pid)],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=3)
        wids = [x.strip() for x in p.stdout.splitlines() if x.strip()]
        if not wids:
            return None
        wid = wids[0]
        g = subprocess.run([xdo, "getwindowgeometry", "--shell", wid],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=3)
        vals = {}
        for line in g.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
        wname = ""
        n = subprocess.run([xdo, "getwindowname", wid], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True, timeout=2)
        wname = (n.stdout or "").strip()
        try:
            geo = {"x": int(vals.get("X", 0)), "y": int(vals.get("Y", 0)),
                   "width": int(vals.get("WIDTH", 0)), "height": int(vals.get("HEIGHT", 0))}
        except ValueError:
            geo = None
        return {"window_id": wid, "title": wname or title or "", "geometry": geo}
    except Exception:  # noqa: BLE001
        return None


def _x11_unmap(window_id):
    xdo = shutil.which("xdotool")
    if not xdo or not window_id:
        return False
    try:
        return subprocess.run([xdo, "windowunmap", str(window_id)], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _x11_map(window_id):
    xdo = shutil.which("xdotool")
    if not xdo or not window_id:
        return False
    try:
        return subprocess.run([xdo, "windowmap", str(window_id)], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3).returncode == 0
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# CRIU 探测（真实可执行文件查找 / 版本解析 / criu check / 状态目录可写性）
# ---------------------------------------------------------------------------

def _criu_binary():
    override = (os.environ.get("AUGUS_FROST_CRIU") or "").strip()
    if override:
        if os.path.isfile(override) and os.access(override, os.X_OK):
            return override
        return ""
    return shutil.which("criu") or ""


def criu_probe(refresh=False):
    """真实探测 CRIU 后端可用性。

    返回 dict：
      available      : bool，criu 可执行、版本可读、状态目录可写、`criu check` 通过
      path           : 可执行文件路径（未找到为 None）
      version        : 版本字符串（解析自 `criu --version`，失败为 None）
      check_ok       : `criu check` 退出码是否为 0
      state_writable : 状态目录是否可写
      reason         : 中文原因（不可用时说明具体失败点）
    """
    if not refresh and "probe" in _CRIU_PROBE_CACHE:
        return dict(_CRIU_PROBE_CACHE["probe"])
    res = {"available": False, "path": None, "version": None, "check_ok": False,
           "state_writable": False, "reason": ""}

    path = _criu_binary()
    if not path:
        res["reason"] = "未找到 criu 可执行文件（PATH 中无 criu，且 AUGUS_FROST_CRIU 未指向有效可执行文件）"
        _CRIU_PROBE_CACHE["probe"] = dict(res)
        return res
    res["path"] = path

    # 版本解析
    try:
        v = subprocess.run([path, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=5)
        out = (v.stdout or "").strip()
        m = re.search(r"Version:\s*([^\s]+)", out)
        res["version"] = m.group(1) if m else (out.splitlines()[0] if out else None)
    except subprocess.TimeoutExpired:
        res["reason"] = "执行 `criu --version` 超时（5s）"
        _CRIU_PROBE_CACHE["probe"] = dict(res)
        return res
    except Exception as exc:  # noqa: BLE001
        res["reason"] = "执行 `criu --version` 异常：%s" % exc
        _CRIU_PROBE_CACHE["probe"] = dict(res)
        return res

    # 状态目录可写性（检查点目录需要落盘）
    try:
        d = state_dir()
        os.makedirs(d, mode=0o700, exist_ok=True)
        testf = os.path.join(d, ".augus-frost-write-test")
        with open(testf, "w", encoding="utf-8") as f:
            f.write("ok")
        os.unlink(testf)
        res["state_writable"] = True
    except OSError as exc:
        res["reason"] = "状态目录不可写（无法保存检查点）：%s" % exc
        _CRIU_PROBE_CACHE["probe"] = dict(res)
        return res

    # `criu check` 能力探测（带超时；失败如实记录退出码与输出摘要）
    try:
        c = subprocess.run([path, "check"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=10)
        tail = ((c.stderr or "") + (c.stdout or "")).strip()
        if c.returncode == 0:
            res["check_ok"] = True
            res["available"] = True
            res["reason"] = "criu 版本 %s，`criu check` 通过" % (res["version"] or "未知")
        else:
            res["check_ok"] = False
            res["reason"] = "`criu check` 未通过（退出码 %d）：%s" % (c.returncode, tail[:200])
    except subprocess.TimeoutExpired:
        res["reason"] = "`criu check` 超时（10s）"
    except Exception as exc:  # noqa: BLE001
        res["reason"] = "执行 `criu check` 异常：%s" % exc

    _CRIU_PROBE_CACHE["probe"] = dict(res)
    return res


def _checkpoint_dir(fid):
    return os.path.join(state_dir(), "checkpoints", fid)


def _dir_size(path):
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _criu_dump(pid, pids, fid, probe):
    """对整棵进程树执行真实 `criu dump`。

    返回 dict：ok / error / checkpoint_dir / elapsed_s / checkpoint_bytes / stderr / version。
    成功判定：退出码 0 且检查点目录生成实际文件。
    """
    cdir = _checkpoint_dir(fid)
    try:
        os.makedirs(cdir, mode=0o700, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": "创建检查点目录失败：%s" % exc, "checkpoint_dir": cdir,
                "elapsed_s": 0.0, "checkpoint_bytes": 0, "stderr": "", "version": probe.get("version")}
    argv = [probe["path"], "dump", "-t", str(pid), "-D", cdir, "--shell-job"]
    t0 = time.time()
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=60)
        elapsed = time.time() - t0
        files = [n for n in os.listdir(cdir) if os.path.isfile(os.path.join(cdir, n))]
        stderr = ((p.stderr or "") + (p.stdout or "")).strip()
        if p.returncode == 0 and files:
            return {"ok": True, "error": "", "checkpoint_dir": cdir,
                    "elapsed_s": round(elapsed, 3), "checkpoint_bytes": _dir_size(cdir),
                    "stderr": stderr[:300], "version": probe.get("version")}
        reason = "退出码 %d；目录内文件 %d 个；%s" % (p.returncode, len(files), stderr[:200])
        return {"ok": False, "error": "`criu dump` 失败：%s" % reason, "checkpoint_dir": cdir,
                "elapsed_s": round(elapsed, 3), "checkpoint_bytes": _dir_size(cdir),
                "stderr": stderr[:300], "version": probe.get("version")}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "`criu dump` 超时（60s）", "checkpoint_dir": cdir,
                "elapsed_s": 60.0, "checkpoint_bytes": _dir_size(cdir), "stderr": "",
                "version": probe.get("version")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "执行 `criu dump` 异常：%s" % exc, "checkpoint_dir": cdir,
                "elapsed_s": round(time.time() - t0, 3), "checkpoint_bytes": _dir_size(cdir),
                "stderr": "", "version": probe.get("version")}


def _backend_available():
    if BACKEND == "signal":
        return "signal"
    if BACKEND == "cgroup":
        return "cgroup"
    try:
        if os.path.isfile(os.path.join(CGROUP_ROOT, "cgroup.freeze")) and os.access(CGROUP_ROOT, os.W_OK):
            return "cgroup"
    except Exception:  # noqa: BLE001
        pass
    return "signal"


def _cgroup_setup(fid, pids):
    base = os.path.join(CGROUP_ROOT, "augus-freeze")
    cg = os.path.join(base, fid)
    os.makedirs(cg, exist_ok=True)
    # 尝试启用 memory 控制器（失败不致命，只是无法 reclaim/统计）。
    for parent, ctl in ((CGROUP_ROOT, "+memory"), (base, "+memory")):
        try:
            path = os.path.join(parent, "cgroup.subtree_control")
            if os.path.exists(path):
                with open(path, "a", encoding="utf-8") as f:
                    f.write(ctl)
        except OSError:
            pass
    # 先把进程移入 cgroup，再冻结。
    procs = os.path.join(cg, "cgroup.procs")
    for p in pids:
        with open(procs, "w", encoding="utf-8") as f:
            f.write(str(p))
    with open(os.path.join(cg, "cgroup.freeze"), "w", encoding="utf-8") as f:
        f.write("1")
    return cg


def _cgroup_stats(cg):
    def rd(name):
        try:
            with open(os.path.join(cg, name), "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return None
    before = {}
    for k in ("memory.current", "memory.swap.current"):
        v = rd(k)
        try:
            before[k] = int(v) if v is not None else None
        except ValueError:
            before[k] = None
    return before


def _cgroup_reclaim(cg, before):
    """尝试把匿名页回收到 swap；返回统计（不保证成功）。"""
    cur = before.get("memory.current") or 0
    reclaimed = False
    try:
        if cur > 0 and os.path.exists(os.path.join(cg, "memory.reclaim")):
            with open(os.path.join(cg, "memory.reclaim"), "w", encoding="utf-8") as f:
                f.write(str(cur))
            reclaimed = True
    except OSError:
        pass
    # 等一小会儿让内核统计刷新
    time.sleep(0.05)
    after = _cgroup_stats(cg)
    mem_before = before.get("memory.current")
    mem_after = after.get("memory.current")
    swap_before = before.get("memory.swap.current")
    swap_after = after.get("memory.swap.current")
    freed = 0
    if mem_before is not None and mem_after is not None:
        freed = max(0, mem_before - mem_after)
    swap_delta = 0
    if swap_before is not None and swap_after is not None:
        swap_delta = max(0, swap_after - swap_before)
    return {"reclaim_attempted": reclaimed, "memory_before": mem_before,
            "memory_after": mem_after, "swap_before": swap_before, "swap_after": swap_after,
            "freed_bytes": freed, "swap_delta_bytes": swap_delta}


def _freeze_cgroup_signal(pids, chosen, fid):
    """既有 cgroup / SIGSTOP 冻结路径；返回 (backend_used, cg_path, stats, err)。"""
    cg_path = ""
    stats = {"freed_bytes": 0, "swap_delta_bytes": 0, "memory_before": None,
             "memory_after": None, "reclaim_attempted": False}
    backend_used = chosen
    err = ""
    if chosen == "cgroup":
        cg_guess = os.path.join(CGROUP_ROOT, "augus-freeze", fid)
        try:
            cg_path = _cgroup_setup(fid, pids)
            before = _cgroup_stats(cg_path)
            st = _cgroup_reclaim(cg_path, before)
            stats.update(st)
        except Exception as exc:  # noqa: BLE001
            # 清理可能已移动进程的半成品 cgroup，再回退 signal；不能静默假装成功。
            backend_used = "signal"
            try:
                if os.path.exists(os.path.join(cg_guess, "cgroup.freeze")):
                    with open(os.path.join(cg_guess, "cgroup.freeze"), "w", encoding="utf-8") as f:
                        f.write("0")
                root_procs = os.path.join(CGROUP_ROOT, "cgroup.procs")
                for p in pids:
                    try:
                        with open(root_procs, "w", encoding="utf-8") as f:
                            f.write(str(p))
                    except OSError:
                        pass
                if os.path.isdir(cg_guess):
                    os.rmdir(cg_guess)
            except Exception:  # noqa: BLE001
                pass
            cg_path = ""
            err = str(exc)
    if backend_used == "signal":
        for p in pids:
            try:
                os.kill(p, signal.SIGSTOP)
            except ProcessLookupError:
                pass
            except PermissionError as exc:
                raise FrostError("无权暂停 PID %d：%s" % (p, exc))
    return backend_used, cg_path, stats, err


def freeze(pid, title=None, window_id=None, backend=None):
    """冻结进程树；返回状态 dict。

    backend: "auto" | "cgroup" | "criu" | "signal"（缺省取 AUGUS_FROST_BACKEND，默认 auto）。
    auto 下：CRIU 探测通过且目标安全 → criu；否则 cgroup / signal；CRIU dump 失败时
    如实记录 criu_error 并回退到既有 cgroup/signal 路径（fallback_from="criu"）。
    """
    pid, info = _safe_target(pid)
    pids = process_tree(pid)
    requested = backend or BACKEND or "auto"
    if requested not in ("auto", "cgroup", "criu", "signal"):
        raise FrostError("未知后端：%s" % requested)
    if requested == "cgroup" and not os.path.isdir(CGROUP_ROOT):
        raise FrostError("cgroup v2 根不存在：%s" % CGROUP_ROOT)

    probe = criu_probe()
    if requested == "criu" and not probe["available"]:
        raise FrostError("CRIU 后端不可用：%s" % probe["reason"])

    fid = time.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]

    # Wayland 兼容审计：窗口隐藏能力先问 wayland_compat；不支持时跳过 X11 调用并记录降级。
    wh = wc.support("Frost", "window_hide")
    window_hide_ok = bool(wh.get("supported"))
    degrade_notice = "" if window_hide_ok else wc.degrade_notice("Frost", "window_hide")
    xinfo = None
    if window_hide_ok and os.environ.get("AUGUS_FROST_X11", "1") != "0":
        xinfo = _x11_info(pid, title)
    if window_id and not xinfo:
        xinfo = {"window_id": str(window_id), "title": title or "", "geometry": None}
    if window_id and xinfo:
        xinfo["window_id"] = str(window_id) if not xinfo.get("window_id") else xinfo["window_id"]
    disp_title = (xinfo or {}).get("title") or _display_title(pid, title)

    chosen = requested
    if chosen == "auto":
        chosen = "criu" if probe["available"] else _backend_available()

    backend_used = chosen
    cg_path = ""
    stats = {"freed_bytes": 0, "swap_delta_bytes": 0, "memory_before": None,
             "memory_after": None, "reclaim_attempted": False}
    err = ""
    criu_err = ""
    fallback_from = ""
    dump_meta = {}
    unmapped = False

    if chosen == "criu":
        dump = _criu_dump(pid, pids, fid, probe)
        if dump["ok"]:
            backend_used = "criu"
            dump_meta = {
                "checkpoint_dir": dump["checkpoint_dir"],
                "criu_version": dump["version"],
                "criu_elapsed_s": dump["elapsed_s"],
                "checkpoint_bytes": dump["checkpoint_bytes"],
                "criu_stderr": dump["stderr"],
            }
        else:
            criu_err = dump["error"]
            if requested == "auto":
                # 真实回退到既有 cgroup/signal 路径，不掩盖 CRIU 失败。
                fallback_from = "criu"
                chosen = _backend_available()
                backend_used, cg_path, stats, err = _freeze_cgroup_signal(pids, chosen, fid)
            else:
                raise FrostError(criu_err)
    else:
        backend_used, cg_path, stats, err = _freeze_cgroup_signal(pids, chosen, fid)

    # 窗口隐藏：仅在 wayland_compat 判定支持（X11）时才尝试 unmap。
    if window_hide_ok and xinfo and xinfo.get("window_id"):
        unmapped = _x11_unmap(xinfo["window_id"])

    entry = {
        "id": fid, "pid": pid, "pids": pids, "title": disp_title,
        "cmdline": _cmdline(pid), "comm": info[2], "backend": backend_used,
        "cgroup_path": cg_path, "frozen_at": _now(), "state": "frozen",
        "freed_bytes": int(stats.get("freed_bytes") or 0),
        "swap_delta_bytes": int(stats.get("swap_delta_bytes") or 0),
        "memory_before": stats.get("memory_before"), "memory_after": stats.get("memory_after"),
        "reclaim_attempted": bool(stats.get("reclaim_attempted")),
        "window_id": (xinfo or {}).get("window_id"), "geometry": (xinfo or {}).get("geometry"),
        "x11_unmapped": unmapped, "window_hidden": unmapped,
        "degrade_notice": degrade_notice,
        "notes": [], "fallback_error": err if backend_used != chosen else "",
    }
    if fallback_from:
        entry["fallback_from"] = fallback_from
        entry["criu_error"] = criu_err
    if backend_used == "criu":
        entry.update(dump_meta)
    elif criu_err:
        entry["criu_error"] = criu_err

    if backend_used == "signal":
        entry["notes"].append("未使用 cgroup/swap：仅暂停进程，未释放 RAM")
    elif backend_used == "cgroup" and entry["freed_bytes"] == 0:
        entry["notes"].append("cgroup 已冻结；未统计到内存下降（可能未配置 swap 或无权限回收）")
    if fallback_from:
        entry["notes"].append("CRIU 检查点失败，已回退到 %s 冻结：%s" % (backend_used, criu_err))
    if degrade_notice:
        entry["notes"].append(degrade_notice)
    _write_json(_state_file(fid), entry)
    return entry


def list_entries(include_thawed=False):
    out = []
    try:
        names = os.listdir(state_dir())
    except OSError:
        return out
    for name in sorted(names):
        if not name.endswith(".json"):
            continue
        d = _read_json(os.path.join(state_dir(), name))
        if not d:
            continue
        if not include_thawed and d.get("state") != "frozen":
            continue
        out.append(d)
    return out


def find_entry(ref):
    ref = str(ref)
    # 先按 id 或 pid
    for e in list_entries(include_thawed=False):
        if ref == e.get("id") or ref == str(e.get("pid")):
            return e
    needle = ref.strip().lower()
    for e in list_entries(include_thawed=False):
        if needle and (needle in (e.get("title") or "").lower() or needle in (e.get("cmdline") or "").lower()):
            return e
    return None


def _thaw_criu(ent):
    """对 CRIU 检查点条目执行真实 `criu restore`；失败时救援残留进程并如实记录。"""
    probe = criu_probe()
    cdir = ent.get("checkpoint_dir") or ""
    errors = []
    restored = False
    new_pid = None
    restore_err = ""
    elapsed = 0.0
    restore_stderr = ""

    if not probe["available"]:
        restore_err = "CRIU 不可用，无法从检查点恢复：%s" % probe["reason"]
    elif not cdir or not os.path.isdir(cdir):
        restore_err = "检查点目录不存在：%s" % cdir
    else:
        argv = [probe["path"], "restore", "-D", cdir, "--shell-job", "-d"]
        t0 = time.time()
        try:
            p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, timeout=60)
            elapsed = time.time() - t0
            restore_stderr = ((p.stderr or "") + (p.stdout or "")).strip()[:300]
            restored = p.returncode == 0
            if not restored:
                restore_err = "`criu restore` 退出码 %d：%s" % (p.returncode, restore_stderr[:200])
            else:
                # 检查点内若留有 restore.pid（测试桩或外部工具写入），如实读取新 PID。
                pf = os.path.join(cdir, "restore.pid")
                if os.path.isfile(pf):
                    try:
                        new_pid = int(open(pf, encoding="utf-8").read().strip())
                    except (OSError, ValueError):
                        new_pid = None
        except subprocess.TimeoutExpired:
            restore_err = "`criu restore` 超时（60s）"
        except Exception as exc:  # noqa: BLE001
            restore_err = "执行 `criu restore` 异常：%s" % exc

    if not restored:
        # 降级救援：对残留 PID 取消 SIGSTOP；不假装解冻成功。
        for p in ent.get("pids") or []:
            try:
                os.kill(int(p), signal.SIGCONT)
            except ProcessLookupError:
                pass
            except (PermissionError, OSError):
                pass
        errors.append(restore_err)
        ent["state"] = "restore_failed"
    else:
        ent["state"] = "thawed"
        ent["restored_pid"] = new_pid
        ent["restored_from_pid"] = ent.get("pid")
        ent["restore_elapsed_s"] = round(elapsed, 3)
    ent["thawed_at"] = _now()
    ent["thaw_errors"] = errors
    ent["restore_stderr"] = restore_err or restore_stderr
    _write_json(_state_file(ent["id"]), ent)
    return ent


def thaw(ref):
    ent = find_entry(ref)
    if not ent:
        raise FrostError("找不到冻结项：%s" % ref)
    fid = ent["id"]
    backend = ent.get("backend")
    errors = []

    if backend == "criu":
        return _thaw_criu(ent)

    if backend == "cgroup":
        cg = ent.get("cgroup_path") or ""
        try:
            if cg and os.path.exists(os.path.join(cg, "cgroup.freeze")):
                with open(os.path.join(cg, "cgroup.freeze"), "w", encoding="utf-8") as f:
                    f.write("0")
        except OSError as exc:
            errors.append("解冻 cgroup 失败：%s" % exc)
        # 把进程移回根 cgroup 并清理；失败保留目录但不要阻止解冻。
        for p in ent.get("pids") or []:
            try:
                with open(os.path.join(CGROUP_ROOT, "cgroup.procs"), "w", encoding="utf-8") as f:
                    f.write(str(p))
            except OSError:
                pass
        if cg:
            try:
                os.rmdir(cg)
            except OSError:
                pass
    else:
        for p in ent.get("pids") or []:
            try:
                os.kill(int(p), signal.SIGCONT)
            except ProcessLookupError:
                pass
            except PermissionError as exc:
                errors.append("恢复 PID %s 失败：%s" % (p, exc))
    remapped = False
    if ent.get("window_id") and wc.feature_ok("Frost", "window_hide"):
        remapped = _x11_map(ent["window_id"])
    ent["state"] = "thawed"
    ent["thawed_at"] = _now()
    ent["x11_remapped"] = remapped
    ent["thaw_errors"] = errors
    _write_json(_state_file(fid), ent)
    # 保留最近 50 条 thawed 历史，删更老文件。
    try:
        allf = sorted([x for x in os.listdir(state_dir()) if x.endswith(".json")],
                      key=lambda x: os.path.getmtime(os.path.join(state_dir(), x)), reverse=True)
        for old in allf[50:]:
            try:
                os.unlink(os.path.join(state_dir(), old))
            except OSError:
                pass
    except OSError:
        pass
    return ent


def status():
    entries = list_entries()
    probe = criu_probe()
    wh = wc.support("Frost", "window_hide")
    cf = wc.support("Frost", "cgroup_freeze")
    return {
        "version": VERSION,
        "backend_preferred": _backend_available(),
        "cgroup_root": CGROUP_ROOT,
        "has_swap": bool(_swap_total_bytes() > 0),
        "swap_total_bytes": _swap_total_bytes(),
        "frozen_count": len(entries),
        "freed_bytes_total": sum(int(e.get("freed_bytes") or 0) for e in entries),
        "freed_bytes_total_human": format_bytes(sum(int(e.get("freed_bytes") or 0) for e in entries)),
        "criu": probe,
        "wayland": {
            "session": wc.session_type(),
            "window_hide": wh,
            "cgroup_freeze": cf,
        },
        "entries": entries,
    }


def _swap_total_bytes():
    try:
        for line in open("/proc/meminfo", "r", encoding="utf-8"):
            if line.startswith("SwapTotal:"):
                return int(line.split()[1]) * 1024
    except Exception:  # noqa: BLE001
        pass
    return 0


def find_pid_by_title(title):
    """按标题/命令行模糊匹配运行中进程（优先 GUI 窗口），返回 PID 或 None。"""
    needle = (title or "").strip().lower()
    if not needle:
        return None
    if shutil.which("xdotool") and os.environ.get("DISPLAY"):
        try:
            p = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", title],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=3)
            for wid in [x.strip() for x in p.stdout.splitlines() if x.strip()][:5]:
                q = subprocess.run(["xdotool", "getwindowpid", wid], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, timeout=2)
                if q.stdout.strip().isdigit():
                    return int(q.stdout.strip())
        except Exception:  # noqa: BLE001
            pass
    best = None
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        if pid <= 1 or pid == os.getpid():
            continue
        cmd = _cmdline(pid).lower()
        comm = (_proc_stat(pid) or (None, None, ""))[2].lower()
        if needle in comm or needle in cmd:
            if "augus-frost" in cmd:
                continue
            best = pid if best is None else best
    return best


def format_bytes(n):
    n = int(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%.1f %s" % (n, unit)) if unit != "B" else ("%d B" % n)
        n /= 1024.0
    return "%d B" % n
