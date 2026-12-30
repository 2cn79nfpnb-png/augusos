#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus AutoUpdate（驱动/内核/用户态开机自动更新）全链路测试：引擎、CLI、systemd、GTK stub GUI。"""
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
STUB = os.path.normpath(os.path.join(HERE, "..", "gtk_stub"))
BIN = os.path.join(AIROOT, "usr/local/bin")
LIB = os.path.join(AIROOT, "usr/local/lib/augusos")
CONF = os.path.join(AIROOT, "etc/augusos/autoupdate.conf")
CLI = os.path.join(BIN, "augus-autoupdate")
GUI = os.path.join(BIN, "augus-autoupdate-gui")
sys.path.insert(0, LIB)
sys.path.insert(0, STUB)

TMP = tempfile.mkdtemp(prefix="augus-autoupdate-test-")
FAKE_APT_LOG = os.path.join(TMP, "apt.log")
FAKE_DRV_LOG = os.path.join(TMP, "drivers.log")
FAKE_SC_LOG = os.path.join(TMP, "systemctl.log")
CFG = os.path.join(TMP, "autoupdate.conf")
STATE = os.path.join(TMP, "state")
LOG = os.path.join(TMP, "autoupdate.log")
RUN = os.path.join(TMP, "run")
DRM = os.path.join(TMP, "drm")
CPUINFO = os.path.join(TMP, "cpuinfo")
BOOT = os.path.join(TMP, "boot")
CMDLINE = os.path.join(TMP, "cmdline")
REBOOT_MARKER = os.path.join(TMP, "reboot-required")
FAKE_APT = os.path.join(TMP, "fake-apt")
FAKE_DRV = os.path.join(TMP, "fake-ubuntu-drivers")
FAKE_SC = os.path.join(TMP, "fake-systemctl")


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


shutil.copyfile(CONF, CFG)
write(CMDLINE, "BOOT_IMAGE=/vmlinuz root=/dev/sda2 ro quiet\n")
write(CPUINFO, "processor\t: 0\nvendor_id\t: GenuineIntel\nmodel name\t: Intel(R) Core(TM) i9-14900HX\n")
write(FAKE_APT, """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_APT_LOG"
printf 'ENV:%s|%s\\n' "${DEBIAN_FRONTEND:-}" "${NEEDRESTART_MODE:-}" >> "$FAKE_APT_LOG"
echo "fake apt $*"
exit 0
""", 0o755)
write(FAKE_DRV, """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_DRV_LOG"
echo "fake ubuntu-drivers $*"
exit 0
""", 0o755)
write(FAKE_SC, """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_SC_LOG"
echo "enabled"
exit 0
""", 0o755)


def setup_gpu(vendor_hex):
    shutil.rmtree(DRM, ignore_errors=True)
    for i, v in enumerate(vendor_hex):
        write(os.path.join(DRM, "card%d" % i, "device", "vendor"), v + "\n")


setup_gpu(["0x10de", "0x8086"])


def clean_env():
    for k in list(os.environ):
        if k.startswith("AUGUS_"):
            os.environ.pop(k, None)


clean_env()
os.environ.update({
    "HOME": TMP,
    "PATH": BIN + ":/usr/local/bin:/usr/bin:/bin",
    "PYTHONPATH": STUB,
    "PYTHONUTF8": "1",
    "LC_ALL": "C.UTF-8",
    "AUGUS_AUTOUPDATE_CONFIG": CFG,
    "AUGUS_AUTOUPDATE_STATE_DIR": STATE,
    "AUGUS_AUTOUPDATE_LOG": LOG,
    "AUGUS_AUTOUPDATE_RUN_DIR": RUN,
    "AUGUS_AUTOUPDATE_DRM_DIR": DRM,
    "AUGUS_AUTOUPDATE_CPUINFO": CPUINFO,
    "AUGUS_AUTOUPDATE_BOOT_DIR": BOOT,
    "AUGUS_AUTOUPDATE_UNAME": "6.8.0-40-generic",
    "AUGUS_AUTOUPDATE_BOOT_ID": "boot-1",
    "AUGUS_AUTOUPDATE_CMDLINE": CMDLINE,
    "AUGUS_AUTOUPDATE_REBOOT_REQUIRED": REBOOT_MARKER,
    "AUGUS_AUTOUPDATE_APT_BIN": FAKE_APT,
    "AUGUS_AUTOUPDATE_UBUNTU_DRIVERS_BIN": FAKE_DRV,
    "AUGUS_AUTOUPDATE_SYSTEMCTL_BIN": FAKE_SC,
    "AUGUS_AUTOUPDATE_ALLOW_NONROOT": "1",
    "AUGUS_AUTOUPDATE_SKIP_NETWORK_CHECK": "1",
    "FAKE_APT_LOG": FAKE_APT_LOG,
    "FAKE_DRV_LOG": FAKE_DRV_LOG,
    "FAKE_SC_LOG": FAKE_SC_LOG,
})

