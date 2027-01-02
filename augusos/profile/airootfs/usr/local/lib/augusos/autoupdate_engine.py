#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus AutoUpdate 引擎（V1.0.0）。

功能：
  · 开机后（systemd timer，默认 2 分钟）自动检查并安装 CPU / GPU 驱动与固件；
  · 可单独开关：CPU/GPU 驱动、内核版本、用户态软件包（full-upgrade）；
  · 配置保存在 /etc/augusos/autoupdate.conf（root 可写，普通用户可通过
    augus-autoupdate / Settings 经 pkexec 修改）；
  · 默认不自动重启；内核/驱动更新后记录 reboot_required；
  · Live ISO 默认跳过（skip_live=true），安装到硬盘后的系统才会自动更新。

诚实边界：
  · 只使用系统已配置的 Ubuntu 软件源，不替换源、不跨发行版升级（不做
    do-release-upgrade），不安装第三方闭源源中没有的驱动；
  · NVIDIA 专有驱动通过 Ubuntu 官方 ubuntu-drivers 选择，AMD/Intel 更新 Mesa /
    Vulkan / linux-firmware；CPU 微码使用 intel-microcode / amd64-microcode；
  · 只读 dry-run 可非 root 执行；实际 apt 操作必须 root（CLI 通过 pkexec/sudo）。
