"""Cross-check the public bench aggregates. Does not need a live agent or private log."""
import csv
import json
from pathlib import Path
from collections import Counter

docs = Path(__file__).resolve().parents[1] / "docs"

def load(name):
    return json.loads((docs / ("mpu24_" + name + ".json")).read_text(encoding="utf8"))

with (docs / "mpu24_20min.csv").open(encoding="utf8") as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 4800
assert {(int(r["stage"]), int(r["second"]), int(r["sensor"])) for r in rows} == {
    (j, t, i) for j in range(2) for t in range(1, 601) for i in range(1, 5)
}
frames = Counter()
for r in rows:
    frames[int(r["stage"])] += int(r["frames"])
    assert int(r["min_ug"]) <= int(r["mean_ug"]) <= int(r["max_ug"])
    assert all(int(r[k])%2 == 0 for k in ("sumX","sumY","sumZ"))
    assert int(r["primes"]) == 0
assert frames == {0:2399287, 1:2399312}
audit = load("bits")
assert audit["words"] == [3*sum(s[0] for s in audit["tot"])]*2 == [719856]*2
assert all(mask%4 == 2 and odd == 0 and raw == 0 for mask,odd,raw,_ in audit["audit"])
assert sum(r[3] for r in audit["audit"]) == 106112
for idx, mode in load("probe").items():
    for d in mode["diag"]:
        assert d[0] == 1 and d[11] == 0 and d[16:18] == [12,12]
        assert all(v & -v == [2,4,4,4,8,8,4,2,1][int(idx)] for v in d[1:7])
        assert bool(d[7]) == bool(d[8]) == (idx == "8")
for name,expected in (("sim",4),("guard",1),("burst",3),("wheel",3),("wheel_final",3)):
    data = load(name)
    assert len(data) == expected
    for run in data.values():
        sensors = run["sensors"]
        assert len(sensors)==4
        assert sensors[0]["batches"] <= min(r["good"] for r in sensors)
        for r in sensors:
            assert 0 <= r["good"] <= r["windows"]
            assert r["good"] * r["min"] <= r["frames"] <= r["good"] * r["max"]
            assert 0 <= r["changes"] <= r["frames"]
            assert 0 <= r["primes"] <= 3*r["frames"]
            if name=="wheel_final":
                assert r["windows"]==240 and run["positions"]==24
print("OK: 4800 sensor-seconds, 12 axes, 9 register modes, 5 window series")
