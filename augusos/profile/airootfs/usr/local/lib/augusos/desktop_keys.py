#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Xfce 自定义快捷键读写（xfconf 优先，XML 回退）。"""

import os
import shutil
import subprocess
import xml.etree.ElementTree as ET

CHANNEL = "xfce4-keyboard-shortcuts"


def xml_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "xfce4", "xfconf", "xfce-perchannel-xml",
                        CHANNEL + ".xml")


def _run(cmd, timeout=4):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def xfconf_ready():
    if not shutil.which("xfconf-query"):
        return False
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
            or os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        return False
    rc, _ = _run(["xfconf-query", "-c", CHANNEL, "-l"])
    return rc == 0


def _prop(key):
    return "/commands/custom/" + key


def _xml_tree():
    path = xml_path()
    if os.path.exists(path):
        try:
            tree = ET.parse(path)
            return tree, path
        except ET.ParseError:
            backup = path + ".broken"
            try:
                shutil.copy2(path, backup)
            except OSError:
                pass
    root = ET.Element("channel", {"name": CHANNEL, "version": "1.0"})
    return ET.ElementTree(root), path


def _xml_custom(root):
    commands = None
    for prop in root.findall("property"):
        if prop.get("name") == "commands":
            commands = prop
            break
    if commands is None:
        commands = ET.SubElement(root, "property", {"name": "commands", "type": "empty"})
    custom = None
    for prop in commands.findall("property"):
        if prop.get("name") == "custom":
            custom = prop
            break
    if custom is None:
        custom = ET.SubElement(commands, "property", {"name": "custom", "type": "empty"})
    return custom


def _xml_write(tree, path):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ET.indent(tree, space="  ")
        tree.write(path, encoding="UTF-8", xml_declaration=True)
        return True
    except OSError:
        return False


def set_binding(key, command):
    """写入 Xfce 自定义快捷键；返回 'xfconf' 或 'xml'，失败返回 'failed'。"""
    if xfconf_ready():
        rc, _ = _run(["xfconf-query", "-c", CHANNEL, "-p", _prop(key),
                      "-n", "-t", "string", "-s", command])
        if rc == 0:
            return "xfconf"
    tree, path = _xml_tree()
    custom = _xml_custom(tree.getroot())
    for prop in list(custom.findall("property")):
        if prop.get("name") == key:
            custom.remove(prop)
    ET.SubElement(custom, "property",
                  {"name": key, "type": "string", "value": command})
    return "xml" if _xml_write(tree, path) else "failed"


def remove_binding(key):
    """移除自定义快捷键；返回 True 表示已处理（即使原本不存在）。"""
    done = False
    if xfconf_ready():
        rc, _ = _run(["xfconf-query", "-c", CHANNEL, "-p", _prop(key), "-r"])
        # -r 在属性不存在时也可能返回非 0，视为已处理
        done = True
        if rc == 0:
            return True
    tree, path = _xml_tree()
    if not os.path.exists(path):
        return done
    custom = _xml_custom(tree.getroot())
    changed = False
    for prop in list(custom.findall("property")):
        if prop.get("name") == key:
            custom.remove(prop)
            changed = True
    if changed:
        done = _xml_write(tree, path) or done
    return done


def list_bindings():
    """返回当前 custom 快捷键 {key: command}。"""
    if xfconf_ready():
        rc, out = _run(["xfconf-query", "-c", CHANNEL, "-l"])
        if rc == 0:
            res = {}
            for line in out.splitlines():
                line = line.strip()
                prefix = "/commands/custom/"
                if line.startswith(prefix):
                    key = line[len(prefix):]
                    rc2, val = _run(["xfconf-query", "-c", CHANNEL, "-p", line])
                    if rc2 == 0:
                        res[key] = val.strip()
            return res
    path = xml_path()
    res = {}
    if not os.path.exists(path):
        return res
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return res
    for prop in root.findall("property"):
        if prop.get("name") == "commands":
            for c in prop.findall("property"):
                if c.get("name") == "custom":
                    for item in c.findall("property"):
                        if item.get("type") == "string":
                            res[item.get("name")] = item.get("value", "")
    return res
