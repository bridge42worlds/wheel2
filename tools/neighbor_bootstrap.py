"""Paired bootstrap of synthetic uniform 16-bit codes. No hardware input."""
from functools import cache
from math import isqrt

import numpy as np


@cache
def prime(n):
    return n >= 2 and all(n % i for i in range(2, isqrt(n) + 1))


def experiment(seed):
    rng = np.random.default_rng(seed)
    words = rng.integers(0, 65536, 10000).tolist()
    raw = np.array([int(prime(n)) for n in words])
    expanded = raw + np.array([prime(n-1) + prime(n+1) if n % 2 == 0 else 0 for n in words])
    indices = rng.integers(0, len(words), (500, len(words)))
    ratio = expanded[indices].sum(1) / raw[indices].sum(1)
    unique = {n for n in words if prime(n)}
    extra = {v for n in words if not n % 2 for v in (n-1, n+1) if prime(v)}
    print(seed, raw.sum(), expanded.sum(), round(expanded.sum()/raw.sum(), 3),
          np.round(np.quantile(ratio, [.025, .975]), 3), len(unique), len(unique | extra))


if __name__ == '__main__':
    print('seed raw expanded ratio CI95 unique_raw unique_expanded')
    for seed in (2401, 2402):
        experiment(seed)
