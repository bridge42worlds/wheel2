"""Re-run a one-minute direct, 1-turn/16-pass wheel capture through the host harness.

Only sector samples carry real XYZ and primes here. Mark an inferred exit
after a gap over 12.5 ms at 128 Hz. The radio link is simulated without loss.
"""
import csv
import json
from pathlib import Path
import sys


def events(folder):
    summary = json.loads((folder / 'summary.json').read_text(encoding='utf8'))
    assert summary['capture']['source'] == 'direct'
    with (folder / 'signed-xyz.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    series = {}
    for row in rows:
        if row['in_sector'] != '1':
            continue
        slot = (int(row['place']) - 1) // 4
        channel = int(row['channel']) - 1
        angle = round(float(row['angle_deg']) * 100)
        values = list(map(int, row['direct'].split()))
        assert -750 <= angle < 750
        series.setdefault((slot, channel), []).append(
            (int(row['us_from_start']), angle, values))
    assert len(series) == 24
    output = []
    for (slot, channel), samples in series.items():
        if samples[0][0] > 10000:
            output.append((samples[0][0]-8000, slot, channel, -900, 0))
        for i, (us, angle, values) in enumerate(samples):
            output.append((us, slot, channel, angle, len(values), *values))
            until = samples[i+1][0] if i+1 < len(samples) else 60_000_000
            if until - us > 12500:
                for delay in (8000, 56000):
                    if us+delay < until:
                        output.append((us+delay, slot, channel, 1000, 0))
    for us, *fields in sorted(output):
        yield [max(0, us//1000), *fields]


if __name__ == '__main__':
    for event in events(Path(sys.argv[1])):
        print(*event)
