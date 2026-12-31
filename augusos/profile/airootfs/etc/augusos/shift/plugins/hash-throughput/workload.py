#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hash-throughput 示例插件：真实计算 SHA-256 吞吐（标准库）。"""
import hashlib


def run(size, backend):
    size = int(size)
    block = b"augus-shift-plugin-hash-throughput-" * 256
    digest = hashlib.sha256()
    total_bytes = 0
    for i in range(size):
        digest.update(block)
        digest.update(str(i).encode())
        total_bytes += len(block)
    return {
        "sha256": digest.hexdigest(),
        "iterations": size,
        "bytes": total_bytes,
        "backend": backend,
    }
