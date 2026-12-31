#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 包清单校验（纯 Python3 标准库）。

校验 profile/packages.<codename> 三份清单：
  · 每个包在对应 codename 的 Ubuntu Packages 索引中真实存在；
  · 无重复包名、无首尾空白 / 非法包名等格式问题；
  · 三份清单之间给出增删差异摘要。

索引格式：Ubuntu archive 的 Packages.gz（"Package: <name>" 记录头），
目录内文件名为 <codename>-<component>.gz（如 noble-main.gz）。

退出码：全部通过 0；存在缺包 / 重复 / 格式问题，或索引缺失（--strict）时非零。
"""
from __future__ import annotations

import argparse
import gzip
import glob
import json
import os
import re
import sys

KNOWN_CODENAMES = ("jammy", "noble", "resolute")
PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]*$")


class CorruptIndexError(RuntimeError):
    """索引文件损坏 / 不可解压。"""


def load_index(index_dir: str, codename: str):
    """返回索引包名集合；目录下没有 <codename>-*.gz 时返回 None。"""
    patterns = sorted(glob.glob(os.path.join(index_dir, "%s-*.gz" % codename)))
    if not patterns:
        return None
    packages = set()
    for path in patterns:
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("Package:"):
                        packages.add(line.split(":", 1)[1].strip())
        except (OSError, EOFError, ValueError) as exc:
            raise CorruptIndexError("索引文件损坏或不可解压：%s（%s）" % (path, exc))
    return packages


def parse_list(path: str):
    """解析清单文件，返回 (包名列表, 重复项, 格式问题列表)。"""
    packages = []
    malformed = []
    seen = {}
    with open(path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.rstrip("\n")
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if line != stripped:
                malformed.append({"line": lineno, "reason": "首尾空白", "value": line})
            if not PKG_RE.match(stripped):
                malformed.append({"line": lineno, "reason": "非法包名", "value": stripped})
            packages.append(stripped)
            seen.setdefault(stripped, []).append(lineno)
    duplicates = [{"package": p, "lines": lines} for p, lines in seen.items() if len(lines) > 1]
    return packages, duplicates, malformed


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 Augus OS 包清单与 Ubuntu 索引一致性")
    ap.add_argument("--index-dir", help="Ubuntu Packages.gz 索引目录（缺省则只做格式 / 一致性校验）")
    ap.add_argument("--profile-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "profile"))
    ap.add_argument("--codename", choices=KNOWN_CODENAMES, action="append", help="只校验指定清单（可重复）")
    ap.add_argument("--strict", action="store_true", help="索引缺失也视为失败")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = ap.parse_args(argv)

    codenames = args.codename or list(KNOWN_CODENAMES)
    profile_dir = os.path.abspath(args.profile_dir)
    index_dir = os.path.abspath(args.index_dir) if args.index_dir else None

    report = {}
    failed = False
    notes = []

    index_available = {}
    if index_dir:
        if not os.path.isdir(index_dir):
            print("错误：索引目录不存在：%s" % index_dir, file=sys.stderr)
            return 2
        for c in codenames:
            try:
                index_available[c] = load_index(index_dir, c)
            except CorruptIndexError as exc:
                print("错误：%s" % exc, file=sys.stderr)
                return 2
    else:
        notes.append("未提供 --index-dir，跳过索引存在性校验")
        for c in codenames:
            index_available[c] = None

    parsed = {}
    for codename in codenames:
        list_path = os.path.join(profile_dir, "packages.%s" % codename)
        if not os.path.isfile(list_path):
            report[codename] = {"error": "清单文件缺失: %s" % list_path}
            failed = True
            continue
        packages, duplicates, malformed = parse_list(list_path)
        entry = {"total": len(packages), "duplicates": duplicates, "malformed": malformed,
                 "missing": [], "checked_against_index": False}
        if index_available[codename] is not None:
            entry["checked_against_index"] = True
            entry["missing"] = sorted(p for p in packages if p not in index_available[codename])
        elif index_dir is not None:
            reason = "索引目录中没有 %s-*.gz" % codename
            if args.strict:
                entry["error"] = reason
                failed = True
            else:
                notes.append("%s：%s，跳过存在性校验" % (codename, reason))
        parsed[codename] = packages
        if duplicates or malformed or entry["missing"]:
            failed = True
        report[codename] = entry

    # 清单差异摘要（相对 jammy）
    diff = {}
    if "jammy" in parsed:
        base = set(parsed["jammy"])
        for codename in codenames:
            if codename == "jammy" or codename not in parsed:
                continue
            cur = set(parsed[codename])
            diff[codename] = {
                "added": sorted(cur - base),
                "removed": sorted(base - cur),
            }
    report["diff_vs_jammy"] = diff

    if args.json:
        payload = {"ok": not failed, "notes": notes, "report": report}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for note in notes:
            print("注意: %s" % note)
        for codename in codenames:
            entry = report.get(codename) or {}
            print("== %s: %s" % (codename, entry.get("total", "?") if "total" in entry else entry.get("error", "?")))
            if entry.get("duplicates"):
                failed = True
                for d in entry["duplicates"]:
                    print("  ✗ 重复包 %s（行 %s）" % (d["package"], ", ".join(map(str, d["lines"]))))
            for m in entry.get("malformed", []):
                print("  ✗ 行 %s：%s（%s）" % (m["line"], m["reason"], m["value"]))
            for p in entry.get("missing", []):
                print("  ✗ 索引中不存在：%s" % p)
            if entry.get("checked_against_index") and not entry.get("missing"):
                print("  ✓ 全部包在索引中存在")
        for codename, d in diff.items():
            print("== 相对 jammy：+%d 新增 / -%d 移除（%s）" % (
                len(d["added"]), len(d["removed"]), codename))
            for p in d["added"]:
                print("  + %s" % p)
            for p in d["removed"]:
                print("  - %s" % p)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
