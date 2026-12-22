"""Read-only verification of batch19 raw prm fragments and synchronised vl packets."""
import argparse
import json
from collections import defaultdict
from math import isqrt
from statistics import mean, median
from struct import Struct

HEADER = Struct("<IQ6H")


def prime(n):
    return n >= 2 and all(n % j for j in range(2, isqrt(n) + 1))


def decode(parts, neighbors=False):
    """One acquisition. Reject missing, conflicting or malformed data."""
    rows = {}
    meta = None
    for packet in parts:
        seq, top, first, count, hz, amin, hits, pos = HEADER.unpack_from(packet)
        tag = seq, top, count, hz, amin, hits, pos
        if meta is not None and meta != tag:
            raise ValueError("metadata")
        meta = tag
        if hz not in (200, 500, 1000) or not 1 <= count <= 384 or first >= count or first % 12:
            raise ValueError("bounds")
        payload = packet[HEADER.size:]
        if len(payload) != 18 * min(count - first, 12):
            raise ValueError("length")
        for j in range(0, len(payload), 18):
            row = [int.from_bytes(payload[k:k+3], "little", signed=True) for k in range(j, j+18, 3)]
            if any(not -524288 < x < 524288 or x % (4 if k < 3 else 2) for k, x in enumerate(row)):
                raise ValueError("bits")
            i = first + j // 18
            if rows.setdefault(i, row) != row:
                raise ValueError("conflict")
    if not meta or len(rows) != count:
        raise ValueError("missing")
    values = [(x >> 2) & 0x3ffff for i in range(count) for x in rows[i][:3]]
    found = sum(map(prime, values))
    if neighbors:
        found += sum(prime(v-1)+prime(v+1) for v in values if not v%2)
    if found != hits:
        raise ValueError("prime count")
    return dict(seq=seq, top_us=top, hz=hz, samples=count, power=len(values),
                hits=hits, amin_mg=amin, position=pos, duration_ms=count*1000/hz)


def report(path, agents, start, end, neighbors=False):
    parts, events = defaultdict(list), defaultdict(dict)
    first_seen, exchanges = {}, defaultdict(dict)
    bad = 0
    with open(path, encoding="utf8") as f:
        for line in f:
            if '"raw"' not in line or not ('batch' in line or 'prm' in line):
                continue
            x = json.loads(line)
            if not start - 10 <= x['rx'] < end + 10:
                continue
            r = json.loads(x["raw"])
            node = r.get("id")
            if node not in agents or not str(r.get("fw","")).startswith("batch19-"):
                continue
            if r["type"] == "vl":
                for cycle, _, _, own, balanced in r.get("ev", []):
                    if cycle:
                        first_seen.setdefault(cycle, x["rx"])
                        exchanges[cycle][node] = (own, balanced)
            if not start <= x["rx"] < end:
                continue
            if r["type"] == "prm":
                for record in r.get("p", []):
                    if len(record) < 3 or record[2] != 18:
                        continue
                    try:
                        packet = bytes.fromhex(record[1])
                        if len(packet) < HEADER.size:
                            raise ValueError
                        seq, top = HEADER.unpack_from(packet)[:2]
                        parts[node, r["cid"], seq, top].append(packet)
                    except (ValueError, TypeError):
                        bad += 1
            if r["type"] == "vl" and "batch" in r:
                cycle, seq, a, b, n, hits, rejected = r["batch"]
                if not cycle or not n:
                    continue
                events[cycle][node] = (a, b, seq, n, hits, rejected)
    stats = defaultdict(list)
    for (node, cid, seq, top), packets in parts.items():
        try:
            stats[node].append(decode(packets,neighbors))
        except ValueError:
            bad += 1
    result = {"invalid_windows_or_fragments":bad, "agents":{}, "cycles_seen":len(events)}
    in_range = {c:v for c,v in exchanges.items() if start <= first_seen[c] < end}
    shared = [v for v in in_range.values() if set(v) == set(agents)]
    confirmed = sum(all(n and z for n,z in v.values()) for v in shared)
    result["exchange"] = dict(shared=len(shared),
        partial=len(in_range)-len(shared),
        unseen_cycles=max(in_range)-min(in_range)+1-len(in_range) if in_range else 0,
        empty_by_agent={i:sum(v[i][0]==0 for v in shared) for i in agents},
        total_by_agent={i:sum(v[i][0] for v in shared) for i in agents},
        unconfirmed=[c for c,v in in_range.items() if len(v)==len(agents)
                     and not all(z for n,z in v.values())],
        balanced=sum(all(z for n,z in v.values()) for v in shared),
        nonempty=sum(all(n for n,z in v.values()) for v in shared),
        both_conditions=confirmed, confirmed_per_minute=confirmed*60/(end-start))
    # Repeated telemetry for one cycle is normal. Reusing the same sequence
    # for different cycles is not.
    for node in agents:
        seqs = [v[node][2] for c,v in events.items() if c in in_range and node in v]
        result.setdefault("reused_sequences", {})[node] = len(seqs)-len(set(seqs))
    for node, rows in stats.items():
        result["agents"][node] = {"windows":len(rows), **{k:mean(r[k] for r in rows)
            for k in ("power","hits","position","duration_ms","amin_mg")}}
    complete = [list(ev.values()) for ev in events.values() if set(ev) == set(agents)]
    result["paired"] = len(complete)
    if complete:
        for i, label in enumerate(("start", "finish")):
            result[label+"_spread_us_median"] = median(max(v[i] for v in ev)-min(v[i] for v in ev) for ev in complete)
        result["span_us_median"] = median(max(v[1] for v in ev)-min(v[0] for v in ev) for ev in complete)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Use a single run without restarts or cycle counter resets.")
    p.add_argument("path")
    p.add_argument("--start", type=float, required=True)
    p.add_argument("--end", type=float, required=True)
    p.add_argument("--agents", type=int, nargs="+", default=[6,14])
    p.add_argument("--neighbors",action="store_true",help="Include both odd neighbours of even XYZ codes (nbh=1)")
    a = p.parse_args()
    print(json.dumps(report(a.path,a.agents,a.start,a.end,a.neighbors), indent=2))
