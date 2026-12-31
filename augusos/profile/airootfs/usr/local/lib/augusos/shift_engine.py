#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus Shift 异构任务调度器（V1.0.0 原型）。

它不做“GPU 模拟 CPU”这种不现实的通用指令翻译；它做：
  · 对已知工作负载提取特征（数据规模/并行度/分支规则度/算术强度/传输代价）；
  · 仅为具备 CPU/GPU 双后端的负载做 CPU ↔ GPU 决策；
  · 运行真实任务并记录实测耗时，无法加速时诚实回退 CPU。
当前内置负载：hash（CPU 长任务）、matmul（规则并行，有 CUDA 时走 GPU）、textindex（分支/I/O 型，CPU）。
GPU 后端只在检测到 PyTorch + CUDA 时启用；本机无 GPU 时不会伪造 GPU 结果。
"""
import datetime
import hashlib
import importlib.util
import json
import math
import os
import random
import re
import subprocess
import time

VERSION = "V1.0.0"
STATE_DIR = os.environ.get("AUGUS_SHIFT_STATE") or os.path.expanduser("~/.config/augusos/shift")

# ----------------------------- 插件机制常量 -----------------------------
BUILTIN_WORKLOADS = ("hash", "matmul", "textindex")
PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
PLUGIN_FUNC_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ALLOWED_LICENSES = {
    "GPL-2.0-or-later", "GPL-3.0-or-later", "LGPL-2.1-or-later", "LGPL-3.0-or-later",
    "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0", "Python-2.0",
}
_BUILTIN_ENTRY = "内置负载"
_plugin_modules = {}


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _state_file():
    d = STATE_DIR
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, "state.json")


def load_state():
    try:
        with open(_state_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"history": [], "totals": {"jobs": 0, "cpu_jobs": 0, "gpu_jobs": 0, "ms": 0.0}}


def save_state(st):
    p = _state_file()
    d = os.path.dirname(p)
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError:
        pass
    tmp = p + ".tmp.%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
    except OSError:
        pass
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def gpu_info():
    """检测可选 GPU 后端；返回 {available, backend, detail}。"""
    try:
        import torch  # type: ignore
        if torch.cuda.is_available():
            try:
                name = torch.cuda.get_device_name(0)
            except Exception:  # noqa: BLE001
                name = "CUDA GPU"
            return {"available": True, "backend": "torch-cuda", "detail": name}
    except Exception:  # noqa: BLE001
        pass
    return {"available": False, "backend": "none",
            "detail": "未检测到可用的 CUDA/PyTorch 后端（可安装 python3-torch + CUDA 驱动）"}


def cpu_info():
    model = ""
    try:
        for line in open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace"):
            if line.lower().startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return {"model": model or "Unknown CPU", "cores": os.cpu_count() or 1,
            "loadavg": list(os.getloadavg()) if hasattr(os, "getloadavg") else []}


def _numpy():
    try:
        import numpy as np  # type: ignore
        return np
    except Exception:  # noqa: BLE001
        return None


def size_default(name):
    return {"hash": 512, "matmul": 160, "textindex": 512}.get(name, 64)


def features(name, size=None):
    """工作负载画像（不依赖硬件）：用于解释决策。"""
    if name not in BUILTIN_WORKLOADS:
        disc = discover_plugins()
        if name in disc["plugins"]:
            info = disc["plugins"][name]
            n = int(size or _plugin_default_size(info["sizes"]))
            f = dict(info["features"])
            f["name"] = name
            f["size"] = n
            f.setdefault("kind", info["manifest"].get("description", name))
            f.setdefault("gpu_capable", False)
            return f
        raise ValueError("未知负载：%s（可用：%s）" % (name, " / ".join(BUILTIN_WORKLOADS)))
    n = int(size or size_default(name))
    if name == "hash":
        return {"name": "hash", "size": n, "kind": "批处理 SHA-256 哈希",
                "parallel_ratio": 0.92, "branchiness": "low", "arithmetic_intensity": "low",
                "transfer_per_op": "高（每块数据需送入 GPU，但 SHA-256 无 GPU 后端）",
                "gpu_capable": False, "cpu_ops": n * 65536}
    if name == "matmul":
        return {"name": "matmul", "size": n, "kind": "N×N 矩阵乘法（float32）",
                "parallel_ratio": 0.99, "branchiness": "none", "arithmetic_intensity": "high",
                "transfer_per_op": "低（数据可批量传输，计算量 O(N^3)）",
                "gpu_capable": True, "cpu_ops": n ** 3 * 2}
    if name == "textindex":
        return {"name": "textindex", "size": n, "kind": "文本分词/索引（内存+分支型）",
                "parallel_ratio": 0.30, "branchiness": "high", "arithmetic_intensity": "low",
                "transfer_per_op": "低但分支发散严重，GPU 无收益",
                "gpu_capable": False, "cpu_ops": n * 120}
    raise ValueError("未知负载：%s（可用：hash / matmul / textindex）" % name)


def decide(name, size=None, forced="auto", gpu_available=None):
    """返回 {backend, reason, features, gpu_available, estimated_gain}。"""
    if forced not in ("auto", "cpu", "gpu"):
        raise ValueError("backend 必须是 auto/cpu/gpu")
    if gpu_available is None:
        gpu_available = gpu_info()["available"]
    if name not in BUILTIN_WORKLOADS:
        f = features(name, size)
        if forced == "gpu" and not f.get("gpu_capable"):
            raise ValueError("插件 %s 未声明 GPU 后端，不能强制使用 GPU" % name)
        if forced == "gpu":
            if not gpu_available:
                raise RuntimeError("本机未检测到可用 GPU 后端，无法强制 GPU")
            used, reason = "gpu", "调用方指定 GPU 后端"
        elif forced == "cpu":
            used, reason = "cpu", "用户/调用方指定 CPU 后端"
        elif f.get("gpu_capable") and gpu_available:
            used, reason = "gpu", "插件声明支持 GPU 且本机检测到 GPU 后端"
        else:
            used, reason = "cpu", "插件为纯 CPU 负载（未声明 GPU 后端），使用 CPU"
        return {"backend": used, "reason": reason, "features": f,
                "gpu_available": bool(gpu_available), "estimated_gain": 1.0}
    f = features(name, size)
    if gpu_available is None:
        gpu_available = gpu_info()["available"]
    # 阈值：矩阵足够大才值得走 GPU（启动/传输开销）
    if forced == "cpu":
        return {"backend": "cpu", "reason": "用户/调用方指定 CPU 后端", "features": f,
                "gpu_available": bool(gpu_available), "estimated_gain": 1.0}
    if forced == "gpu":
        if not f["gpu_capable"]:
            raise ValueError("负载 %s 没有 GPU 后端，不能强制使用 GPU" % name)
        if not gpu_available:
            raise RuntimeError("本机未检测到可用 GPU 后端，无法强制 GPU")
        return {"backend": "gpu", "reason": "调用方指定 GPU 后端", "features": f,
                "gpu_available": True, "estimated_gain": 4.0}
    if not f["gpu_capable"]:
        if name == "textindex":
            reason = "分支/随机访问占比高（parallel≈0.30），GPU 线程发散会变慢；CPU 处理更合适"
        else:
            reason = "负载规则但当前仅提供 CPU 后端（无 GPU 版 SHA-256 内核），使用 CPU"
        return {"backend": "cpu", "reason": reason, "features": f,
                "gpu_available": bool(gpu_available), "estimated_gain": 1.0}
    # matmul
    if not gpu_available:
        return {"backend": "cpu", "reason": "矩阵规则可并行，但本机未检测到 CUDA/PyTorch GPU 后端，回退 CPU",
                "features": f, "gpu_available": False, "estimated_gain": 1.0}
    if f["size"] < 96:
        return {"backend": "cpu", "reason": "矩阵过小（N<%d），GPU 启动/传输开销大于计算收益，留在 CPU" % 96,
                "features": f, "gpu_available": True, "estimated_gain": 1.0}
    return {"backend": "gpu", "reason": "规则大矩阵：parallel≈0.99、算术强度高、数据可批量传输，适合 GPU",
            "features": f, "gpu_available": True, "estimated_gain": round(2.0 + min(4.0, f["size"] / 256.0), 1)}


# ----------------------------- 真实工作负载实现 -----------------------------
def _work_hash(size, backend="cpu"):
    if backend != "cpu":
        raise RuntimeError("hash 负载没有 GPU 后端")
    block = b"augus-os-shift-" * 4096
    h = hashlib.sha256()
    t0 = time.perf_counter()
    for i in range(int(size)):
        h.update(block)
        h.update(str(i).encode())
    digest = h.hexdigest()
    return time.perf_counter() - t0, {"sha256_prefix": digest[:16], "blocks": int(size)}


def _work_matmul(size, backend="cpu"):
    n = int(size)
    if backend == "gpu":
        import torch  # type: ignore
        if not torch.cuda.is_available():
            raise RuntimeError("torch.cuda 不可用")
        dev = torch.device("cuda")
        a = torch.randn((n, n), device=dev, dtype=torch.float32)
        b = torch.randn((n, n), device=dev, dtype=torch.float32)
        t0 = time.perf_counter()
        c = a @ b
        torch.cuda.synchronize()
        dt = time.perf_counter() - t0
        return dt, {"backend": "torch-cuda", "checksum": float(c[0, 0].item())}
    np = _numpy()
    if np is not None:
        rng = np.random.default_rng(42)
        a = rng.standard_normal((n, n), dtype=np.float32)
        b = rng.standard_normal((n, n), dtype=np.float32)
        t0 = time.perf_counter()
        c = a @ b
        dt = time.perf_counter() - t0
        return dt, {"backend": "numpy-cpu", "checksum": float(c[0, 0])}
    # 纯 Python 回退（小尺寸才现实）
    rnd = random.Random(42)
    a = [[rnd.random() for _ in range(n)] for _ in range(n)]
    b = [[rnd.random() for _ in range(n)] for _ in range(n)]
    t0 = time.perf_counter()
    c = [[sum(a[i][k] * b[k][j] for k in range(n)) for j in range(n)] for i in range(n)]
    dt = time.perf_counter() - t0
    return dt, {"backend": "python-cpu", "checksum": c[0][0]}


def _work_textindex(size, backend="cpu"):
    if backend != "cpu":
        raise RuntimeError("textindex 负载没有 GPU 后端")
    words = ["augus", "liquid", "glass", "frost", "shift", "语令", "调度", "冰封", "设置", "系统"]
    rnd = random.Random(7)
    n = int(size)
    docs = [" ".join(rnd.choice(words) for _ in range(10)) for _ in range(n)]
    t0 = time.perf_counter()
    idx = {}
    for di, doc in enumerate(docs):
        for tok in re.split(r"\s+", doc.strip()):
            if tok:
                idx.setdefault(tok, []).append(di)
    dt = time.perf_counter() - t0
    return dt, {"backend": "python-cpu", "terms": len(idx), "docs": n}


def run_workload(name, size=None, backend="auto", record=True):
    name = name.lower()
    if name not in BUILTIN_WORKLOADS:
        return run_plugin(name, size, backend, record=record)
    size = int(size or size_default(name))
    dec = decide(name, size, forced=backend)
    used = dec["backend"]
    t_all = time.perf_counter()
    try:
        if name == "hash":
            dt, detail = _work_hash(size, used)
        elif name == "matmul":
            dt, detail = _work_matmul(size, used)
        else:
            dt, detail = _work_textindex(size, used)
    except Exception as exc:  # GPU 失败自动回退 CPU，并如实记录
        if used != "cpu":
            fallback_reason = "GPU 执行失败（%s），自动回退 CPU" % exc
            used = "cpu"
            if name == "hash":
                dt, detail = _work_hash(size, used)
            elif name == "matmul":
                dt, detail = _work_matmul(size, used)
            else:
                dt, detail = _work_textindex(size, used)
            dec = dict(dec); dec["backend"] = "cpu"; dec["reason"] = fallback_reason
        else:
            raise
    elapsed_ms = dt * 1000.0
    wall_ms = (time.perf_counter() - t_all) * 1000.0
    job = {
        "id": time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(
            ("%s:%s:%s" % (name, size, time.time())).encode()).hexdigest()[:6],
        "workload": name, "size": size, "requested_backend": backend,
        "decision": dec["backend"], "backend_used": used, "reason": dec["reason"],
        "estimated_gain": dec.get("estimated_gain", 1.0), "gpu_available": dec.get("gpu_available", False),
        "elapsed_ms": round(elapsed_ms, 2), "wall_ms": round(wall_ms, 2),
        "detail": detail, "ts": _now(),
    }
    if record:
        st = load_state()
        hist = st.get("history") or []
        hist.insert(0, job)
        st["history"] = hist[:30]
        tot = st.setdefault("totals", {"jobs": 0, "cpu_jobs": 0, "gpu_jobs": 0, "ms": 0.0})
        tot["jobs"] = int(tot.get("jobs", 0)) + 1
        tot["cpu_jobs" if used == "cpu" else "gpu_jobs"] = int(tot.get("cpu_jobs" if used == "cpu" else "gpu_jobs", 0)) + 1
        tot["ms"] = round(float(tot.get("ms", 0.0)) + elapsed_ms, 2)
        save_state(st)
    return job


def status():
    st = load_state()
    g = gpu_info()
    return {
        "version": VERSION,
        "cpu": cpu_info(),
        "gpu": g,
        "workloads": list(BUILTIN_WORKLOADS),
        "policy_note": "仅对具备 CPU/GPU 双后端的规则并行负载尝试 GPU；不进行通用 GPU 模拟 CPU",
        "totals": st.get("totals", {}),
        "history": (st.get("history") or [])[:10],
        "plugins": [r["id"] for r in registry() if r["source"] == "plugin"],
    }


def bench():
    jobs = []
    jobs.append(run_workload("hash", 256, "auto"))
    jobs.append(run_workload("textindex", 256, "auto"))
    # 小矩阵用 CPU，避免没有 numpy 时过慢；有 numpy 时可以到 96。
    n = 96 if _numpy() is not None else 24
    jobs.append(run_workload("matmul", n, "auto"))
    return {"jobs": jobs, "gpu": gpu_info()}


# ----------------------------- 插件加载器 -----------------------------
def plugin_search_paths():
    """返回 [(source, dir)]，优先级从高到低：用户 → 追加 → 系统。"""
    system = os.environ.get("AUGUS_SHIFT_SYSTEM_PLUGINS") or "/etc/augusos/shift/plugins"
    user = os.environ.get("AUGUS_SHIFT_USER_PLUGINS") or os.path.join(
        os.path.expanduser("~/.config/augusos/shift/plugins"))
    extra = [p for p in os.environ.get("AUGUS_SHIFT_PLUGINS", "").split(os.pathsep) if p]
    paths = [("user", user)]
    paths.extend(("extra", p) for p in extra)
    paths.append(("system", system))
    return paths


def _plugin_default_size(sizes):
    if isinstance(sizes, dict):
        for k in ("medium", "default", "small", "large"):
            if k in sizes and isinstance(sizes[k], (int, float)):
                return sizes[k]
        if sizes:
            return next(iter(sizes.values()))
    return 64


def validate_manifest(manifest, plugin_dir):
    """严格校验清单，返回中文错误列表（空列表表示通过）。"""
    errors = []
    if not isinstance(manifest, dict):
        return ["manifest.json 必须是 JSON 对象"]
    for key in ("name", "version", "entry", "function"):
        if key not in manifest:
            errors.append("缺少必填字段：%s" % key)
    for key in ("name", "version", "description", "author"):
        if key in manifest and manifest[key] is not None and not isinstance(manifest[key], str):
            errors.append("字段 %s 必须是字符串" % key)
    license_val = manifest.get("license")
    if license_val is not None:
        if not isinstance(license_val, str) or license_val not in ALLOWED_LICENSES:
            errors.append("license 字段非法：%r（允许：%s）" % (
                license_val, ", ".join(sorted(ALLOWED_LICENSES))))
    entry = manifest.get("entry")
    base = os.path.normpath(plugin_dir)
    if isinstance(entry, str):
        if os.path.isabs(entry):
            errors.append("entry 必须是相对插件目录的相对路径，不得使用绝对路径")
        elif not entry.endswith(".py"):
            errors.append("entry 必须是 .py 文件")
        else:
            target = os.path.normpath(os.path.join(base, entry))
            if target != base and not target.startswith(base + os.sep):
                errors.append("entry 路径越界：不得指向插件目录之外（路径穿越）")
            elif not os.path.isfile(target):
                errors.append("entry 文件不存在：%s" % entry)
    func = manifest.get("function")
    if not isinstance(func, str) or not PLUGIN_FUNC_RE.match(func):
        errors.append("function 字段非法：必须是合法 Python 函数名（字母/下划线开头）")
    feats = manifest.get("features")
    if feats is not None:
        if not isinstance(feats, dict):
            errors.append("features 必须是对象")
        else:
            if "gpu_capable" in feats and not isinstance(feats["gpu_capable"], bool):
                errors.append("features.gpu_capable 必须是布尔值")
            if "workload" in feats and not isinstance(feats["workload"], str):
                errors.append("features.workload 必须是字符串")
            if "parallel_ratio" in feats and not isinstance(feats["parallel_ratio"], (int, float)):
                errors.append("features.parallel_ratio 必须是数字")
    sizes = manifest.get("sizes")
    if sizes is not None:
        if not isinstance(sizes, dict):
            errors.append("sizes 必须是对象")
        else:
            for tier, val in sizes.items():
                if not isinstance(val, (int, float)) or val <= 0:
                    errors.append("sizes.%s 必须是正数" % tier)
    if "min_augus_version" in manifest and manifest["min_augus_version"] is not None:
        if not isinstance(manifest["min_augus_version"], str):
            errors.append("min_augus_version 必须是字符串")
    return errors


def discover_plugins():
    """合并系统/用户/追加目录发现插件。

    返回 {"plugins": {id: record}, "errors": [{source,dir,id,error}],
           "shadowed": [{id, kept_source, kept_dir, shadowed_source, shadowed_dir}]}。
    同 id 时优先级最高者保留，低优先级记录为 shadowed；非法清单跳过并记录错误，不崩溃。
    """
    result = {"plugins": {}, "errors": [], "shadowed": []}
    scanned = []
    for source, root in plugin_search_paths():
        if not os.path.isdir(root):
            continue
        try:
            names = sorted(os.listdir(root))
        except OSError as exc:
            result["errors"].append({"source": source, "dir": root, "id": None,
                                     "error": "无法读取插件目录：%s" % exc})
            continue
        for name in names:
            pdir = os.path.join(root, name)
            if not os.path.isdir(pdir):
                continue
            if not PLUGIN_ID_RE.match(name):
                result["errors"].append({
                    "source": source, "dir": pdir, "id": name,
                    "error": "插件 id 非法：%r（须匹配 ^[a-z0-9][a-z0-9_-]{1,31}$）" % name})
                continue
            scanned.append((source, root, name, pdir))
    for source, root, pid, pdir in scanned:
        manifest_path = os.path.join(pdir, "manifest.json")
        if not os.path.isfile(manifest_path):
            result["errors"].append({"source": source, "dir": pdir, "id": pid,
                                     "error": "缺少 manifest.json"})
            continue
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except json.JSONDecodeError as exc:
            result["errors"].append({"source": source, "dir": pdir, "id": pid,
                                     "error": "manifest.json 不是合法 JSON：%s" % exc})
            continue
        verrs = validate_manifest(manifest, pdir)
        if verrs:
            result["errors"].append({"source": source, "dir": pdir, "id": pid,
                                     "error": "；".join(verrs)})
            continue
        record = {
            "id": pid, "source": source, "dir": pdir, "manifest": manifest,
            "entry": os.path.normpath(os.path.join(pdir, manifest["entry"])),
            "features": manifest.get("features") or {},
            "sizes": manifest.get("sizes") or {},
            "status": "ok", "error": None,
        }
        if pid in result["plugins"]:
            old = result["plugins"][pid]
            result["shadowed"].append({
                "id": pid, "kept_source": old["source"], "kept_dir": old["dir"],
                "shadowed_source": source, "shadowed_dir": pdir})
        else:
            result["plugins"][pid] = record
    return result


def load_plugin(pid):
    """按文件路径加载插件模块并返回 (module, func, info)；隔离模块名。"""
    disc = discover_plugins()
    if pid not in disc["plugins"]:
        errs = [e for e in disc["errors"] if e["id"] == pid]
        raise ValueError("插件 %s 不可用：%s" % (
            pid, errs[0]["error"] if errs else "未在任何插件目录中发现"))
    if pid in _plugin_modules:
        return _plugin_modules[pid]
    info = disc["plugins"][pid]
    manifest = info["manifest"]
    mod_name = "augus_shift_plugin_%s_%d" % (
        re.sub(r"[^a-z0-9]", "_", pid), len(_plugin_modules))
    try:
        spec = importlib.util.spec_from_file_location(mod_name, info["entry"])
        if spec is None or spec.loader is None:
            raise ValueError("无法为插件构造模块规格：%s" % info["entry"])
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as exc:  # 加载异常如实上报，不伪装成功
        raise ValueError("插件加载失败：%s" % exc)
    func = getattr(mod, manifest["function"], None)
    if not callable(func):
        raise ValueError("入口函数 %s 不可调用" % manifest["function"])
    _plugin_modules[pid] = (mod, func, info)
    return _plugin_modules[pid]


def plugin_info(pid):
    """返回插件详情；不可用时抛出 ValueError。"""
    disc = discover_plugins()
    if pid in disc["plugins"]:
        info = disc["plugins"][pid]
        return {"id": pid, "status": "ok", "source": info["source"], "dir": info["dir"],
                "manifest": info["manifest"], "features": info["features"], "sizes": info["sizes"]}
    errs = [e for e in disc["errors"] if e["id"] == pid]
    raise ValueError("插件 %s 未找到或不可用：%s" % (
        pid, errs[0]["error"] if errs else "未在任何插件目录中发现"))


def registry():
    """统一列出内置负载与插件，供 CLI/GUI 展示。"""
    out = []
    for b in BUILTIN_WORKLOADS:
        f = features(b)
        out.append({"id": b, "source": "builtin", "name": b, "version": VERSION,
                    "description": f.get("kind", ""), "features": f, "sizes": {},
                    "status": "ok", "error": None})
    disc = discover_plugins()
    for pid in sorted(disc["plugins"]):
        info = disc["plugins"][pid]
        m = info["manifest"]
        out.append({"id": pid, "source": "plugin", "name": m.get("name"),
                    "version": m.get("version"), "description": m.get("description"),
                    "features": info["features"], "sizes": info["sizes"],
                    "status": "ok", "error": None, "dir": info["dir"],
                    "source_kind": info["source"]})
    for e in disc["errors"]:
        if e["id"]:
            out.append({"id": e["id"], "source": "plugin", "name": e["id"],
                        "version": None, "description": None, "features": {}, "sizes": {},
                        "status": "error", "error": e["error"], "dir": e["dir"],
                        "source_kind": e["source"]})
    return out


def run_plugin(pid, size=None, backend="auto", record=True):
    """真实执行插件函数，返回与内置记录兼容的任务记录（只增字段）。"""
    _mod, func, info = load_plugin(pid)
    manifest = info["manifest"]
    feats = info["features"]
    if size is None:
        size = _plugin_default_size(info["sizes"])
    size = int(size)
    if backend not in ("auto", "cpu", "gpu"):
        raise ValueError("backend 必须是 auto/cpu/gpu")
    gpu_capable = bool(feats.get("gpu_capable", False))
    gpu_avail = gpu_info()["available"]
    if backend == "gpu" and not gpu_capable:
        raise ValueError("插件 %s 未声明 GPU 后端，不能强制使用 GPU" % pid)
    if backend == "auto":
        used = "gpu" if gpu_capable and gpu_avail else "cpu"
    else:
        used = backend
    t_all = time.perf_counter()
    t0 = time.perf_counter()
    try:
        detail = func(size, used)
    except Exception as exc:  # 插件异常如实返回，不假装成功
        raise RuntimeError("插件执行失败：%s" % exc)
    dt = time.perf_counter() - t0
    if not isinstance(detail, dict):
        raise ValueError("插件返回值必须是 dict，实际类型：%s" % type(detail).__name__)
    elapsed_ms = dt * 1000.0
    wall_ms = (time.perf_counter() - t_all) * 1000.0
    reason = "插件负载：%s" % (feats.get("workload") or manifest.get("name") or pid)
    job = {
        "id": time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(
            ("plugin:%s:%s:%s" % (pid, size, time.time())).encode()).hexdigest()[:6],
        "workload": pid, "size": size, "requested_backend": backend,
        "decision": used, "backend_used": used, "reason": reason,
        "estimated_gain": 1.0, "gpu_available": gpu_avail,
        "elapsed_ms": round(elapsed_ms, 2), "wall_ms": round(wall_ms, 2),
        "detail": detail, "ts": _now(),
        "source": "plugin", "plugin": pid,
        "plugin_name": manifest.get("name"), "plugin_version": manifest.get("version"),
    }
    if record:
        st = load_state()
        hist = st.get("history") or []
        hist.insert(0, job)
        st["history"] = hist[:30]
        tot = st.setdefault("totals", {"jobs": 0, "cpu_jobs": 0, "gpu_jobs": 0, "ms": 0.0})
        tot["jobs"] = int(tot.get("jobs", 0)) + 1
        tot["cpu_jobs" if used == "cpu" else "gpu_jobs"] = int(
            tot.get("cpu_jobs" if used == "cpu" else "gpu_jobs", 0)) + 1
        tot["ms"] = round(float(tot.get("ms", 0.0)) + elapsed_ms, 2)
        save_state(st)
    return job
