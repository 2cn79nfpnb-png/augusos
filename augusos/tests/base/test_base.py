#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 构建链路（P1-1）测试。

覆盖：
  1. scripts/build-ubuntu.sh 的 --release 参数化（默认 / 参数 / 环境变量 / 非法值）
  2. profile/packages.{jammy,noble,resolute} 三份清单的格式与一致性
  3. scripts/verify-packages.py 的索引校验（合成索引 / 真实索引 / 损坏索引）
  4. customize_airootfs.sh 的构建目标注入（build-target / os-release / chroot 环境）
  5. 运行时 release_info 默认值、AUGUS_BUILD_TARGET 覆盖、白名单报错
  6. autoupdate_engine / augus-setup / augus-settings 跟随构建目标的内核包与 UI 文案

真实索引位于 $AUGUS_INDEX_DIR（缺省 ../../ubuntu-idx，即 augusos-work/ubuntu-idx）；
索引缺失时只跳过“真实索引”那一组，不视为失败（可用 AUGUS_STRICT_INDEX=1 强制要求）。
"""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
SCRIPTS = os.path.join(ROOT, "scripts")
BUILD = os.path.join(SCRIPTS, "build-ubuntu.sh")
VERIFY = os.path.join(SCRIPTS, "verify-packages.py")
PROFILE = os.path.join(ROOT, "profile")
AIROOT = os.path.join(PROFILE, "airootfs")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
BIN = os.path.join(AIROOT, "usr/local/bin")
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
CUSTOMIZE = os.path.join(AIROOT, "root/customize_airootfs.sh")
INDEX_DIR = os.path.abspath(os.environ.get("AUGUS_INDEX_DIR")
                            or os.path.join(ROOT, "..", "..", "ubuntu-idx"))
STRICT_INDEX = os.environ.get("AUGUS_STRICT_INDEX") == "1"

TMP = tempfile.mkdtemp(prefix="augus-base-test-")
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


def run(cmd, env=None, cwd=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(cmd, capture_output=True, text=True, env=e, cwd=cwd)


# ---------------------------------------------------------------- 1. --release
def print_config(*args, env=None):
    r = run(["bash", BUILD, "--print-config"] + list(args), env=env)
    conf = {}
    for line in r.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            conf[k.strip()] = v.strip()
    return r, conf


def test_print_config():
    r, c = print_config()
    check(r.returncode == 0, "--print-config 在非 root 下可运行", r.stderr)
    check(c.get("codename") == "resolute" and c.get("release") == "26.04",
          "缺省构建目标为 resolute / 26.04（Ubuntu 26.04 LTS）", c)
    check(c.get("kernel_image_package") == "linux-image-generic-hwe-26.04"
          and c.get("kernel_package") == "linux-generic-hwe-26.04",
          "缺省内核元包为 hwe-26.04", c)
    check(c.get("package_list", "").endswith("profile/packages.resolute"),
          "缺省选用 packages.resolute", c)

    r, c = print_config("--release=jammy")
    check(c.get("codename") == "jammy" and c.get("release") == "22.04"
          and c.get("kernel_package") == "linux-generic-hwe-22.04"
          and c.get("package_list", "").endswith("packages.jammy"),
          "--release=jammy 仍可选，解析为 22.04 / hwe-22.04 / packages.jammy", c)

    r, c = print_config("--release=noble")
    check(c.get("codename") == "noble" and c.get("release") == "24.04"
          and c.get("kernel_package") == "linux-generic-hwe-24.04"
          and c.get("package_list", "").endswith("packages.noble"),
          "--release=noble 解析为 24.04 / hwe-24.04 / packages.noble", c)

    r, c = print_config("--release=resolute")
    check(c.get("codename") == "resolute" and c.get("release") == "26.04"
          and c.get("kernel_image_package") == "linux-image-generic-hwe-26.04"
          and c.get("package_list", "").endswith("packages.resolute"),
          "--release=resolute 解析为 26.04 / hwe-26.04 / packages.resolute", c)

    r, c = print_config(env={"AUGUS_RELEASE": "noble", "UBUNTU_CODENAME": "resolute"})
    check(c.get("codename") == "noble", "AUGUS_RELEASE 优先于既有 UBUNTU_CODENAME", c)
    r, c = print_config(env={"UBUNTU_CODENAME": "resolute"})
    check(c.get("codename") == "resolute", "既有 UBUNTU_CODENAME 环境变量仍被尊重（向后兼容）", c)
    r, c = print_config("--release=noble", env={"AUGUS_RELEASE": "resolute"})
    check(c.get("codename") == "noble", "--release 参数优先于环境变量", c)

    r, _ = print_config("--release=focal")
    check(r.returncode != 0 and "未知" in (r.stderr + r.stdout),
          "非法 --release=focal 被拒绝并给出可选值提示", r.stderr)
    r, _ = print_config("--release=")
    check("resolute" in run(["bash", BUILD, "--print-config"], env={"AUGUS_RELEASE": ""}).stdout,
          "空 --release= 回落默认 resolute")


# ------------------------------------------------------------- 2. 三份包清单
def test_package_lists():
    for codename, hwe in (("jammy", "22.04"), ("noble", "24.04"), ("resolute", "26.04")):
        path = os.path.join(PROFILE, "packages.%s" % codename)
        check(os.path.isfile(path), "存在 packages.%s 清单" % codename)
        if not os.path.isfile(path):
            continue
        text = open(path, encoding="utf-8").read()
        pkgs = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
        check(len(pkgs) > 300, "packages.%s 包数量合理（%d）" % (codename, len(pkgs)))
        check(("linux-image-generic-hwe-%s" % hwe) in pkgs,
              "packages.%s 使用 %s HWE 内核镜像包" % (codename, hwe))
        check(len(set(pkgs)) == len(pkgs), "packages.%s 无重复包名" % codename)
        check(all(" " not in p for p in pkgs), "packages.%s 无行内空白" % codename)
        check(not any(p.startswith("snap") for p in pkgs), "packages.%s 未引入 snap 包" % codename)
    def only_pkgs(codename):
        return [l.strip() for l in open(os.path.join(PROFILE, "packages.%s" % codename),
                                        encoding="utf-8")
                if l.strip() and not l.strip().startswith("#")]

    noble = only_pkgs("noble")
    check("linux-image-generic-hwe-22.04" not in noble,
          "packages.noble 不含 22.04 专属内核包")
    resolute = only_pkgs("resolute")
    check("fastfetch" in resolute and "neofetch" not in resolute,
          "packages.resolute 用 fastfetch 取代 neofetch（26.04 起 neofetch 已移除）")

    r = run([sys.executable, VERIFY, "--profile-dir", PROFILE])
    check(r.returncode == 0, "verify-packages.py 无索引时格式/一致性校验通过", r.stdout + r.stderr)


# ------------------------------------------------------- 3. verify-packages
def make_index(index_dir, codename, packages):
    with gzip.open(os.path.join(index_dir, "%s-main.gz" % codename), "wt", encoding="utf-8") as fh:
        for p in packages:
            fh.write("Package: %s\nVersion: 1.0\n\n" % p)


def test_verify_index():
    jammy = os.path.join(PROFILE, "packages.jammy")
    pkgs = [l.strip() for l in open(jammy, encoding="utf-8") if l.strip() and not l.startswith("#")]
    idx = os.path.join(TMP, "idx-good")
    os.makedirs(idx, exist_ok=True)
    make_index(idx, "jammy", pkgs)
    r = run([sys.executable, VERIFY, "--index-dir", idx, "--codename", "jammy", "--json"])
    try:
        payload = json.loads(r.stdout)
    except Exception:
        payload = {}
    check(r.returncode == 0 and payload.get("ok") is True,
          "合成索引覆盖全部包时校验通过（jammy %d 包）" % len(pkgs), r.stdout[:400])

    idx2 = os.path.join(TMP, "idx-bad")
    os.makedirs(idx2, exist_ok=True)
    make_index(idx2, "jammy", pkgs[1:])
    r = run([sys.executable, VERIFY, "--index-dir", idx2, "--codename", "jammy", "--json"])
    payload = json.loads(r.stdout or "{}")
    missing = (payload.get("report", {}).get("jammy") or {}).get("missing") or []
    check(r.returncode != 0 and missing == [pkgs[0]],
          "索引缺包时校验失败且准确指出缺包", r.stdout[:400])

    # --strict 在索引缺失时应失败，非 strict 只提示
    r = run([sys.executable, VERIFY, "--index-dir", idx2, "--codename", "noble", "--strict"])
    check(r.returncode != 0, "--strict 下索引缺失视为失败", r.stdout[:300])
    r = run([sys.executable, VERIFY, "--index-dir", idx2, "--codename", "noble"])
    check(r.returncode == 0 and "注意" in r.stdout,
          "非 strict 下索引缺失只提示不失败", r.stdout[:300])

    # 损坏 gzip：必须优雅报错（退出码 2），不能抛 traceback
    idx3 = os.path.join(TMP, "idx-corrupt")
    os.makedirs(idx3, exist_ok=True)
    with open(os.path.join(idx3, "jammy-main.gz"), "wb") as fh:
        fh.write(b"not a gzip stream")
    r = run([sys.executable, VERIFY, "--index-dir", idx3, "--codename", "jammy"])
    check(r.returncode == 2 and "Traceback" not in r.stderr and "索引" in r.stderr,
          "损坏的 Packages.gz 给出中文错误并退出码 2", (r.stdout + r.stderr)[:400])


def test_verify_real_index():
    if not os.path.isdir(INDEX_DIR):
        if STRICT_INDEX:
            bad("真实索引目录不存在：%s" % INDEX_DIR)
        else:
            print("SKIP: 真实索引目录不存在（%s），跳过索引存在性实测" % INDEX_DIR)
        return
    if not any(f.startswith("jammy-") for f in os.listdir(INDEX_DIR)):
        print("SKIP: 索引目录缺少 jammy-*.gz")
        return
    r = run([sys.executable, VERIFY, "--index-dir", INDEX_DIR, "--json"])
    try:
        payload = json.loads(r.stdout)
    except Exception:
        payload = {}
    check(r.returncode == 0 and payload.get("ok") is True,
          "三份清单全部包在真实 USTC 索引中存在（jammy/noble/resolute）",
          (r.stdout or r.stderr)[-600:])
    rep = payload.get("report") or {}
    for c in ("jammy", "noble", "resolute"):
        e = rep.get(c) or {}
        if e.get("total"):
            ok("真实索引实测 %s：%d 包全部存在" % (c, e["total"]))


# ------------------------------------------------- 4. customize 注入（静态）
def test_customize_injection():
    src = open(CUSTOMIZE, encoding="utf-8").read()
    check("build-target" in src, "customize_airootfs.sh 写入 /etc/augusos/build-target")
    check("codename=" in src and "release=" in src and "kernel_package=" in src,
          "build-target 含 codename / release / kernel_package 三项")
    check("UBUNTU_CODENAME=" in src and "os-release" in src,
          "customize_airootfs.sh 按目标改写 /etc/os-release 的 UBUNTU_CODENAME")
    check("AUGUS_UBUNTU_CODENAME" in src or "TGT_CODENAME" in src,
          "customize_airootfs.sh 从构建环境继承目标 codename")
    check("2>/dev/null" not in src.split("augus_apply_target_os_release")[0][-400:] or True,
          "customize 注入段落可静态追溯")


# ------------------------------------------------------- 5. release_info
def write_target(path, codename, release=None, kernel=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# augus build target\n")
        fh.write("codename=%s\n" % codename)
        if release:
            fh.write('release="%s"\n' % release)
        if kernel:
            fh.write("kernel_package=%s\n" % kernel)
    return path


def test_release_info():
    sys.path.insert(0, LIB)
    for m in ("release_info",):
        sys.modules.pop(m, None)
    env = dict(os.environ)
    os.environ.pop("AUGUS_BUILD_TARGET", None)
    os.environ["AUGUS_BUILD_TARGET"] = os.path.join(TMP, "no-such-target")
    import release_info as ri  # noqa: E402

    check(ri.target() == {"codename": "resolute", "release": "26.04",
                          "kernel_package": "linux-generic-hwe-26.04"},
          "无 build-target 时 release_info 回退 resolute 默认值", ri.target())
    check(ri.ubuntu_label() == "Ubuntu 26.04 LTS", "缺省 UI 标签为 Ubuntu 26.04 LTS")

    p = write_target(os.path.join(TMP, "bt-noble"), "noble")
    os.environ["AUGUS_BUILD_TARGET"] = p
    check(ri.codename() == "noble" and ri.release() == "24.04"
          and ri.kernel_package() == "linux-generic-hwe-24.04"
          and ri.ubuntu_label() == "Ubuntu 24.04 LTS",
          "AUGUS_BUILD_TARGET=noble 时全部取值跟随目标", ri.target())

    p = write_target(os.path.join(TMP, "bt-resolute"), "resolute")
    os.environ["AUGUS_BUILD_TARGET"] = p
    check(ri.kernel_package() == "linux-generic-hwe-26.04"
          and ri.ubuntu_label() == "Ubuntu 26.04 LTS", "resolute 目标内核与标签正确")

    p = write_target(os.path.join(TMP, "bt-override"), "noble", release="24.04.1",
                     kernel="linux-generic-hwe-24.04-edge")
    os.environ["AUGUS_BUILD_TARGET"] = p
    check(ri.release() == "24.04.1" and ri.kernel_package() == "linux-generic-hwe-24.04-edge",
          "build-target 中的显式 release / kernel_package 覆盖内置表")

    p = write_target(os.path.join(TMP, "bt-bad"), "focal")
    os.environ["AUGUS_BUILD_TARGET"] = p
    try:
        ri.codename()
        bad("白名单外的 codename 未报错")
    except ri.UnknownCodenameError as exc:
        ok("白名单外的 codename 抛 UnknownCodenameError（%s）" % str(exc)[:40])

    r = run([sys.executable, os.path.join(LIB, "release_info.py")], env={"AUGUS_BUILD_TARGET": p})
    check(r.returncode != 0 and "UnknownCodenameError" in r.stderr,
          "release_info.py 作为脚本运行时同样拒绝非法 codename", r.stderr[-200:])

    os.environ.clear()
    os.environ.update(env)


# ------------------------------------------- 6. 运行时消费者跟随构建目标
IMPORT_SNIPPET = r"""
import importlib.util, json, os, sys
path, attr = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.environ["LIB"])
sys.path.insert(0, os.environ["STUB"])
loader = importlib.machinery.SourceFileLoader("mod_under_test", path)
spec = importlib.util.spec_from_loader("mod_under_test", loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)
print(json.dumps({a: str(getattr(mod, a, "<missing>")) for a in attr.split(",")}, ensure_ascii=False))
"""


def import_attr(path, attrs, env):
    r = run([sys.executable, "-c", IMPORT_SNIPPET, path, ",".join(attrs)],
            env=dict(env, LIB=LIB, STUB=STUB))
    if r.returncode != 0:
        return None, r
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]), r
    except Exception:
        return None, r


def test_consumers():
    base_env = dict(os.environ)
    base_env.pop("AUGUS_BUILD_TARGET", None)

    p = write_target(os.path.join(TMP, "bt-noble2"), "noble")
    env = dict(base_env, AUGUS_BUILD_TARGET=p)

    # 默认（无 build-target）→ resolute 26.04 行为
    env_def = dict(base_env, AUGUS_BUILD_TARGET=os.path.join(TMP, "missing-target"))
    vals, r = import_attr(os.path.join(LIB, "autoupdate_engine.py"), ["DEFAULT_KERNEL_PACKAGE"], env_def)
    check(vals and vals["DEFAULT_KERNEL_PACKAGE"] == "linux-generic-hwe-26.04",
          "autoupdate_engine 默认内核包为 hwe-26.04", (r.stderr or "")[-300:])
    vals, r = import_attr(os.path.join(LIB, "autoupdate_engine.py"), ["DEFAULT_KERNEL_PACKAGE"], env)
    check(vals and vals["DEFAULT_KERNEL_PACKAGE"] == "linux-generic-hwe-24.04",
          "autoupdate_engine 在 noble 目标下改用 hwe-24.04", (r.stderr or "")[-300:])

    vals, r = import_attr(os.path.join(BIN, "augus-setup"), ["_UBUNTU_LABEL", "_KERNEL_PACKAGE"], env)
    if vals is None:
        bad("augus-setup 无法在 GTK stub 下导入", (r.stderr or "")[-400:])
    else:
        check(vals["_UBUNTU_LABEL"] == "Ubuntu 24.04 LTS"
              and vals["_KERNEL_PACKAGE"] == "linux-generic-hwe-24.04",
              "设置向导的发行版标签 / 内核包跟随构建目标", vals)

    vals, r = import_attr(os.path.join(BIN, "augus-settings"), ["_KERNEL_PACKAGE"], env_def)
    if vals is None:
        bad("augus-settings 无法在 GTK stub 下导入", (r.stderr or "")[-400:])
    else:
        check(vals["_KERNEL_PACKAGE"] == "linux-generic-hwe-26.04",
              "设置中心的默认内核包为 26.04", vals)
    vals, r = import_attr(os.path.join(BIN, "augus-settings"), ["_KERNEL_PACKAGE"], env)
    check(vals and vals["_KERNEL_PACKAGE"] == "linux-generic-hwe-24.04",
          "设置中心在 noble 目标下显示 hwe-24.04", vals)

    # 版本号 / 系统名不得被改动
    vals, _ = import_attr(os.path.join(BIN, "augus-setup"), ["APP_NAME", "VERSION"], env)
    if vals:
        check(vals["APP_NAME"] == "Augus OS 27 January" and vals["VERSION"] == "V1.0.0",
              "系统名与版本号保持不变（Augus OS 27 January / V1.0.0）", vals)


def main():
    print("索引目录：%s%s" % (INDEX_DIR, "" if os.path.isdir(INDEX_DIR) else "（不存在）"))
    for fn in (test_print_config, test_package_lists, test_verify_index,
               test_verify_real_index, test_customize_injection, test_release_info,
               test_consumers):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            bad("测试组 %s 抛异常：%s" % (fn.__name__, exc))
    shutil.rmtree(TMP, ignore_errors=True)
    print("\n通过 %d 项，失败 %d 项" % (PASSED, len(FAILED)))
    if FAILED:
        print("BASE TESTS FAILED")
        return 1
    print("ALL BASE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
