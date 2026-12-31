#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prime-count 示例插件：埃氏筛统计素数（标准库，结果确定性）。"""


def run(size, backend):
    n = int(size)
    if n < 2:
        return {"primes": 0, "limit": n, "backend": backend}
    sieve = bytearray(b"\x01") * (n + 1)
    sieve[0] = sieve[1] = 0
    p = 2
    while p * p <= n:
        if sieve[p]:
            count = (n - p * p) // p + 1
            sieve[p * p:n + 1:p] = b"\x00" * count
        p += 1
    return {"primes": sum(sieve), "limit": n, "backend": backend}
