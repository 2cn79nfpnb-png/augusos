#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus Shift 插件机制测试：真实示例插件执行、非法清单拒绝、内置负载不变、CLI/GUI stub。"""
import importlib.machinery
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
BIN = os.path.join(AIROOT, "usr/local/bin")
SHIPPED = os.path.join(AIROOT, "etc/augusos/shift/plugins")

TMP = tempfile.mkdtemp(prefix="shift-test-")
HOME = os.path.join(TMP, "home")
STATE = os.path.join(TMP, "state")
SYS = os.path.join(TMP, "system")
USER = os.path.join(TMP, "user")
EXTRA = os.path.join(TMP, "extra")
for d in (HOME, STATE, SYS, USER, EXTRA):
    os.makedirs(d, exist_ok=True)

for k in list(os.environ):
    if k.startswith("AUGUS_SHIFT"):
        os.environ.pop(k, None)
os.environ.update({
    "HOME": HOME,
    "AUGUS_SHIFT_STATE": STATE,
    "AUGUS_SHIFT_SYSTEM_PLUGINS": SHIPPED,
    "AUGUS_SHIFT_USER_PLUGINS": USER,
    "AUGUS_SHIFT_PLUGINS": EXTRA,
})
sys.path.insert(0, LIB)

import shift_engine as se  # noqa: E402


def write_plugin(root, pid, manifest, entry_code=None, raw_manifest=None):
    d = os.path.join(root, pid)
    os.makedirs(d, exist_ok=True)
    if raw_manifest is not None:
        with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
            f.write(raw_manifest)
    elif manifest is not None:
        with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False)
    if entry_code is not None:
        with open(os.path.join(d, "workload.py"), "w", encoding="utf-8") as f:
            f.write(entry_code)


VALID = {
    "name": "演示", "version": "1.0.0", "description": "演示插件",
    "license": "GPL-2.0-or-later", "entry": "workload.py", "function": "run",
    "features": {"workload": "demo", "gpu_capable": False}, "sizes": {"medium": 1024},
}

# ---- 非法清单分支（放用户目录）----
write_plugin(USER, "missing-field", {"name": "x", "version": "1.0.0", "function": "run"})
write_plugin(USER, "bad-json", None, raw_manifest="{not json")
write_plugin(USER, "traversal", dict(VALID, entry="../escape.py", function="run"),
             "def run(size, backend): return {}\n")
write_plugin(USER, "entry-missing", dict(VALID, entry="missing.py"),
             "def run(size, backend): return {}\n")
write_plugin(USER, "bad-function", dict(VALID, function="1run"),
             "def run(size, backend): return {}\n")
write_plugin(USER, "bad-license", dict(VALID, license="Proprietary-1.0"),
             "def run(size, backend): return {}\n")
write_plugin(USER, "bad-features", dict(VALID, features={"gpu_capable": "yes"}),
             "def run(size, backend): return {}\n")
os.makedirs(os.path.join(USER, "Bad_ID"), exist_ok=True)
write_plugin(USER, "Bad_ID", VALID, "def run(size, backend): return {}\n")

# ---- 同名覆盖：用户目录覆盖系统目录 prime-count ----
write_plugin(USER, "prime-count", {
    "name": "用户覆盖版素数", "version": "9.9.9", "description": "用户目录覆盖",
    "license": "GPL-2.0-or-later", "entry": "workload.py", "function": "run",
    "features": {"workload": "demo", "gpu_capable": False}, "sizes": {"medium": 10000},
}, "def run(size, backend): return {\"primes\": -1, \"limit\": int(size)}\n")

# ---- 执行期抛异常插件（追加目录）----
write_plugin(EXTRA, "boom", dict(VALID),
             "def run(size, backend):\n    raise RuntimeError(\"boom 故意失败\")\n")


