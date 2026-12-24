"""Collect #25's four-sensor comparison from the monitor's local JSONL log."""
import csv
import json
import sys
from pathlib import Path


def collect(path):
    pages = {}
    last = -1
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if "bmi4" not in line:
                continue
            try:
                pkt = json.loads(line)
                if "raw" in pkt:
                    pkt = json.loads(pkt["raw"])
            except (ValueError, TypeError):
                continue
            if pkt.get("id") != 25 or "bmi4" not in pkt:
                continue
            if pkt.get("ms", 0) < last:
                pages.clear()
            last = pkt.get("ms", 0)
            p = pkt["bmi4"]
            if p.get("fail"):
                pages.clear()
                continue
            if p["mask"] == 15 and p["done"]:
                pages[p["g"], p["id"]] = p
    if set(pages) != {(g, i) for g in (2, 4, 8, 16) for i in range(1, 5)}:
        raise SystemExit(f"Only {len(pages)}/16 pages from the latest run")
    return pages


def report(pages, stream):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow("range_g sensor turns_all ok io late full off sensor_hz frames_per_window negative_pct raw_direct raw_total raw_twins abs_direct abs_total abs_twins".split())
    for (g, i), p in sorted(pages.items()):
        n = p["ok"]
        if n + sum(p[k] for k in ("io", "late", "full", "off")) != 240:
            raise ValueError((g, i, "inconsistent window counts"))
        row = [g, i, p["complete"], n, p["io"], p["late"], p["full"], p["off"], p["mHz"]/1000]
        if n:
            row.extend([round(p["frames"]/n, 3), round(100*p["negative"]/(3*p["frames"]), 3)])
            for key in ("raw", "abs"):
                direct, below, above, twins = p[key]
                row.extend(round(x/n, 3) for x in (direct, direct+below+above, twins))
        else:
            row.extend([""]*8)
        writer.writerow(row)


if __name__ == "__main__":
    report(collect(sys.argv[1]), sys.stdout)
