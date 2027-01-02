#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January V1.0.0 —— 构建目标（Ubuntu 发行版 / 内核元包）解析。

构建链路（scripts/build-ubuntu.sh → customize_airootfs.sh）会把目标发行版写入
目标 rootfs 的 /etc/augusos/build-target（key=value 文本）；本模块在运行时读取
该文件，向自动更新引擎、设置 / 欢迎中心 / 设置向导等组件提供当前构建目标。

缺省（无 build-target 文件、或环境变量 AUGUS_BUILD_TARGET 指向的文件缺失）时
回退到 resolute / 26.04 / linux-generic-hwe-26.04（Ubuntu 26.04 LTS 默认目标）。

白名单：codename 仅接受 jammy / noble / resolute；其它值抛 UnknownCodenameError。
"""
from __future__ import annotations

import os

DEFAULT_TARGET_PATH = "/etc/augusos/build-target"

# codename -> (Ubuntu release 版本, 自动更新内核元包)
# 内核元包名均经 Ubuntu 官方索引实测存在：
#   jammy    → linux-generic-hwe-22.04
#   noble    → linux-generic-hwe-24.04（noble 索引存在 linux-generic-hwe-24.04）
#   resolute → linux-generic-hwe-26.04（resolute 索引存在 linux-generic-hwe-26.04）
_KNOWN = {
    "jammy": {"release": "22.04", "kernel_package": "linux-generic-hwe-22.04"},
    "noble": {"release": "24.04", "kernel_package": "linux-generic-hwe-24.04"},
    "resolute": {"release": "26.04", "kernel_package": "linux-generic-hwe-26.04"},
}

_DEFAULTS = {"codename": "resolute", "release": "26.04", "kernel_package": "linux-generic-hwe-26.04"}


class UnknownCodenameError(ValueError):
    """build-target 指定了白名单之外的 Ubuntu codename。"""


def _target_path() -> str:
    return os.environ.get("AUGUS_BUILD_TARGET") or DEFAULT_TARGET_PATH


def _read_file(path: str) -> dict:
    data = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                key, value = s.split("=", 1)
                data[key.strip()] = value.strip().strip('"')
    except OSError:
        return {}
    return data


def _resolve() -> dict:
    raw = _read_file(_target_path())
    codename = raw.get("codename") or _DEFAULTS["codename"]
    if codename not in _KNOWN:
        raise UnknownCodenameError("未知 Ubuntu codename: %r（白名单：%s）"
                                   % (codename, ", ".join(sorted(_KNOWN))))
    known = _KNOWN[codename]
    return {
        "codename": codename,
        "release": raw.get("release") or known["release"],
        "kernel_package": raw.get("kernel_package") or known["kernel_package"],
    }


def codename() -> str:
    return _resolve()["codename"]


def release() -> str:
    return _resolve()["release"]


def kernel_package() -> str:
    return _resolve()["kernel_package"]


def ubuntu_label() -> str:
    """面向 UI 的发行版标签，如 "Ubuntu 24.04 LTS"。"""
    return "Ubuntu %s LTS" % release()


def target() -> dict:
    """返回当前解析出的完整目标字典（含 codename/release/kernel_package）。"""
    return dict(_resolve())


if __name__ == "__main__":
    import json
    print(json.dumps(target(), ensure_ascii=False, indent=2))
