#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus Frost 冰封引擎（V1.0.0 原型）。

目标：把一个窗口对应的整组进程冻结，并尽可能把匿名内存换出到磁盘 swap，
      释放 RAM；解冻时恢复进程与窗口。

两种真实后端：
  · cgroup：cgroup v2 的 cgroup.freeze + memory.reclaim（需要可写 cgroup 与 swap）；
  · signal：SIGSTOP/SIGCONT 仅暂停进程，不释放 RAM（无 cgroup/swap 时的诚实回退）。
绝不把 signal 模式宣称为“释放内存”；状态里明确 backend 与 freed_bytes。
"""
import datetime
import json
import os
import shutil
import signal
import subprocess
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


def freeze(pid, title=None, window_id=None, backend=None):
    """冻结进程树；返回状态 dict。"""
    pid, info = _safe_target(pid)
    pids = process_tree(pid)
    chosen = backend or _backend_available()
    if chosen not in ("cgroup", "signal"):
        raise FrostError("未知后端：%s" % chosen)
    if chosen == "cgroup" and not os.path.isdir(CGROUP_ROOT):
        raise FrostError("cgroup v2 根不存在：%s" % CGROUP_ROOT)
    fid = time.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    xinfo = _x11_info(pid, title) if os.environ.get("AUGUS_FROST_X11", "1") != "0" else None
    if window_id and not xinfo:
        xinfo = {"window_id": str(window_id), "title": title or "", "geometry": None}
    if window_id and xinfo:
        xinfo["window_id"] = str(window_id) if not xinfo.get("window_id") else xinfo["window_id"]
    disp_title = (xinfo or {}).get("title") or _display_title(pid, title)
    cg_path = ""
    stats = {"freed_bytes": 0, "swap_delta_bytes": 0, "memory_before": None,
             "memory_after": None, "reclaim_attempted": False}
    backend_used = chosen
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
        else:
            err = ""
    else:
        err = ""
    if backend_used == "signal":
        for p in pids:
            try:
                os.kill(p, signal.SIGSTOP)
            except ProcessLookupError:
                pass
            except PermissionError as exc:
                raise FrostError("无权暂停 PID %d：%s" % (p, exc))
    unmapped = False
    if xinfo and xinfo.get("window_id"):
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
        "x11_unmapped": unmapped,
        "notes": [], "fallback_error": err if backend_used != chosen else "",
    }
    if backend_used == "signal":
        entry["notes"].append("未使用 cgroup/swap：仅暂停进程，未释放 RAM")
    elif entry["freed_bytes"] == 0:
        entry["notes"].append("cgroup 已冻结；未统计到内存下降（可能未配置 swap 或无权限回收）")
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


def thaw(ref):
    ent = find_entry(ref)
    if not ent:
        raise FrostError("找不到冻结项：%s" % ref)
    fid = ent["id"]
    backend = ent.get("backend")
    errors = []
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
    if ent.get("window_id"):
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
    return {
        "version": VERSION,
        "backend_preferred": _backend_available(),
        "cgroup_root": CGROUP_ROOT,
        "has_swap": bool(_swap_total_bytes() > 0),
        "swap_total_bytes": _swap_total_bytes(),
        "frozen_count": len(entries),
        "freed_bytes_total": sum(int(e.get("freed_bytes") or 0) for e in entries),
        "freed_bytes_total_human": format_bytes(sum(int(e.get("freed_bytes") or 0) for e in entries)),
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
