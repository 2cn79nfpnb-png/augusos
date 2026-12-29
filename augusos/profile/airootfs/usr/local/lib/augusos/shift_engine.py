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
import json
import math
import os
import random
import re
import subprocess
import time

VERSION = "V1.0.0"
STATE_DIR = os.environ.get("AUGUS_SHIFT_STATE") or os.path.expanduser("~/.config/augusos/shift")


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
    f = features(name, size)
    if forced not in ("auto", "cpu", "gpu"):
        raise ValueError("backend 必须是 auto/cpu/gpu")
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
    if name not in ("hash", "matmul", "textindex"):
        raise ValueError("未知负载：%s" % name)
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
        "workloads": ["hash", "matmul", "textindex"],
        "policy_note": "仅对具备 CPU/GPU 双后端的规则并行负载尝试 GPU；不进行通用 GPU 模拟 CPU",
        "totals": st.get("totals", {}),
        "history": (st.get("history") or [])[:10],
    }


def bench():
    jobs = []
    jobs.append(run_workload("hash", 256, "auto"))
    jobs.append(run_workload("textindex", 256, "auto"))
    # 小矩阵用 CPU，避免没有 numpy 时过慢；有 numpy 时可以到 96。
    n = 96 if _numpy() is not None else 24
    jobs.append(run_workload("matmul", n, "auto"))
    return {"jobs": jobs, "gpu": gpu_info()}