import autoupdate_engine as au  # noqa: E402


def load_mod(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def read_lines(path):
    try:
        return [x.rstrip("\n") for x in open(path, encoding="utf-8")]
    except OSError:
        return []


def reset_logs():
    for p in (FAKE_APT_LOG, FAKE_DRV_LOG, FAKE_SC_LOG):
        if os.path.exists(p):
            os.unlink(p)


def cli(*args, env=None, timeout=60):
    e = os.environ.copy()
    if env:
        e.update(env)
    cp = subprocess.run([sys.executable, CLI] + list(args), env=e, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, errors="replace", timeout=timeout)
    return cp.returncode, cp.stdout, cp.stderr


try:
    # ---------- 1. 配置文件与校验 ----------
    cfg0 = au.read_config()
    for k, (_t, v) in au.CONFIG_SPEC.items():
        assert cfg0[k] == v, (k, cfg0[k], v)
    with open(CFG, encoding="utf-8") as f:
        assert "# enabled=true" in f.read()
    au.set_config("enabled", "false")
    assert au.read_config()["enabled"] is False
    assert any("enabled=false" in ln for ln in open(CFG, encoding="utf-8"))
    assert any(ln.startswith("# enabled=true") for ln in open(CFG, encoding="utf-8"))
    au.set_config("enabled", True)
    au.set_config("kernel_package", "linux-generic-hwe-22.04")
    for bad in (("enabled", "maybe"), ("kernel_package", "linux; rm -rf /")):
        try:
            au.set_config(*bad)
            raise AssertionError("应拒绝非法配置 %r" % (bad,))
        except ValueError:
            pass
    try:
        au.set_config("nope", "1")
        raise AssertionError("应拒绝未知配置项")
    except KeyError:
        pass
    assert au.network_available({"check_network": False})[0] is True
    # 日志轮转：超过 2 MiB 时截到约 1 MiB 并保留最新行
    with open(LOG, "w", encoding="utf-8") as f:
        for i in range(30000):
            f.write("old-line-%05d %s\n" % (i, "x" * 80))
    au.append_log("最新一行应保留")
    assert os.path.getsize(LOG) <= 2 * 1024 * 1024 and au.log_tail(1)[-1].endswith("最新一行应保留"), au.log_tail(1)
    os.unlink(LOG)
    print("PASS: 配置默认值 / 读写保留注释 / 非法布尔与包名校验 / 网络检查关闭 / 日志轮转")

    # ---------- 2. CPU / GPU 检测与驱动计划 ----------
    cpu = au.cpu_info()
    assert cpu["vendor"] == "intel" and cpu["microcode_package"] == "intel-microcode", cpu
    write(CPUINFO, "vendor_id\t: AuthenticAMD\nmodel name\t: AMD Ryzen 9\n")
    cpu = au.cpu_info()
    assert cpu["vendor"] == "amd" and cpu["microcode_package"] == "amd64-microcode", cpu
    write(CPUINFO, "vendor_id\t: GenuineIntel\nmodel name\t: Intel(R) Core(TM) i9-14900HX\n")
    gpus = au.gpu_info()
    assert [g["vendor"] for g in gpus] == ["nvidia", "intel"], gpus
    dp = au.driver_plan()
    assert dp["packages"][:4] == ["intel-microcode", "linux-firmware", "mesa-vulkan-drivers", "libgl1-mesa-dri"], dp["packages"]
    assert "ubuntu-drivers-common" in dp["packages"] and dp["packages"].count("intel-microcode") == 1
    assert len(dp["actions"]) == 1 and dp["actions"][0]["cmd"] == [FAKE_DRV, "autoinstall"], dp["actions"]
    setup_gpu(["0x10de"])
    dp2 = au.driver_plan()
    assert "mesa-vulkan-drivers" not in dp2["packages"] and "ubuntu-drivers-common" in dp2["packages"], dp2["packages"]
    setup_gpu(["0x1002"])
    dp3 = au.driver_plan()
    assert "mesa-vulkan-drivers" in dp3["packages"] and not dp3["actions"], dp3
    write(CPUINFO, "vendor_id\t: UnknownVendor\n")
    unknown_dp = au.driver_plan()
    assert au.cpu_info()["vendor"] == "unknown" and "intel-microcode" not in unknown_dp["packages"] and "amd64-microcode" not in unknown_dp["packages"]
    assert unknown_dp["packages"][0] == "linux-firmware" and any("未识别 CPU" in n for n in unknown_dp["notes"])
    write(CPUINFO, "vendor_id\t: GenuineIntel\nmodel name\t: Intel(R) Core(TM) i9-14900HX\n")
    setup_gpu(["0x10de", "0x8086"])
    print("PASS: Intel/AMD/未知 CPU、NVIDIA/AMD/Intel GPU 检测与驱动计划")

    # ---------- 3. dry-run / 计划 / check 不调用 apt ----------
    reset_logs()
    r = au.run_update(dry_run=True)
    assert r["ok"] and r["status"] == "dry_run", r
    assert r["plan"]["categories"] == {"drivers": True, "kernel": True, "userspace": True}
    assert read_lines(FAKE_APT_LOG) == [] and read_lines(FAKE_DRV_LOG) == [], "dry-run 不应调用 apt/ubuntu-drivers"
    r = au.run_update(dry_run=True, only="kernel")
    assert r["status"] == "dry_run" and r["plan"]["categories"] == {"drivers": False, "kernel": True, "userspace": False}
    assert r["plan"]["drivers"]["packages"] == []
    try:
        au.run_update(dry_run=True, only="bogus")
        raise AssertionError("应拒绝未知类别")
    except Exception:
        pass
    r = au.run_update(dry_run=True, only="bogus")
    assert r["status"] == "failed" and r["ok"] is False
    print("PASS: dry-run 计划、--only 分类与未知类别拒绝；不调用 apt")

    # ---------- 4. 真实（fake apt）执行：驱动 + NVIDIA 动作 + 内核 + 用户态 ----------
    reset_logs()
    r = au.run_update()
    assert r["ok"] and r["status"] == "success", r
    names = [s["name"] for s in r["steps"]]
    assert names == ["apt-update", "userspace-full-upgrade", "drivers-packages", "nvidia-ubuntu-drivers", "kernel-package"], names
    apt = read_lines(FAKE_APT_LOG)
    assert apt and apt[0].endswith("update") and "Dpkg::Options::=--force-confold" in apt[0]
    assert "ENV:noninteractive|l" in apt, apt
    def apt_call(sub):
        return [ln for ln in apt if not ln.startswith("ENV:") and sub in ln]
    assert len(apt_call("full-upgrade")) == 1 and "Always-Include-Phased-Updates=true" in apt_call("full-upgrade")[0]
    drv_call = apt_call("--no-install-recommends")[0]
    for pkg in ("intel-microcode", "linux-firmware", "mesa-vulkan-drivers", "libgl1-mesa-dri", "libegl-mesa0", "libglx-mesa0", "ubuntu-drivers-common"):
        assert pkg in drv_call, (pkg, drv_call)
    assert apt_call("install -y linux-generic-hwe-22.04") or any("linux-generic-hwe-22.04" in x and "install" in x for x in apt)
    assert read_lines(FAKE_DRV_LOG) == ["autoinstall"]
    st = au.status()
    assert st["last_run"]["status"] == "success" and st["last_run"]["scope"] == "manual" and st["history_count"] == 1
    assert st["reboot_required"] is False
    assert len(au.log_tail(50)) > 0 and "结束" in au.log_tail(50)[-1]
    print("PASS: 完整更新（apt update → full-upgrade → 驱动包 → NVIDIA autoinstall → 内核）与环境变量")

    # ---------- 5. phased_updates=false 与仅分类 ----------
    au.set_config("phased_updates", "false")
    reset_logs()
    r = au.run_update(only="userspace")
    assert r["ok"] and r["status"] == "success" and [s["name"] for s in r["steps"]] == ["apt-update", "userspace-full-upgrade"], r
    apt = read_lines(FAKE_APT_LOG)
    assert apt and all("Always-Include-Phased-Updates=true" not in ln for ln in apt), apt
    au.set_config("phased_updates", "true")
    reset_logs()
    r = au.run_update(only="kernel")
    assert [s["name"] for s in r["steps"]] == ["apt-update", "kernel-package"], r
    r = au.run_update(only="drivers")
    assert [s["name"] for s in r["steps"]] == ["apt-update", "drivers-packages", "nvidia-ubuntu-drivers"], r
    print("PASS: phased_updates 开关、仅用户态 / 仅内核 / 仅驱动")

    # ---------- 6. 重启检测 ----------
    write(os.path.join(BOOT, "vmlinuz-6.8.0-50-generic"), "fake-kernel\n")
    req, reason = au.reboot_required_info()
    assert req and "6.8.0-50-generic" in reason and "6.8.0-40-generic" in reason, (req, reason)
    assert au.status()["reboot_required"] is True
    os.unlink(os.path.join(BOOT, "vmlinuz-6.8.0-50-generic"))
    write(REBOOT_MARKER, "*** System restart required ***\n")
    req, reason = au.reboot_required_info()
    assert req and "系统标记" in reason, (req, reason)
    os.unlink(REBOOT_MARKER)
    assert au.reboot_required_info() == (False, "")
    print("PASS: 重启检测（新内核对比 + /var/run/reboot-required 标记）")

    # ---------- 7. 开机语义：静音/禁用/已跑/离线/Live/锁/无事可做 ----------
    # 7a disabled
    au.set_config("enabled", "false")
    os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-disabled"
    reset_logs()
    r = au.run_update(boot=True)
    assert r["status"] == "skipped_disabled" and r["ok"] and not read_lines(FAKE_APT_LOG), r
    # manual dry-run still works
    assert au.run_update(dry_run=True)["status"] == "dry_run"
    # 7b live
    au.set_config("enabled", "true")
    write(CMDLINE, "BOOT_IMAGE=/vmlinuz boot=casper root=/dev/sda1 ro\n")
    os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-live"
    r = au.run_update(boot=True)
    assert r["status"] == "skipped_live" and not read_lines(FAKE_APT_LOG), r
    write(CMDLINE, "BOOT_IMAGE=/vmlinuz root=/dev/sda2 ro quiet\n")
    # 7c boot success + already ran
    reset_logs()
    r = au.run_update(boot=True)
    assert r["ok"] and r["status"] == "success" and r["scope"] == "boot", r
    n = len(read_lines(FAKE_APT_LOG))
    assert n >= 3
    r = au.run_update(boot=True)
    assert r["status"] == "skipped_already_ran" and len(read_lines(FAKE_APT_LOG)) == n, r
    assert au.status()["last_run"]["boot_id"] == "boot-live" and au.status()["last_run"]["scope"] == "boot"
    # 7d offline on a new boot id
    os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-offline"
    os.environ["AUGUS_AUTOUPDATE_FORCE_OFFLINE"] = "1"
    r = au.run_update(boot=True)
    assert r["status"] == "skipped_offline" and len(read_lines(FAKE_APT_LOG)) == n, r
    st = au.status()["last_run"]
    assert st["status"] == "skipped_offline" and st["boot_id"] == "boot-offline", st
    os.environ.pop("AUGUS_AUTOUPDATE_FORCE_OFFLINE")
    # 7e lock on a new boot id
    os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-lock"
    os.makedirs(RUN, exist_ok=True)
    lock_fd = os.open(os.path.join(RUN, "autoupdate.lock"), os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        r = au.run_update(boot=True)
        assert r["status"] == "skipped_locked" and r["ok"] and len(read_lines(FAKE_APT_LOG)) == n, r
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN); os.close(lock_fd)
    # 7f all categories off
    os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-none"
    for k in ("drivers", "kernel", "userspace"):
        au.set_config(k, "false")
    r = au.run_update(boot=True)
    assert r["status"] == "nothing_to_do" and r["ok"], r
    r = au.run_update(dry_run=True)
    assert r["status"] == "nothing_to_do", r
    for k in ("drivers", "kernel", "userspace"):
        au.set_config(k, "true")
    print("PASS: 开机语义——禁用 / Live 跳过 / 已跑跳过 / 离线跳过并记录 / 文件锁 / 全关无事可做")

    # ---------- 8. CLI ----------
    rc, out, err = cli("status", "--json")
    assert rc == 0, err
    s = json.loads(out)
    assert s["ok"] and s["version"] == "V1.0.0" and s["app"] == "Augus 自动更新" and s["timer"]["state"] == "enabled"
    assert s["detected"]["cpu"]["microcode_package"] == "intel-microcode"
    assert "NVIDIA" in out and "Intel" in out
    rc, out, err = cli("status")
    assert rc == 0 and "Augus 自动更新" in out and "总开关" in out and "开机定时器" in out and "上次运行" in out
    rc, out, err = cli("disable")
    assert rc == 0 and "已关闭" in out and au.read_config()["enabled"] is False
    rc, out, err = cli("enable")
    assert rc == 0 and "已开启" in out and au.read_config()["enabled"] is True
    rc, out, err = cli("set", "kernel_package", "linux-generic-hwe-22.04")
    assert rc == 0 and "linux-generic-hwe-22.04" in out
    rc, out, err = cli("set", "kernel_package", "bad;rm")
    assert rc == 1 and "设置失败" in err
    rc, out, err = cli("set", "bogus", "1")
    assert rc == 1 and "设置失败" in err
    rc, out, err = cli("config", "path")
    assert rc == 0 and out.strip() == CFG
    rc, out, err = cli("config")
    assert rc == 0 and json.loads(out)["config"]["kernel_package"] == "linux-generic-hwe-22.04"
    reset_logs()
    rc, out, err = cli("check", "--json")
    j = json.loads(out)
    assert rc == 0 and j["status"] == "dry_run" and j["plan"]["kernel"]["package"] == "linux-generic-hwe-22.04"
    assert read_lines(FAKE_APT_LOG) == []
    rc, out, err = cli("check")
    assert rc == 0 and "仅检查" in out and "内核包" in out and "驱动/固件包" in out and "NVIDIA" in out
    rc, out, err = cli("run", "--only", "kernel", "--json")
    j = json.loads(out)
    assert rc == 0 and j["status"] == "success" and [x["name"] for x in j["steps"]] == ["apt-update", "kernel-package"], j
    assert len(read_lines(FAKE_APT_LOG)) >= 2
    rc, out, err = cli("run", "--dry-run", "--json")
    assert rc == 0 and json.loads(out)["status"] == "dry_run"
    rc, out, err = cli("log", "-n", "3")
    assert rc == 0 and len(out.strip().splitlines()) <= 3 and "==" in out
    rc, out, err = cli("version")
    assert rc == 0 and "V1.0.0" in out and "Augus OS 27 January" in out
    rc, out, err = cli("help")
    assert rc == 0 and "boot-run" in out and "enabled" in out and "kernel_package" in out
    rc, out, err = cli("bogus")
    assert rc == 2 and "未知子命令" in err
    # boot-run CLI on a fresh boot id (fake apt); then repeats skipped_already_ran exit 0
    reset_logs(); os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-cli"
    rc, out, err = cli("boot-run", "--json")
    j = json.loads(out)
    assert rc == 0 and j["status"] == "success", (rc, out, err)
    n_apt_cli = len(read_lines(FAKE_APT_LOG))
    assert n_apt_cli >= 8
    rc, out, err = cli("boot-run", "--json")
    j = json.loads(out)
    assert rc == 0 and j["status"] == "skipped_already_ran" and len(read_lines(FAKE_APT_LOG)) == n_apt_cli, (rc, out)
    # 非 root 提权提示（allow_nonroot 关闭 + NO_PKEXEC）
    e = {"AUGUS_AUTOUPDATE_ALLOW_NONROOT": "0", "AUGUS_AUTOUPDATE_NO_PKEXEC": "1"}
    rc, out, err = cli("set", "enabled", "false", env=e)
    assert rc == 1 and "需要管理员权限" in err, (rc, out, err)
    rc, out, err = cli("run", env=e)
    assert rc == 1 and "需要管理员权限" in err, (rc, out, err)
    rc, out, err = cli("check", env=e)
    assert rc == 0 and "仅检查" in out, (rc, out, err)
    print("PASS: CLI status/enable/disable/set/config/check/run/boot-run/log/version/help/错误处理/提权提示")

    # ---------- 9. systemd 单元、安装脚本与权限 ----------
    svc = open(os.path.join(AIROOT, "etc/systemd/system/augus-autoupdate.service"), encoding="utf-8").read()
    tmr = open(os.path.join(AIROOT, "etc/systemd/system/augus-autoupdate.timer"), encoding="utf-8").read()
    cus = open(os.path.join(AIROOT, "root/customize_airootfs.sh"), encoding="utf-8").read()
    assert "Type=oneshot" in svc and "ExecStart=/usr/local/bin/augus-autoupdate boot-run" in svc
    assert "After=network-online.target" in svc and "Wants=network-online.target" in svc and "Nice=10" in svc
    assert "ConditionPathExists=/etc/augusos/autoupdate.conf" not in svc
    assert "OnBootSec=2min" in tmr and "Unit=augus-autoupdate.service" in tmr and "WantedBy=timers.target" in tmr
    assert "enable_timer augus-autoupdate.timer" in cus and "timers.target.wants" in cus
    for p in (CLI, GUI, os.path.join(LIB, "autoupdate_engine.py"), os.path.join(AIROOT, "etc/augusos/autoupdate.conf")):
        assert os.path.exists(p), p
    for p in (CLI, GUI):
        assert os.access(p, os.X_OK), p
    subprocess.run(["bash", "-n", os.path.join(AIROOT, "root/customize_airootfs.sh")], check=True)
    print("PASS: systemd service/timer 静态内容、customize 启用定时器、脚本可执行")

    # ---------- 10. GTK stub 控制中心 ----------
    reset_logs()
    shutil.rmtree(STATE, ignore_errors=True)
    os.environ["AUGUS_AUTOUPDATE_BOOT_ID"] = "boot-gui"
    au.set_config("enabled", "true")
    for k in ("drivers", "kernel", "userspace"):
        au.set_config(k, "true")
    gm = load_mod("augus_autoupdate_gui_mod", GUI)
    win = gm.AutoUpdateWindow(); win.show_all()
    assert win.get_title() == "🔄 Augus 自动更新"
    assert "已开启" in win.lbl_master.get_text()
    assert "● 已开启" in win.lbl_chip.get_text() and not win.lbl_chip.get_style_context().has_class("off")
    for k in ("drivers", "kernel", "userspace"):
        assert "开" in win.cat_buttons[k].get_label()
    assert "Intel(R) Core(TM) i9-14900HX" in win.lbl_detected.get_text() and "NVIDIA" in win.lbl_detected.get_text()
    assert "enabled" in win.lbl_timer.get_text() and CFG in win.lbl_timer.get_text()
    assert "尚无记录" in win.lbl_last.get_text()
    # 切换分类开关（真实写回配置并刷新）
    win.on_toggle("kernel")
    assert au.read_config()["kernel"] is False and "关" in win.cat_buttons["kernel"].get_label()
    win.on_toggle("kernel")
    assert au.read_config()["kernel"] is True and "开" in win.cat_buttons["kernel"].get_label()
    # 总开关
    win.on_set("enabled", False)
    assert au.read_config()["enabled"] is False and "已关闭" in win.lbl_master.get_text()
    assert win.lbl_chip.get_style_context().has_class("off") and "已关闭" in win.last_msg
    win.on_set("enabled", True)
    assert au.read_config()["enabled"] is True and "已开启" in win.lbl_master.get_text()
    # 仅检查
    win.on_check()
    assert "仅检查（不会修改系统）" in win.last_msg and "内核 linux-generic-hwe-22.04" in win.last_msg and "驱动包" in win.last_msg, win.last_msg
    assert "NVIDIA: ubuntu-drivers autoinstall" in win.last_msg
    assert read_lines(FAKE_APT_LOG) == []
    # 立即更新（模拟装入了新内核 → 提示需要重启）
    write(os.path.join(BOOT, "vmlinuz-6.8.0-50-generic"), "fake-kernel\n")
    win.on_run()
    assert "更新完成" in win.last_msg and "需要重启" in win.last_msg, win.last_msg
    assert "上次运行" in win.lbl_last.get_text() and "success" in win.lbl_last.get_text() and "需要重启" in win.lbl_last.get_text()
    assert len(read_lines(FAKE_APT_LOG)) >= 4
    os.unlink(os.path.join(BOOT, "vmlinuz-6.8.0-50-generic"))
    # 日志与清除提示
    win.on_log()
    assert "最近日志" in win.last_msg and win.lbl_log.get_text().strip() and "暂无日志" not in win.lbl_log.get_text()
    win.set_msg("出错了", error=True)
    assert win.last_msg == "出错了" and "❌ 出错了" in win.lbl_msg.get_text()
    win.set_msg("")
    assert win.last_msg == "" and win.lbl_msg.get_text() == ""
    print("PASS: GTK stub 控制中心——刷新/分类开关/总开关/仅检查/立即更新/日志/错误提示")

    # ---------- 11. 跨入口注册（augus 命令中心、系统应用文本） ----------
    augus = open(os.path.join(BIN, "augus"), encoding="utf-8").read()
    assert "cmd_autoupdate" in augus and "autoupdate|auto-update|auto_update|自动更新" in augus and "augus-autoupdate-gui" in augus
    hub = open(os.path.join(BIN, "augus-hub"), encoding="utf-8").read()
    welcome = open(os.path.join(BIN, "augusos-welcome"), encoding="utf-8").read()
    spotlight = open(os.path.join(BIN, "augus-spotlight"), encoding="utf-8").read()
    setup = open(os.path.join(BIN, "augus-setup"), encoding="utf-8").read()
    settings = open(os.path.join(BIN, "augus-settings"), encoding="utf-8").read()
    island = open(os.path.join(BIN, "augus-island"), encoding="utf-8").read()
    for name, text in (("hub", hub), ("welcome", welcome), ("spotlight", spotlight), ("setup", setup), ("settings", settings), ("island", island)):
        assert "autoupdate" in text or "自动更新" in text, name
    assert "augus-autoupdate-gui" in hub and "augus-autoupdate-gui" in welcome and "augus-autoupdate-gui" in spotlight and "augus-autoupdate-gui" in island
    assert "自动更新 · CPU/GPU 驱动" in settings and "on_autoupdate" in settings and "augus-autoupdate" in settings
    print("PASS: augus 命令中心 / Hub / Welcome / Spotlight / Setup / Settings / Island 注册")

    print("\nALL AUTOUPDATE TESTS PASSED")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
