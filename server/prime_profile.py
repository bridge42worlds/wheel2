"""Cumulative XYZ snapshots. Caller holds the monitor lock."""
from collections import OrderedDict
from math import isqrt

def densities():
    n = 1 << 18
    sieve = bytearray([1]) * n
    sieve[:2] = bytes(2)
    for p in range(2, isqrt(n) + 1):
        if sieve[p]:
            sieve[p*p::p] = bytes(len(range(p*p, n, p)))
    return [sum(sieve[(1 << k) | 1:2 << k:2]) / max(1, 1 << k >> 1)
            for k in range(18)]

ODD = densities()
runs = OrderedDict()

def valid(n):
    return type(n) is int and 0 <= n <= 10**12

def expected(hist, bits, n, hits):
    if not isinstance(hist, list) or len(hist) != bits+1 or not all(map(valid, hist)):
        raise ValueError
    if not valid(hits) or not hist[0] <= hits <= sum(hist) <= n:
        raise ValueError
    return hist[0] + sum(count*d for count, d in zip(hist[1:], ODD))

def take(mac, packet, t):
    """Replace repeated telemetry. Each finished simulation page contributes once."""
    try:
        turn = 'turns' in packet
        s = packet['turns'] if turn else packet
        if not isinstance(s, dict) or 'profile' not in s:
            return
        p = s['profile']
        bits = p['bits']
        if turn:
            cid, page = s['cid'], 0
            n, hits = s['checked'], s['hits']
            if bits != 18 or not valid(cid) or not cid or s['error']:
                return
            key = ('ICM', cid)
        else:
            page = s['page']
            rows = s['sim']
            if bits != 16 or not valid(page) or page >= 8 or len(rows) != 4:
                return
            n = 3*sum(row[2] for row in rows)
            hits = sum(row[5] for row in rows)
            key = ('MPU', mac)
        if not valid(n) or not n or not valid(p['neg']) or p['neg'] > n:
            return
        raw = expected(p['raw'], bits, n, hits)
        mag = expected(p['abs'], bits, n, p['absHits'])
        if sum(p['raw'][1:]) != sum(p['abs'][1:]):
            return
        neighbors = p.get('neighbors')
        even = n - sum(p['raw'][1:])
        if neighbors is not None:
            lo, hi, both = neighbors
            if (not all(map(valid, (lo, hi, both))) or both > min(lo, hi)
                    or lo+hi-both > even):
                return
        up = packet['up']
        if not valid(up):
            return
    except (TypeError, KeyError, IndexError, ValueError):
        return
    group = runs.setdefault(key, {})
    old = group.get((mac, page))
    if not turn and any(up+5 < row[0] for row in group.values()):
        group.clear()
    elif old and (up < old[0] or n < old[2]):
        return
    group[mac, page] = (up, t, n, hits, raw, p['absHits'], mag, p['neg'], even, neighbors)
    runs.move_to_end(key)
    if len(runs) > 64:
        runs.popitem(last=False)

def snapshot():
    result = []
    for (kind, ident), group in reversed(runs.items()):
        n, hits, raw, ah, mag, neg, even = [sum(col) for col in list(zip(*group.values()))[2:-1]]
        extra = None
        if all(row[-1] is not None for row in group.values()):
            lo, hi, both = map(sum, zip(*(row[-1] for row in group.values())))
            extra = dict(even=even, below=lo, above=hi, both=both, total=hits+lo+hi,
                         candidates=n+2*even)
        def metric(count, mean):
            return dict(hits=count, pct=100*count/n, expected=100*mean/n,
                        delta=100*(count-mean)/n)
        result.append(dict(kind=kind, id=ident, words=n, negative=neg, neighbors=extra,
                           agents=len({m for m, _ in group}), parts=len(group),
                           updated=max(row[1] for row in group.values()),
                           raw=metric(hits, raw), magnitude=metric(ah, mag)))
    return result
