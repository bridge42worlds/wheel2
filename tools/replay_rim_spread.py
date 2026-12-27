"""Compare wheel board estimates from recordings or read-only local telemetry."""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys
from urllib.request import urlopen
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from bmi_layout import WHEEL1
from bmi_rpm import Rim, SOURCE, bmi_cal

TRIAL_SPREAD = 10.0  # rpm, offline comparison only


def recording(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        start, end = data["start"], data["end"]
        rows = ((p["id"], p) for p in data["packets"])
    else:
        start, end, groups = data
        rows = ((int(board), p) for board, ps in groups.items() for p in ps)
    return end - start, sorted((p["rx"]-start, i, p["bc"]) for i, p in rows
                               if i in WHEEL1 and p["rx"] <= end)


def at(history, stamp):
    # Interpolate raw XYZ on each board's own clock. Never bridge missing data.
    times = sorted(history)
    for a, b in zip(times, times[1:]):
        if a <= stamp <= b and 54000 <= b-a <= 71000:
            fraction = (stamp-a)/(b-a)
            return [[(x + (y-x)*fraction)/4096 for x,y in zip(m[1:], n[1:])]
                    for m,n in zip(history[a], history[b])]
    return None


def common_rate(history, lag):
    # Low-speed diagnostic only. One-second chords alias above 30 rpm.
    # Packet arrival approximates the last sample time, subject to Wi-Fi jitter.
    end = max(history) - lag*1e6
    a, b = at(history, end-1e6), at(history, end)
    if not a or not b:
        return None
    chords = [math.dist(x,y) for x,y in zip(a,b)]
    if max(chords) > 1.9:
        return None
    return statistics.median(60*math.asin(c/2)/math.pi for c in chords)


def recent():
    """Read the most recent four seconds plus history for interpolation."""
    def get(path):
        with urlopen("http://127.0.0.1:8090/api/" + path, timeout=2) as reply:
            return json.load(reply)
    state = get("state")
    end = state["time"]
    rows = []
    for a in state["agents"]:
        if a["id"] not in WHEEL1 or a.get("fw") != SOURCE:
            continue
        for p in get("recent?" + urlencode({"mac": a["mac"]})):
            if "bc" in p and end-8 < p["rx"] <= end and p.get("fw", SOURCE) == SOURCE:
                rows.append((p["rx"] - (end-4), a["id"], p["bc"]))
    return 4, sorted(rows)


def compare(path=None):
    duration, rows = recording(path) if path else recent()
    rim, history, last = Rim(), {i:{} for i in WHEEL1}, {}
    raw, aligned = [], []
    missing = 0
    for t, board, bc in rows:
        previous = rim.rows.get(board)
        generation = rim.fault
        rim.take(board, dict(fw=SOURCE, bc=bc), t)
        if rim.rows[board] is previous:
            continue
        if generation != rim.fault:
            history[board].clear()
        report = rim.read(t)
        if rim.rows[board][3] is None:
            history[board].clear()
        else:
            frames = bmi_cal.decode(bc)[2]
            last[board] = t
            history[board].update({p[0][0]:p for p,_,_ in frames})
            cutoff = max(history[board])-4_000_000
            history[board] = {k:v for k,v in history[board].items() if k >= cutoff}
        if t < 0:
            continue
        if report["count"] != len(WHEEL1):
            missing += 1
            continue
        raw.append(report["raw_spread"])
        if t <= 4:
            common = min(last.values())
            rates = [common_rate(history[i], last[i]-common) for i in WHEEL1]
            if None not in rates:
                aligned.append(max(rates)-min(rates))
    latest = rim.read(duration)
    return dict(file=path.name if path else "recent", seconds=round(duration,2),
                boards_at_end=latest["count"] if latest else 0, readings=len(raw),
                incomplete=missing, faults=rim.fault, max_spread=max(raw,default=None),
                trial_rpm=TRIAL_SPREAD, above_trial=sum(x>TRIAL_SPREAD for x in raw),
                common_start_readings=len(aligned),
                max_common_start=round(max(aligned),3) if aligned else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", nargs="*", type=Path)
    parser.add_argument("--recent", action="store_true", help="read the local monitor, no commands")
    args = parser.parse_args()
    if args.recent == bool(args.records):
        parser.error("choose either --recent or local recordings")
    for record in args.records or [None]:
        print(json.dumps(compare(record)))