def main():
    # 1. 发现随附示例插件（系统目录）
    disc = se.discover_plugins()
    ids = set(disc["plugins"])
    assert "hash-throughput" in ids, ids
    assert "prime-count" in ids, ids
    print("PASS: 发现示例插件 hash-throughput / prime-count")

    # 2. 真实执行 hash-throughput，结果非空、确定性、耗时>0
    j1 = se.run_plugin("hash-throughput", 512, "auto")
    j2 = se.run_plugin("hash-throughput", 512, "auto")
    assert j1["elapsed_ms"] > 0 and j2["elapsed_ms"] > 0
    assert j1["detail"]["sha256"] and j1["detail"]["iterations"] == 512
    assert j1["detail"]["sha256"] == j2["detail"]["sha256"], "哈希结果须确定性"
    assert j1["backend_used"] == "cpu"
    print("PASS: hash-throughput 真实计算，校验和确定性，耗时 > 0")

    # 3. prime-count：用户目录覆盖版优先，系统版被 shadowed
    jp = se.run_plugin("prime-count", 20000, "auto")
    assert jp["source"] == "plugin" and jp["plugin_version"] == "9.9.9"
    assert jp["detail"]["limit"] == 20000
    assert se.discover_plugins()["plugins"]["prime-count"]["source"] == "user"
    print("PASS: 同名插件用户目录优先，shadowed 记录覆盖关系")

    # 4. 状态记录含 source=plugin / plugin_version 等只增字段
    st = se.load_state()
    rec = st["history"][0]
    assert rec["source"] == "plugin"
    assert rec["plugin"] == "prime-count"
    assert rec["plugin_version"] == "9.9.9"
    assert "plugin_name" in rec
    print("PASS: state 记录含 source=plugin、plugin_version 等字段")

    # 5. 内置负载语义不变
    fh = se.features("hash")
    assert fh["gpu_capable"] is False and "sha256" not in fh
    fm = se.features("matmul")
    assert fm["gpu_capable"] is True and fm["size"] == 160
    jh = se.run_workload("hash", 64)
    assert "sha256_prefix" in jh["detail"] and "blocks" in jh["detail"]
    assert jh.get("source") != "plugin"
    jt = se.run_workload("textindex", 64)
    assert "terms" in jt["detail"] and "docs" in jt["detail"]
    dm = se.decide("matmul", 160)
    assert dm["backend"] in ("cpu", "gpu") and dm["features"]["size"] == 160
    assert se.status()["workloads"] == ["hash", "matmul", "textindex"]
    print("PASS: 内置负载 features/run/decide/status 行为不变")

    # 6. 顶层 run_workload 可分发到插件
    jr = se.run_workload("hash-throughput", 256)
    assert jr["source"] == "plugin" and jr["detail"]["iterations"] == 256
    print("PASS: run_workload 分发到插件执行")

    # 7. 非法清单各分支被拒，错误可读
    err = {e["id"]: e["error"] for e in disc["errors"] if e["id"]}
    for pid in ("missing-field", "bad-json", "traversal", "entry-missing",
                "bad-function", "bad-license", "bad-features", "Bad_ID"):
        assert pid in err, "缺少错误记录：%s（%s）" % (pid, err)
    assert "entry" in err["missing-field"]
    assert "JSON" in err["bad-json"]
    assert "路径穿越" in err["traversal"]
    assert "不存在" in err["entry-missing"]
    assert "函数名" in err["bad-function"]
    assert "license" in err["bad-license"]
    assert "gpu_capable" in err["bad-features"]
    assert "id 非法" in err["Bad_ID"]
    print("PASS: 缺字段/坏 JSON/路径穿越/entry 缺失/坏函数名/坏许可证/坏特征/坏 id 全部被拒")

    # 8. 插件执行异常如实上报，不伪装成功
    try:
        se.run_plugin("boom")
        raise AssertionError("boom 插件应抛出异常")
    except RuntimeError as exc:
        assert "boom 故意失败" in str(exc)
    try:
        se.run_plugin("no-such-plugin")
        raise AssertionError("不存在插件应抛出 ValueError")
    except ValueError:
        pass
    print("PASS: 插件异常与缺失插件如实报错")

    # 9. CLI：list / info / run / dirs / doctor --json
    def cli(*args):
        return subprocess.run([os.path.join(BIN, "augus-shift")] + list(args),
                              env=os.environ, capture_output=True, text=True)

    r = cli("plugin", "list", "--json")
    assert r.returncode == 0, r.stderr
    reg = json.loads(r.stdout)
    cids = [x["id"] for x in reg]
    assert "hash-throughput" in cids and "prime-count" in cids
    print("PASS: CLI plugin list --json")

    r = cli("plugin", "info", "hash-throughput", "--json")
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout)
    assert info["manifest"]["license"] == "GPL-2.0-or-later"
    print("PASS: CLI plugin info --json")

    r = cli("plugin", "run", "hash-throughput", "--size", "256", "--json")
    assert r.returncode == 0, r.stderr
    job = json.loads(r.stdout)
    assert job["source"] == "plugin" and job["detail"]["iterations"] == 256
    print("PASS: CLI plugin run --json 真实执行并记录")

    r = cli("plugin", "dirs", "--json")
    assert r.returncode == 0, r.stderr
    paths = json.loads(r.stdout)
    assert len(paths) == 3 and paths[0][0] == "user"
    print("PASS: CLI plugin dirs --json")

    r = cli("plugin", "doctor", "--json")
    assert r.returncode == 0, r.stderr
    doctor = json.loads(r.stdout)
    assert isinstance(doctor["errors"], list) and isinstance(doctor["shadowed"], list)
    assert any(s["id"] == "prime-count" for s in doctor["shadowed"])
    print("PASS: CLI plugin doctor --json 含错误与覆盖清单")

    r = cli("plugin", "run", "no-such-plugin")
    assert r.returncode != 0
    print("PASS: CLI 运行不存在插件返回非零")

    # 10. GUI stub 加载并展示插件
    sys.path.insert(0, STUB)
    loader = importlib.machinery.SourceFileLoader(
        "shift_gui_mod", os.path.join(BIN, "augus-shift-gui"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    gui = importlib.util.module_from_spec(spec)
    loader.exec_module(gui)
    win = gui.ShiftWindow()
    win.show_all()
    labels = [lab for _, _, lab in win._combo_entries]
    assert any("hash" in lab for lab in labels)
    assert any("prime-count" in lab for lab in labels)

    def collect_labels(box):
        out = []
        for child in box.get_children():
            if hasattr(child, "get_text"):
                txt = child.get_text()
                if txt:
                    out.append(txt)
            out += collect_labels(child)
        return out

    plugin_text = "\n".join(collect_labels(win.plugin_box))
    assert "hash-throughput" in plugin_text and "prime-count" in plugin_text
    assert "✖" not in plugin_text or "Bad_ID" in plugin_text
    for idx, (src, pid, _) in enumerate(win._combo_entries):
        if pid == "hash-throughput":
            win.combo.set_active(idx)
    win.on_run()
    assert "hash-throughput" in win.result.get_text(), win.result.get_text()
    print("PASS: GUI stub 加载、下拉含内置/插件、插件列表可见、可运行插件")

    print("\nALL SHIFT TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
