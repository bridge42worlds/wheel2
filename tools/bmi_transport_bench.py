"""Stationary bmi-sim12 radio comparison. Six rim boards, no bridge or table capture."""
import argparse
import json
import socket
import sys
import time

import bmi_sim as sim
from bmi_sim_report import reconstruct

MODES = ('N1', 'N2', 'U1', 'U2')
SCHEDULE = 30


def snapshot(mode, baseline=None):
    boards = sim.check_targets()  # Registry, firmware agreement, age, role, run and OTA.
    for i, a in boards.items():
        b, v = a['p3']['bw'], a['values']
        if (a['fw'] != 'bmi-sim12' or not 0 <= time.time()-a['p3']['t'] <= 5
                or b['radio_v'] != 1 or (mode.startswith('N') and b['now_v'] != 2)):
            raise RuntimeError(f'#{i} missing recent bmi-sim12 telemetry for {mode}')
        if b['fault'] or not v['temp'] < 65:
            raise RuntimeError(f"#{i} fault={b['fault']} temp={v['temp']}")
        if baseline is None:
            air = b['air']
            if v['heap'] < 48000 or (b['rev'] and (
                    b['armed'] < b['target'] or air['rev'] != b['rev']
                    or air['sent']+air['failed'] < b['target']-1)):
                raise RuntimeError(f'#{i} busy or low memory')
        else:
            old = baseline[i]
            if (old['ip'] != a['ip'] or old['rbt'] != a['rbt']
                    or v['ms'] < old['values']['ms']):
                raise RuntimeError(f'#{i} changed address or restarted')
    return boards


def completed(b):
    return b['air']['sent'] + b['air']['failed']


def remember(history, b):
    # Keep the latest sample and one checkpoint per ~128 completed turns.
    # Preserve an earlier sample if replacing it would leave a gap in the ring.
    end = completed(b)
    previous = completed(history[-1]) if history else 0
    if not previous <= end <= previous+256:
        raise ValueError('incomplete rolling telemetry')
    saved = completed(history[-2]) if len(history) >= 2 else 0
    if history and (end == previous or (previous-saved < 128 and end-saved <= 256)):
        history.pop()
    history.append(b)


def report(boards, baseline, turns, mode, history):
    sent = heard = (1 << turns)-1
    collective = mode.endswith('1')
    rows = {}
    for i, a in boards.items():
        b, old = a['p3']['bw'], baseline[i]['p3']['bw']
        air = b['air']
        h, s = reconstruct(b, history[i][:-1])  # The last sample is b itself.
        sent &= s
        heard &= h
        rows[i] = dict(windows=sum(b['ok']), sent=air['sent'], failed=air['failed'],
                       heard=air['heard_all'] if collective else None,
                       errors=air['errors'], peak_ms=air['peak_ms'],
                       now_drop=b['now_drop']-old['now_drop'],
                       now_fail=b['now_fail']-old['now_fail'])
    return dict(expected_windows=24*(turns+1), windows=sum(r['windows'] for r in rows.values()),
                all_sent=sent.bit_count(), all_heard=heard.bit_count() if collective else None,
                boards=rows)


def run(mode, direction, turns=74):
    if (mode not in MODES or direction not in sim.DIRECTIONS or type(turns) is not int
            or not 1 <= turns <= 3000):
        raise ValueError('Expected mode, direction and 1..3000 turns')
    slots = sim.slot_maps(direction)
    history = {i: [] for i, _ in slots}
    before = snapshot(mode)
    rev = int(time.time())
    if any(a['p3']['bw']['rev'] == rev for a in before.values()):
        raise RuntimeError('Revision in use')
    epoch = time.monotonic()+8
    deadline = epoch+(turns+3)*sim.PERIOD+8
    peak = max(a['values']['temp'] for a in before.values())
    warned = False
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
        try:
            # Same epoch, three attempts and per-board delay as bmi_sim.run.
            for _ in range(3):
                for slot, (i, code) in enumerate(slots):
                    delay = round((epoch-time.monotonic())*1000)
                    if not 6500 <= delay <= 20000:
                        raise RuntimeError('Missed setup deadline')
                    cmd = f'BWS2 {i} {rev} {slot} {delay} {turns} {SCHEDULE} {code} {mode}'
                    tx.sendto(cmd.encode(), (before[i]['ip'], 5007))
                time.sleep(.09)
            while time.monotonic() < deadline:
                time.sleep(1)
                current = snapshot(mode, before)
                peak = max(peak, *(a['values']['temp'] for a in current.values()))
                if peak >= 60 and not warned:
                    print(f'Temperature warning: {peak} C', file=sys.stderr)
                    warned = True
                done = True
                for i, code in slots:
                    b = current[i]['p3']['bw']
                    if b['rev'] != rev:
                        if time.monotonic() >= epoch:
                            raise RuntimeError(f'#{i} missing revision {rev}')
                        done = False
                        continue
                    if (b['radio'] != mode or str(b['map']) != code or b['target'] != turns+1):
                        raise RuntimeError(f'#{i} wrong mode, map or turn count')
                    air = b['air']
                    if air['rev'] == rev:
                        remember(history[i], b)
                    done &= (b['armed'] == turns+1 and air['rev'] == rev
                             and air['rounds'] == turns and completed(b) == turns)
                if done:
                    return dict(revision=rev, mode=mode, direction=direction, turns=turns,
                                schedule=SCHEDULE, temp_max=peak,
                                **report(current, before, turns, mode, history))
            raise RuntimeError('Incomplete final telemetry')
        except (Exception, KeyboardInterrupt):
            # Only stop acquisition on these six rim agents. No motor or bridge commands.
            for i, _ in slots:
                try:
                    tx.sendto(f'BW1 {i} 0'.encode(), (before[i]['ip'], 5007))
                except OSError:
                    pass
            print('Requested rim stop. Check status on the monitor.', file=sys.stderr)
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', required=True, choices=MODES)
    parser.add_argument('--direction', required=True, choices=sim.DIRECTIONS)
    parser.add_argument('--turns', type=int, default=74, help='1..3000, plus one warm-up')
    args = parser.parse_args()
    print(json.dumps(run(args.mode, args.direction, args.turns), allow_nan=False))