"""
from __future__ import annotations

import contextlib
import datetime
import errno
import fcntl
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile

AUGUS_VERSION = "V1.0.0"
APP_NAME = "Augus 自动更新"
DEFAULT_CONFIG_PATH = "/etc/augusos/autoupdate.conf"
DEFAULT_STATE_DIR = "/var/lib/augusos/autoupdate"
DEFAULT_LOG_PATH = "/var/log/augusos/autoupdate.log"
DEFAULT_RUN_DIR = "/run/augusos"

try:
    import release_info as _release_info
    DEFAULT_KERNEL_PACKAGE = _release_info.kernel_package()
except Exception:  # noqa: BLE001 —— 无 build-target / 库缺失时回退 resolute（26.04 LTS）默认
    DEFAULT_KERNEL_PACKAGE = "linux-generic-hwe-26.04"

# key -> (type, default)
CONFIG_SPEC = {
    "enabled": ("bool", True),
    "drivers": ("bool", True),
    "kernel": ("bool", True),
    "userspace": ("bool", True),
    "phased_updates": ("bool", True),
    "check_network": ("bool", True),
    "skip_live": ("bool", True),
    "kernel_package": ("str", DEFAULT_KERNEL_PACKAGE),
}

DEFAULT_CONFIG_TEXT = """# Augus OS 27 January —— Augus AutoUpdate 自动更新策略（用户可编辑）
# 修改后立即生效；下次开机按新配置执行。图形入口：augus-autoupdate-gui / ⚙️ Augus 设置。
# enabled=true：开机后自动检查更新；设为 false 可完全关闭开机自动更新（仍可手动运行）。
enabled=true
# drivers=true：自动更新 CPU 微码、GPU 驱动（NVIDIA 走 ubuntu-drivers，AMD/Intel 走 Mesa/Vulkan）与 linux-firmware。
drivers=true
# kernel=true：自动更新内核（缺省 linux-generic-hwe-26.04；构建时按目标发行版注入对应 HWE 元包），更新后需要重启生效。
kernel=true
# userspace=true：自动执行 Ubuntu 用户态软件包升级（apt-get full-upgrade）。
userspace=true
# phased_updates=true：不等待 Ubuntu 分阶段发布（phased updates）的节流，直接拿仓库中可用更新。
phased_updates=true
# check_network=true：执行前先检查网络，离线则跳过本轮并记录，不报错轰炸开机。
check_network=true
# skip_live=true：Live ISO / casper 启动时跳过自动更新，只对安装到硬盘的系统自动更新。
skip_live=true
# 内核元包（缺省 Ubuntu 26.04 HWE；构建 customize 阶段按 --release 目标改写为对应 HWE 元包）。
kernel_package=linux-generic-hwe-26.04
"""

# 常用环境变量钩子（隔离测试 / 无 systemd 环境）
#   AUGUS_AUTOUPDATE_CONFIG / _STATE_DIR / _LOG / _RUN_DIR
#   AUGUS_AUTOUPDATE_APT_BIN / _UBUNTU_DRIVERS_BIN / _SYSTEMCTL_BIN
#   AUGUS_AUTOUPDATE_DRM_DIR / _CPUINFO / _OS_RELEASE / _BOOT_DIR / _UNAME
#   AUGUS_AUTOUPDATE_BOOT_ID / _CMDLINE / _REBOOT_REQUIRED
#   AUGUS_AUTOUPDATE_ALLOW_NONROOT=1（仅测试）/ _SKIP_NETWORK_CHECK=1 / _FORCE_OFFLINE=1


def config_path():
    return os.environ.get("AUGUS_AUTOUPDATE_CONFIG") or DEFAULT_CONFIG_PATH


def state_dir():
    return os.environ.get("AUGUS_AUTOUPDATE_STATE_DIR") or DEFAULT_STATE_DIR


def state_path():
    return os.path.join(state_dir(), "state.json")


def log_path():
    return os.environ.get("AUGUS_AUTOUPDATE_LOG") or DEFAULT_LOG_PATH


def run_dir():
    return os.environ.get("AUGUS_AUTOUPDATE_RUN_DIR") or DEFAULT_RUN_DIR


def _allow_nonroot():
    return os.environ.get("AUGUS_AUTOUPDATE_ALLOW_NONROOT") == "1"


def _can_write_config():
    return os.geteuid() == 0 or _allow_nonroot()


def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_bool(text, default=False):
    if isinstance(text, bool):
        return text
    s = str(text).strip().lower()
    if s in ("1", "true", "yes", "on", "enable", "enabled"):
        return True
    if s in ("0", "false", "no", "off", "disable", "disabled"):
        return False
    return default


def _coerce(key, value):
    typ, _default = CONFIG_SPEC[key]
    if typ == "bool":
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
        raise ValueError("布尔配置 %s 只接受 true/false（收到 %r）" % (key, value))
    s = str(value).strip()
    if key == "kernel_package":
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9+._-]*$", s):
            raise ValueError("kernel_package 不是合法的 Ubuntu 包名：%r" % value)
    return s


def default_config():
    return {k: default for k, (_typ, default) in CONFIG_SPEC.items()}


def read_config(path=None):
    path = path or config_path()
    cfg = default_config()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                if k in CONFIG_SPEC:
                    cfg[k] = _coerce(k, v.split("#", 1)[0].strip() if CONFIG_SPEC[k][0] == "bool" else v.strip())
    except OSError:
        pass
    return cfg


def write_config(cfg, path=None):
    path = path or config_path()
    if not _can_write_config():
        raise PermissionError("需要管理员权限写入 %s（请用 sudo 或通过 GUI/Settings 授权）" % path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    lines = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    seen = set()
    out = []
    for line in lines:
        m = re.match(r"^(\s*)([A-Za-z0-9_]+)(\s*)=(.*)$", line)
        if m and m.group(2) in cfg:
            k = m.group(2)
            val = ("true" if cfg[k] else "false") if CONFIG_SPEC[k][0] == "bool" else str(cfg[k])
            out.append("%s%s=%s" % (m.group(1), k, val))
            seen.add(k)
        else:
            out.append(line)
    for k in CONFIG_SPEC:
        if k not in seen:
            val = ("true" if cfg[k] else "false") if CONFIG_SPEC[k][0] == "bool" else str(cfg[k])
            out.append("%s=%s" % (k, val))
    fd, tmp = tempfile.mkstemp(prefix=".autoupdate-conf-", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def set_config(key, value, path=None):
    if key not in CONFIG_SPEC:
        raise KeyError("未知配置项：%s（可用：%s）" % (key, "、".join(CONFIG_SPEC)))
    path = path or config_path()
    cfg = read_config(path)
    cfg[key] = _coerce(key, value)
    write_config(cfg, path)
    return cfg


def current_boot_id():
    v = os.environ.get("AUGUS_AUTOUPDATE_BOOT_ID")
    if v is not None:
        return v.strip()
    try:
        return open("/proc/sys/kernel/random/boot_id", encoding="utf-8").read().strip()
    except OSError:
        return ""


def _which(name, env_key=None):
    if env_key and os.environ.get(env_key):
        return os.environ[env_key]
    return shutil.which(name) or ("/usr/bin/" + name if os.path.exists("/usr/bin/" + name) else name)


def apt_bin():
    return _which("apt-get", "AUGUS_AUTOUPDATE_APT_BIN")


def ubuntu_drivers_bin():
    return _which("ubuntu-drivers", "AUGUS_AUTOUPDATE_UBUNTU_DRIVERS_BIN")


def systemctl_bin():
    return _which("systemctl", "AUGUS_AUTOUPDATE_SYSTEMCTL_BIN")


def is_live_environment():
    cmdline_path = os.environ.get("AUGUS_AUTOUPDATE_CMDLINE") or "/proc/cmdline"
    try:
        cmd = open(cmdline_path, encoding="utf-8").read()
    except OSError:
        cmd = ""
    if re.search(r"\b(boot=casper|casper)\b", cmd):
        return True
    # 注意：普通安装版 Ubuntu 也可能有空的 /cdrom 挂载点目录，不能仅凭它判定 Live。
    for p in ("/run/live/medium", "/run/casper", "/cdrom/.disk/info", "/cdrom/casper"):
        if os.path.exists(p):
            return True
    return False


def cpu_info():
    path = os.environ.get("AUGUS_AUTOUPDATE_CPUINFO") or "/proc/cpuinfo"
    vendor_id = ""
    model = ""
    try:
        for line in open(path, encoding="utf-8", errors="replace"):
            if not vendor_id and line.lower().startswith("vendor_id"):
                vendor_id = line.split(":", 1)[-1].strip()
            if not model and line.lower().startswith("model name"):
                model = line.split(":", 1)[-1].strip()
            if vendor_id and model:
                break
    except OSError:
        pass
    low = (vendor_id + " " + model).lower()
    if "genuineintel" in low or "intel" in vendor_id.lower():
        vendor = "intel"
    elif "authenticamd" in low or "amd" in low:
        vendor = "amd"
    else:
        vendor = "unknown"
    pkg = {"intel": "intel-microcode", "amd": "amd64-microcode"}.get(vendor, "")
    return {"vendor": vendor, "vendor_id": vendor_id or "unknown", "model": model or "unknown", "microcode_package": pkg}


_GPU_VENDORS = {
    "0x10de": ("nvidia", "NVIDIA"),
    "0x1002": ("amd", "AMD"),
    "0x8086": ("intel", "Intel"),
}


def gpu_info():
    drm_dir = os.environ.get("AUGUS_AUTOUPDATE_DRM_DIR") or "/sys/class/drm"
    seen = {}
    for vf in sorted(glob.glob(os.path.join(drm_dir, "card*/device/vendor"))):
        try:
            vid = open(vf, encoding="utf-8").read().strip().lower()
        except OSError:
            continue
        if vid in _GPU_VENDORS:
            v, name = _GPU_VENDORS[vid]
            seen[v] = {"vendor": v, "name": name, "vendor_id": vid}
    if not seen:
        try:
            out = subprocess.run(["lspci", "-nn"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, timeout=3).stdout
            for vid, (v, name) in _GPU_VENDORS.items():
                if ("[%s]" % vid) in out.lower() and ("vga" in out.lower() or "3d" in out.lower()):
                    seen[v] = {"vendor": v, "name": name, "vendor_id": vid}
        except Exception:  # noqa: BLE001
            pass
    return [seen[k] for k in ("nvidia", "amd", "intel") if k in seen]


def driver_plan(cfg=None):
    cfg = cfg or read_config()
    cpu = cpu_info()
    gpus = gpu_info()
    packages = []
    actions = []
    notes = []
    if cpu["microcode_package"]:
        packages.append(cpu["microcode_package"])
    else:
        notes.append("未识别 CPU 厂商（%s），跳过微码包" % cpu["vendor_id"])
    packages.append("linux-firmware")
    vendors = {g["vendor"] for g in gpus}
    if vendors & {"amd", "intel"}:
        packages += ["mesa-vulkan-drivers", "libgl1-mesa-dri", "libegl-mesa0", "libglx-mesa0"]
    if "nvidia" in vendors:
        packages.append("ubuntu-drivers-common")
        actions.append({
            "name": "nvidia-ubuntu-drivers",
            "title": "NVIDIA 专有驱动：ubuntu-drivers autoinstall",
            "cmd": [ubuntu_drivers_bin(), "autoinstall"],
        })
    # 去重并保持顺序
    seen = set()
    uniq = []
    for p in packages:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return {"cpu": cpu, "gpus": gpus, "packages": uniq, "actions": actions, "notes": notes}


def _apt_opts(cfg):
    opts = ["-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold",
            "-o", "DPkg::Lock::Timeout=120"]
    if cfg.get("phased_updates", True):
        opts += ["-o", "APT::Get::Always-Include-Phased-Updates=true"]
    return opts


def _subprocess_env():
    env = os.environ.copy()
    env.update({
        "DEBIAN_FRONTEND": "noninteractive",
        "APT_LISTCHANGES_FRONTEND": "none",
        "NEEDRESTART_MODE": "l",
        "LC_ALL": "C.UTF-8",
    })
    return env


def _run_cmd(argv, timeout=7200):
    try:
        cp = subprocess.run(argv, env=_subprocess_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=timeout)
        return cp.returncode, cp.stdout or ""
    except FileNotFoundError:
        return 127, "找不到命令：%s" % argv[0]
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        return 124, (out or "") + "\n命令超时（%s 秒）：%s" % (timeout, " ".join(argv))
    except Exception as exc:  # noqa: BLE001
        return 1, "命令执行失败：%s" % exc


_MAX_LOG_BYTES = 2 * 1024 * 1024


def append_log(lines, cfg=None):
    path = log_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        # 防止长期每次开机累积导致日志无限增长：超过 2 MiB 时只保留最后约 1 MiB（从行首开始）
        try:
            if os.path.getsize(path) > _MAX_LOG_BYTES:
                with open(path, "rb") as f:
                    f.seek(-(1024 * 1024), os.SEEK_END)
                    tail = f.read()
                cut = tail.find(b"\n")
                if cut >= 0:
                    tail = tail[cut + 1:]
                with open(path, "wb") as f:
                    f.write(tail)
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            for line in lines if isinstance(lines, (list, tuple)) else [lines]:
                f.write("[%s] %s\n" % (_now(), line))
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
    except OSError:
        pass


def log_tail(n=12, path=None):
    path = path or log_path()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return [ln.rstrip("\n") for ln in f.readlines()[-max(1, int(n)):]]
    except OSError:
        return []


def _read_state():
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_state(state):
    d = state_dir()
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".autoupdate-state-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o644)
        os.replace(tmp, state_path())
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _pid_file():
    return os.path.join(run_dir(), "autoupdate.pid")


def running_pid():
    try:
        pid = int(open(_pid_file(), encoding="utf-8").read().strip())
        if pid > 1:
            os.kill(pid, 0)
            return pid
    except Exception:  # noqa: BLE001
        pass
    return 0


@contextlib.contextmanager
def _lock():
    rd = run_dir()
    os.makedirs(rd, exist_ok=True)
    lp = os.path.join(rd, "autoupdate.lock")
    fd = os.open(lp, os.O_RDWR | os.O_CREAT, 0o644)
    got = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            got = True
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
        if not got:
            yield False
            return
        with open(_pid_file(), "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        yield True
    finally:
        if got:
            try:
                os.unlink(_pid_file())
            except OSError:
                pass
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _version_key(text):
    return [int(x) for x in re.findall(r"\d+", text)]


def reboot_required_info():
    marker = os.environ.get("AUGUS_AUTOUPDATE_REBOOT_REQUIRED") or "/var/run/reboot-required"
    if os.path.exists(marker):
        return True, "系统标记需要重启（%s）" % marker
    boot_dir = os.environ.get("AUGUS_AUTOUPDATE_BOOT_DIR") or "/boot"
    running = os.environ.get("AUGUS_AUTOUPDATE_UNAME") or os.uname().release
    kernels = [os.path.basename(p)[len("vmlinuz-"):] for p in glob.glob(os.path.join(boot_dir, "vmlinuz-*"))]
    if kernels:
        newest = max(kernels, key=_version_key)
        if newest != running:
            return True, "已安装新内核 %s，当前运行 %s（重启后生效）" % (newest, running)
    return False, ""


def network_available(cfg):
    if os.environ.get("AUGUS_AUTOUPDATE_FORCE_OFFLINE") == "1":
        return False, "测试强制离线"
    if os.environ.get("AUGUS_AUTOUPDATE_SKIP_NETWORK_CHECK") == "1":
        return True, "测试跳过网络检查"
    if not cfg.get("check_network", True):
        return True, "策略关闭网络检查"
    host = os.environ.get("AUGUS_AUTOUPDATE_NETWORK_HOST") or "archive.ubuntu.com"
    try:
        with socket.create_connection((host, 80), timeout=6):
            return True, "网络可用（%s:80）" % host
    except OSError as exc:
        return False, "网络不可达（%s）：%s" % (host, exc)


def build_plan(cfg=None, categories=None):
    cfg = cfg or read_config()
    cats = _selected_categories(cfg, categories)
    dp = driver_plan(cfg) if cats["drivers"] else {"cpu": cpu_info(), "gpus": gpu_info(), "packages": [], "actions": [], "notes": []}
    return {
        "categories": cats,
        "kernel": {"enabled": cats["kernel"], "package": cfg["kernel_package"]},
        "userspace": {"enabled": cats["userspace"], "command": "apt-get full-upgrade"},
        "drivers": dp,
        "reboot_required": reboot_required_info()[0],
    }


def _selected_categories(cfg, only=None):
    if only is None:
        return {"drivers": bool(cfg["drivers"]), "kernel": bool(cfg["kernel"]), "userspace": bool(cfg["userspace"])}
    if isinstance(only, str):
        only = [x.strip() for x in only.split(",") if x.strip()]
    want = set(only or [])
    unknown = want - {"drivers", "kernel", "userspace"}
    if unknown:
        raise ValueError("未知类别：%s（可用：drivers、kernel、userspace）" % "、".join(sorted(unknown)))
    return {k: (k in want) for k in ("drivers", "kernel", "userspace")}


def _result_summary(status, cats, details):
    if status == "success":
        parts = []
        if cats.get("userspace"):
            parts.append("用户态")
        if cats.get("drivers"):
            parts.append("CPU/GPU 驱动")
        if cats.get("kernel"):
            parts.append("内核")
        return "更新完成：" + "、".join(parts) + "已处理"
    return {
        "dry_run": "仅检查（dry-run），没有修改系统",
        "skipped_disabled": "自动更新已关闭（enabled=false），跳过",
        "skipped_already_ran": "本次开机已经执行过自动更新，跳过",
        "skipped_live": "检测到 Live/casper 启动，按 skip_live=true 跳过",
        "skipped_offline": "当前离线，跳过本轮自动更新",
        "skipped_locked": "另一个自动更新任务正在运行，跳过",
        "nothing_to_do": "三个更新类别都关闭，没有可做的事",
        "need_root": "需要管理员权限（root / sudo / pkexec）",
        "failed": "更新失败：%s" % (details or "未知错误"),
    }.get(status, status)


def run_update(dry_run=False, only=None, boot=False):
    """执行一次自动更新；返回 dict：ok / status / message / ..."""
    cfg = read_config()
    try:
        cats = _selected_categories(cfg, only)
    except ValueError as exc:
        return {"ok": False, "status": "failed", "message": str(exc)}
    result = {"ok": True, "status": "success", "scope": "boot" if boot else "manual",
              "time": _now(), "categories": cats, "boot_id": current_boot_id(),
              "dry_run": bool(dry_run), "reboot_required": reboot_required_info()[0],
              "reboot_reason": reboot_required_info()[1], "steps": []}

    if boot:
        if cfg.get("skip_live", True) and is_live_environment():
            result.update(status="skipped_live", message=_result_summary("skipped_live", cats, ""))
            return result
        if not cfg.get("enabled", True):
            result.update(status="skipped_disabled", message=_result_summary("skipped_disabled", cats, ""))
            return result
        st = _read_state()
        last = st.get("last_run") or {}
        if last.get("scope") == "boot" and last.get("boot_id") == result["boot_id"] and result["boot_id"]:
            result.update(status="skipped_already_ran", message=_result_summary("skipped_already_ran", cats, ""))
            return result

    if not any(cats.values()):
        result.update(status="nothing_to_do", message=_result_summary("nothing_to_do", cats, ""))
        return result

    if dry_run:
        result.update(status="dry_run", plan=build_plan(cfg, only), message=_result_summary("dry_run", cats, ""))
        return result

    if os.geteuid() != 0 and not _allow_nonroot():
        result.update(ok=False, status="need_root", message=_result_summary("need_root", cats, ""))
        return result

    with _lock() as got:
        if not got:
            result.update(status="skipped_locked", message=_result_summary("skipped_locked", cats, ""))
            return result
        try:
            return _run_locked(cfg, cats, result)
        except Exception as exc:  # noqa: BLE001
            append_log("自动更新异常：%s" % exc)
            result.update(ok=False, status="failed", message="更新异常：%s" % exc)
            _record_state(result)
            return result


def _run_locked(cfg, cats, result):
    log_lines = ["=== 开始 Augus 自动更新（%s）===" % result["scope"]]
    result["steps"] = []
    append_log(log_lines)

    offline = False
    if cfg.get("check_network", True):
        ok_net, detail = network_available(cfg)
        append_log("网络检查：%s" % detail)
        if not ok_net:
            offline = True
    if offline:
        result.update(status="skipped_offline", message=_result_summary("skipped_offline", cats, ""))
        append_log("=== 跳过：%s ===" % result["message"])
        _record_state(result)
        return result

    apt = apt_bin()
    opts = _apt_opts(cfg)
    steps = result["steps"]

    rc, out = _run_cmd([apt] + opts[:6] + ["update"])
    steps.append({"name": "apt-update", "rc": rc, "output_tail": _tail(out)})
    append_log("$ apt-get update → rc=%s\n%s" % (rc, _tail(out, 1200)))
    if rc != 0:
        result.update(ok=False, status="failed", message="apt-get update 失败（rc=%s）" % rc)
        append_log("=== 失败：%s ===" % result["message"])
        _record_state(result)
        return result

    if cats["userspace"]:
        rc, out = _run_cmd([apt] + opts + ["full-upgrade", "-y"])
        steps.append({"name": "userspace-full-upgrade", "rc": rc, "output_tail": _tail(out)})
        append_log("$ apt-get full-upgrade -y → rc=%s\n%s" % (rc, _tail(out, 2000)))
        if rc != 0:
            result.update(ok=False, status="failed", message="用户态升级失败（rc=%s）" % rc)
            append_log("=== 失败：%s ===" % result["message"])
            _record_state(result)
            return result

    if cats["drivers"]:
        dp = driver_plan(cfg)
        result["driver_plan"] = dp
        for note in dp.get("notes", []):
            append_log("驱动提示：%s" % note)
        if dp["packages"]:
            rc, out = _run_cmd([apt] + opts + ["install", "-y", "--no-install-recommends"] + dp["packages"])
            steps.append({"name": "drivers-packages", "packages": dp["packages"], "rc": rc, "output_tail": _tail(out)})
            append_log("$ apt-get install 驱动包 %s → rc=%s\n%s" % (" ".join(dp["packages"]), rc, _tail(out, 2000)))
            if rc != 0:
                result.update(ok=False, status="failed", message="CPU/GPU 驱动包安装失败（rc=%s）" % rc)
                append_log("=== 失败：%s ===" % result["message"])
                _record_state(result)
                return result
        for act in dp.get("actions", []):
            cmd = act.get("cmd") or []
            # NVIDIA 动作：若 ubuntu-drivers 是相对命令名，尝试常见路径
            if cmd and cmd[0] == "ubuntu-drivers" and not os.path.exists(cmd[0]):
                cmd = ["/usr/bin/ubuntu-drivers"] + cmd[1:]
            rc, out = _run_cmd(cmd)
            steps.append({"name": act.get("name", "driver-action"), "cmd": cmd, "rc": rc, "output_tail": _tail(out)})
            append_log("$ %s → rc=%s\n%s" % (" ".join(cmd), rc, _tail(out, 2000)))
            if rc != 0:
                append_log("驱动动作失败（继续记录，稍后按部分失败处理）：%s" % act.get("title", ""))
                result.setdefault("driver_errors", []).append(act.get("title", "驱动动作") + "（rc=%s）" % rc)

    if cats["kernel"]:
        pkg = cfg["kernel_package"]
        rc, out = _run_cmd([apt] + opts + ["install", "-y", pkg])
        steps.append({"name": "kernel-package", "package": pkg, "rc": rc, "output_tail": _tail(out)})
        append_log("$ apt-get install %s → rc=%s\n%s" % (pkg, rc, _tail(out, 2000)))
        if rc != 0:
            result.update(ok=False, status="failed", message="内核更新失败（rc=%s）" % rc)
            append_log("=== 失败：%s ===" % result["message"])
            _record_state(result)
            return result

    req, reason = reboot_required_info()
    result["reboot_required"] = req
    result["reboot_reason"] = reason
    if result.get("driver_errors"):
        result.update(ok=True, status="partial", message="更新完成，但部分 GPU 驱动动作未成功：" + "；".join(result["driver_errors"]))
    else:
        result.update(ok=True, status="success", message=_result_summary("success", cats, ""))
    append_log("=== 结束：%s%s ===" % (result["message"], ("；" + reason) if req else ""))
    _record_state(result)
    return result


def _tail(text, limit=600):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[-limit:]


def _record_state(result):
    st = _read_state()
    st["last_run"] = result
    hist = st.get("history") if isinstance(st.get("history"), list) else []
    hist.append({k: result.get(k) for k in ("time", "scope", "status", "ok", "message", "reboot_required", "dry_run", "boot_id")})
    st["history"] = hist[-20:]
    try:
        _write_state(st)
    except OSError:
        pass


def timer_status():
    sc = systemctl_bin()
    if not sc:
        return {"state": "unknown", "enabled": None, "detail": "未找到 systemctl"}
    rc, out = _run_cmd([sc, "is-enabled", "augus-autoupdate.timer"], timeout=8)
    raw = (out or "").strip().splitlines()[0] if (out or "").strip() else "unknown"
    known = ("enabled", "enabled-runtime", "linked", "linked-runtime", "masked", "masked-runtime",
             "static", "disabled", "indirect", "generated", "transient", "bad")
    state = raw if raw in known else "unknown"
    detail = "systemctl is-enabled augus-autoupdate.timer → %s" % raw
    return {"state": state, "enabled": state in ("enabled", "enabled-runtime"), "detail": detail}


def status():
    cfg = read_config()
    st = _read_state()
    last = st.get("last_run") if isinstance(st.get("last_run"), dict) else {}
    req, reason = reboot_required_info()
    cpu = cpu_info()
    gpus = gpu_info()
    return {
        "ok": True,
        "app": APP_NAME,
        "version": AUGUS_VERSION,
        "config_path": config_path(),
        "log_path": log_path(),
        "state_dir": state_dir(),
        "config": cfg,
        "last_run": last,
        "history_count": len(st.get("history") or []),
        "running": bool(running_pid()),
        "running_pid": running_pid() or None,
        "reboot_required": req,
        "reboot_reason": reason,
        "timer": timer_status(),
        "detected": {
            "cpu": cpu,
            "gpus": gpus,
            "live": is_live_environment(),
            "kernel_running": os.environ.get("AUGUS_AUTOUPDATE_UNAME") or os.uname().release,
        },
        "plan": build_plan(cfg),
        "log_tail": log_tail(8),
        "is_root": os.geteuid() == 0,
    }


def human_status(s):
    cfg = s["config"]
    def onoff(v):
        return "开" if v else "关"
    lines = [
        "🔄 %s · Augus OS %s" % (s.get("app", APP_NAME), s.get("version")),
        "总开关：%s ｜ 驱动：%s ｜ 内核：%s ｜ 用户态：%s" % (
            "✅ 开启" if cfg.get("enabled") else "⏸ 关闭",
            onoff(cfg.get("drivers")), onoff(cfg.get("kernel")), onoff(cfg.get("userspace"))),
        "分阶段更新：%s ｜ 网络检查：%s ｜ Live 跳过：%s" % (
            onoff(cfg.get("phased_updates")), onoff(cfg.get("check_network")), onoff(cfg.get("skip_live"))),
        "内核包：%s ｜ 配置文件：%s" % (cfg.get("kernel_package"), s.get("config_path")),
        "开机定时器：%s（%s）" % (s.get("timer", {}).get("state"), s.get("timer", {}).get("detail", "")),
    ]
    det = s.get("detected") or {}
    c = det.get("cpu") or {}
    gs = det.get("gpus") or []
    lines.append("检测到：CPU %s（%s） ｜ GPU %s ｜ 当前内核 %s" % (
        c.get("vendor", "?"), c.get("microcode_package") or "无微码包",
        " / ".join("%s(%s)" % (g.get("name"), g.get("vendor_id")) for g in gs) or "未检测到",
        det.get("kernel_running", "?")))
    last = s.get("last_run") or {}
    if last:
        lines.append("上次运行：%s ｜ %s ｜ %s%s" % (
            last.get("time", "?"), last.get("status", "?"), last.get("message", ""),
            " ｜ 需要重启：" + str(last.get("reboot_reason") or "是") if last.get("reboot_required") else ""))
    else:
        lines.append("上次运行：尚无记录")
    if s.get("running"):
        lines.append("运行中：是（PID %s）" % s.get("running_pid"))
    if s.get("reboot_required") and not last.get("reboot_required"):
        lines.append("当前系统需要重启：%s" % (s.get("reboot_reason") or "是"))
    return "\n".join(lines)


def boot_run():
    return run_update(boot=True)


if __name__ == "__main__":
    # 轻量自测入口（正常请用 augus-autoupdate）
    print(json.dumps(status(), ensure_ascii=False, indent=2))
