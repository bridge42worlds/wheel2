"""Replay original per-slot lists from an archived BMI bench run or a station JSONL."""
import argparse
from itertools import groupby
import json
from pathlib import Path
from statistics import mean
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
from prime_overlap import Tracker


def blocks(path):
    with path.open("rb") as f:
        while h := f.read(6):
            k, slot, size = struct.unpack("<HHH", h)
            if size > 1680 or slot >= 6:
                raise ValueError("invalid local table")
            yield k, slot, struct.unpack(f"<{size}H", f.read(size*2))


def replay(path):
    if path.is_file():
        with path.open(encoding="utf8") as log:
            for line in log:
                row = json.loads(line)
                if row["type"] == "turn" and row["complete"]:
                    yield row["turn"], row["local"]
        return
    report = json.loads((path/"air.json").read_text(encoding="utf8"))
    for k, run in groupby(blocks(path/"local_tables.bin"), key=lambda b: b[0]):
        slots = [None]*6
        for _, i, words in run:
            if slots[i] is not None:
                raise ValueError("duplicate slot in archived table")
            slots[i] = words
        row = report["turns"][str(k)]
        if not row.get("data_conflicts",row["conflicts"]) and None not in slots:
            if list(map(len,slots)) != row["parts_by_cell"]:
                raise ValueError("counts differ from air.json")
            yield k, slots


def summary(path):
    tracker = Tracker()
    rows = [tracker.take(k, lists) for k,lists in replay(path)]
    pairs = [r for r in rows if r["overlap_pct"] is not None and r["lag_pct"] is not None]
    six = [r["six"] for r in rows if r["six"]]
    result = dict(complete=len(rows), paired=len(pairs), hits=sum(r["total"] for r in rows),
                  zeros=sum(len(r["zero"]) for r in rows), empty=sum(not r["total"] for r in rows),
                  shared6_turns=sum(r["shared6"]>0 for r in rows))
    result["six_turns"] = len(six)*6
    for key in ("aligned","shifted"):
        counts = [n for block in six for n in block[key]]
        result[key] = sum(n>0 for n in counts)
        result["hits_"+key] = sum(counts)
    if rows:
        for key in ("total","unique","shared2","shared3","shared6"):
            result["mean_"+key] = round(mean(r[key] for r in rows), 3)
        result["range_shared6"] = [f(r["shared6"] for r in rows) for f in (min,max)]
    if pairs:
        same, lag = (mean(r[key] for r in pairs) for key in ("overlap_pct","lag_pct"))
        result.update(same_pct=round(same,5), lag_pct=round(lag,5), delta_pp=round(same-lag,5))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    for folder in parser.parse_args().paths:
        print(folder.name, json.dumps(summary(folder)))
