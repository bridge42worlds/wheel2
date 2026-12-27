"""Passive oscillator observations. This module cannot send a command or adjust a clock."""
from collections import OrderedDict
import csv
import io
import statistics
import threading
import time
from typing import NamedTuple

MASK = (1 << 32) - 1
LEADER = 11
KINDS = ("sample", "compute", "air_queue")
MAX_RECORDS = 16000  # > 3000 groups * two events plus 1 Hz at the slowest supported speed


def delta(x, y):
    """Signed modular difference. Comparisons in the fit span at most 120 s."""
    return ((x - y + (1 << 31)) % (1 << 32)) - (1 << 31)


class Mark(NamedTuple):
    seq: int
    kind: int
    group: int
    tick: int
    duration: int
    temp: float | None
    age_ms: int | None
    echo: tuple
    rx: float

    def measurement(self):
        if not self.echo:
            return None
        a, b, c, d = self.echo
        # Offset is LOCAL minus coordinator. B..C is time spent at the
        # coordinator, not round trip latency. No radio slot or clock correction.
        trip = delta(d, a) - delta(c, b)
        offset = delta(delta(a, b) + trip / 2, 0)
        return offset, trip, delta(self.tick, d)


def decode(row, slot, rx):
    if not isinstance(row, list) or len(row) not in (7, 11) or any(type(v) is not int for v in row):
        raise ValueError("clock record")
    seq, kind, group, tick, duration, temp, age, *echo = row
    if (not 1 <= seq <= MASK or not 0 <= kind < len(KINDS) or not 0 <= group <= 3000
            or (kind and not group) or not 0 <= tick <= MASK or not 0 <= duration <= 3000000
            or (kind != 1 and duration) or not -1 <= age <= 3000 or not -600 <= temp <= 1500):
        raise ValueError("clock fields")
    if echo:
        a, b, c, d = echo
        if (slot == LEADER or any(v < 0 or v > MASK for v in echo) or
                not 0 <= delta(c, b) <= delta(d, a) <= 500000 or
                delta(d, a) - delta(c, b) > 16000 or delta(tick, d) < 0):
            raise ValueError("clock echo")
    return Mark(seq, kind, group, tick, duration, None if age < 0 else temp / 10,
                None if age < 0 else age, tuple(echo), rx)


def rate(rows):
    """Median of slopes between low-delay samples ≥30 s apart over the last 120 s."""
    latest = rows[-1].tick
    buckets = {}
    for r in reversed(rows):
        dt = delta(latest, r.tick)
        if dt > 120000000:
            break
        m = r.measurement()
        if not m or m[2] > 1000000:
            continue
        offset, trip, age = m
        a, _, _, d = r.echo
        # Use the exchange midpoint, not the time of a subsequent event.
        x = dt + age + delta(d, a) / 2
        bucket = int(x // 5000000)
        if x <= 120000000 and (bucket not in buckets or trip < buckets[bucket][0]):
            buckets[bucket] = trip, x, offset
    return slope([(x,y) for _,x,y in buckets.values()])


def slope(points):
    slopes = [delta(y1, y2) / ((x2-x1) / 1e6)
              for x1, y1 in points for x2, y2 in points if x2-x1 >= 30000000]
    ppm = round(statistics.median(slopes), 3) if len(points) >= 7 and slopes else None
    return ppm, len(points)


def event(r):
    if not r:
        return None
    return dict(group=r.group, local_us=r.tick, temp_c=r.temp, temp_age_ms=r.age_ms,
                end_us=(r.tick+r.duration) & MASK if r.kind == 1 else None)


def pair_change(start, air):
    """Compare independent echoes from one group, never corrected deadlines."""
    if not start or not air or start.group != air.group:
        return None
    t0, t1 = start.temp, air.temp
    result = dict(group=start.group, temp_delta_c=None if t0 is None or t1 is None else round(t1-t0, 1),
                  delta_us=None, path_bound_us=None)
    a, b = start.measurement(), air.measurement()
    if a and b and max(a[2], b[2]) <= 1000000 and delta(air.echo[3], start.echo[3]) > 0:
        result.update(delta_us=delta(b[0], a[0]), path_bound_us=(a[1]+b[1])/2)
    return result


class Track:
    def __init__(self, agent):
        self.agent = agent
        self.rows = {}
        self.high = self.conflicts = self.groups = 0
        self.compute = self.air = 0
        self.latest = [None] * 3
        self.pair = None
        self.first_temp = None
        self.stamp = 0
        self.done = False

    def push(self, row):
        prior = self.rows.get(row.seq)
        if prior:
            if prior[:-1] != row[:-1]:
                self.conflicts += 1
            return
        if row.seq <= self.high - MAX_RECORDS:
            return
        self.high = max(self.high, row.seq)
        if len(self.rows) >= MAX_RECORDS:
            del self.rows[min(self.rows)]
        self.rows[row.seq] = row
        if not self.latest[row.kind] or self.latest[row.kind].seq < row.seq:
            self.latest[row.kind] = row
        if row.temp is not None and (not self.first_temp or row.seq < self.first_temp.seq):
            self.first_temp = row
        if row.kind:
            pair = pair_change(self.latest[1], self.latest[2])
            if pair:
                self.pair = pair
        self.compute += row.kind == 1
        self.air += row.kind == 2


class Reception(NamedTuple):
    seq: int
    group: int
    phase: int
    tx: int
    local: int
    temp: float | None
    age: int | None
    rx: float


def reception(row, rx):
    if not isinstance(row, list) or len(row) != 7 or any(type(x) is not int for x in row):
        raise ValueError("witness record")
    seq, group, phase, tx, local, temp, age = row
    if not (1 <= seq <= MASK and 0 <= group <= 3000 and 0 <= phase <= 16
            and 0 <= tx <= MASK and 0 <= local <= MASK and -600 <= temp <= 1500
            and -1 <= age <= 3000):
        raise ValueError("witness fields")
    return Reception(seq, group, phase, tx, local, temp/10 if age >= 0 else None,
                     age if age >= 0 else None, rx)


def witness_rate(rows, common=None):
    # One-way delay is positive. Use the low envelope per 5 s. For pairs,
    # use only identical transmissions and the median differential delay.
    last = rows[-1].tx
    buckets = {}
    for r in rows:
        x = delta(last, r.tx)
        if not 0 <= x <= 120000000:
            continue
        if common is not None and r.tx not in common:
            continue
        offset = delta(r.local, r.tx if common is None else common[r.tx])
        buckets.setdefault(x // 5000000, []).append((x, offset))
    points = []
    for group in buckets.values():
        origin = group[0][1]
        group.sort(key=lambda pair: delta(pair[1], origin))
        points.append(group[0 if common is None else len(group)//2])
    return slope(points)


def witnesses(tracks, boards, now):
    refs = []
    motor = next((rows for item, rows in tracks if item["agent"] == 10 and not item["conflicts"]), [])
    common = {r.tx: r.local for r in motor}
    for item, rows in tracks:
        last = rows[-1]
        ppm, points = witness_rate(rows)
        item.update(temp_c=last.temp, temp_age_ms=last.age, age_s=round(max(0., now-last.rx), 2),
                    group=last.group, phase=last.phase, tx_us=last.tx, local_us=last.local,
                    ppm=ppm if not item["conflicts"] else None, points=points,
                    motor_ppm=None, matches=None)
        if item["agent"] != 10 and common and not item["conflicts"]:
            paired = [r for r in rows if r.tx in common and 0 <= delta(last.tx, r.tx) <= 120000000]
            item["matches"] = len(paired)
            if paired and delta(last.tx, paired[-1].tx) <= 3000000 and abs(delta(last.tx, motor[-1].tx)) <= 3000000:
                item["motor_ppm"], _ = witness_rate(rows, common)
        refs.append(item)
    baseline = next((r for r in refs if r["agent"] == 10 and r["ppm"] is not None), None)
    for b in boards:
        b["motor_ppm"] = None
        own = 0. if b["slot"] == LEADER else b["ppm"]
        if not baseline or own is None or b["conflicts"]:
            continue
        tx = b["local_us"] if b["slot"] == LEADER else delta(b["local_us"], b["offset_us"])
        if (abs(delta(tx, baseline["tx_us"])) <= 5000000 and
                (b["done"] or max(b["age_s"], baseline["age_s"]) <= 5)):
            b["motor_ppm"] = round(own-baseline["ppm"], 3)
    return refs


class Watch:
    def __init__(self):
        self.lock = threading.Lock()
        self.runs = OrderedDict()
        self.refs = OrderedDict()  # passive reception alone never selects an active run

    def take_ref(self, agent, role, payload, rx):
        if not isinstance(payload, dict):
            raise ValueError("witness packet")
        run, boot, log = (payload.get(k) for k in ("rev","boot","marks"))
        if (type(agent) is not int or not 1 <= agent <= 255 or role not in ("motor","coil1","coil2")
                or (agent == 10) != (role == "motor") or type(run) is not int or not 1 <= run <= 0x7fffffff
                or type(boot) is not int or not 0 <= boot <= MASK or not isinstance(log,list) or not 1 <= len(log) <= 10):
            raise ValueError("witness header")
        records = [reception(row,rx) for row in log]
        with self.lock:
            if run not in self.refs:
                if len(self.refs) >= 2:
                    self.refs.popitem(last=False)
                self.refs[run] = {}
            t = self.refs[run].setdefault(agent, dict(role=role,boot=boot,high=0,conflicts=0,rows={}))
            if (role,boot) != (t["role"],t["boot"]):
                # A reboot changes the origin. Invalidate comparison for this run.
                t["conflicts"] += 1
                return
            rows = t["rows"]
            for r in reversed(records):
                if r.seq in rows:
                    t["conflicts"] += int(rows[r.seq][:-1] != r[:-1])
                    continue
                if r.seq <= t["high"]-MAX_RECORDS:
                    continue
                if len(rows) >= MAX_RECORDS:
                    del rows[min(rows)]
                rows[r.seq] = r
                t["high"] = max(t["high"],r.seq)

    def export_refs(self, run):
        with self.lock:
            if run not in self.refs:
                raise KeyError(run)
            tracks = [(a,t["role"],t["boot"],list(t["rows"].values()))
                      for a,t in self.refs[run].items()]
            leader = self.runs.get(run,{}).get(LEADER)
            events = {(r.group,r.kind):r.tick for r in leader.rows.values() if r.kind} if leader else {}
        motor = {r.tx:r.local for a,_,_,rows in tracks if a == 10 for r in rows}
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow("run agent role boot seq group phase leader_tx_us local_rx_us motor_rx_us "
                        "temp_c temp_age_ms leader_compute_us leader_air_queue_us rx_unix_s".split())
        for agent,role,boot,rows in sorted(tracks):
            for r in sorted(rows):
                writer.writerow([run,agent,role,boot,r.seq,r.group,r.phase,r.tx,r.local,motor.get(r.tx),
                                 r.temp,r.age,events.get((r.group,1)),events.get((r.group,2)),r.rx])
        return out.getvalue().encode("utf-8")

    def take(self, agent, packet, rx):
        bw = packet.get("bw")
        if not isinstance(bw, dict) or "clk" not in bw:
            return
        dual, run, log = bw.get("dual"), bw.get("rev"), bw["clk"]
        slot = dual.get("slot") if isinstance(dual, dict) else None
        groups = dual.get("groups", 0) if isinstance(dual, dict) else None
        if (type(agent) is not int or not 1 <= agent <= 255 or type(run) is not int
                or not 1 <= run <= 0x7fffffff or type(slot) is not int or not 0 <= slot <= LEADER
                or type(groups) is not int or not 0 <= groups <= 3000
                or not isinstance(log, list) or not 1 <= len(log) <= 12):
            raise ValueError("clock header")
        records = [decode(row, slot, rx) for row in log]
        with self.lock:
            if run not in self.runs:
                if len(self.runs) >= 2:
                    self.runs.popitem(last=False)
                self.runs[run] = {}
            members = self.runs[run]
            if any((i == slot) != (t.agent == agent) for i, t in members.items()):
                raise ValueError("clock slot collision")
            track = members.setdefault(slot, Track(agent))
            for r in reversed(records):
                track.push(r)
            track.groups = max(track.groups, groups)
            track.done |= dual.get("done") is True
            track.stamp = max(track.stamp, rx)

    def snapshot(self, run=None, now=None):
        now = time.time() if now is None else now
        with self.lock:
            run = run or next(reversed(self.runs), None)
            tracks = self.runs.get(run, {})
            observers = []
            for agent, t in sorted(self.refs.get(run, {}).items()):
                high, rows = t["high"], t["rows"]
                observers.append((dict(agent=agent,role=t["role"],gaps=high-len(rows),
                                       conflicts=t["conflicts"],records=len(rows)),
                                  [rows[i] for i in range(max(1,high-255),high+1) if i in rows]))
            samples = []
            for slot, t in sorted(tracks.items()):
                # 120 s with at most two events per turn plus 1 Hz. Keep the
                # lock short, compute statistics outside the receiver thread.
                rows = [t.rows[k] for k in range(max(1,t.high-767),t.high+1) if k in t.rows]
                samples.append((slot, rows, dict(
                    agent=t.agent, slot=slot, age_s=round(max(0., now-t.stamp), 2),
                    done=t.done, gaps=t.high-len(t.rows), conflicts=t.conflicts,
                    groups=t.groups, computes=t.compute, airs=t.air,
                    first_c=t.first_temp.temp if t.first_temp else None,
                    change=t.pair, compute=event(t.latest[1]), air=event(t.latest[2]))))
        boards = []
        for slot, rows, item in samples:
            last = rows[-1]
            ref = slot == LEADER
            m = last.measurement()
            fresh = bool(m and m[2] <= 1000000)
            ppm, points = rate(rows) if not ref and fresh else (None, 0)
            item.update(local_us=last.tick, temp_c=last.temp, temp_age_ms=last.age_ms,
                        offset_us=m[0] if fresh else None, rtt_us=m[1] if m else None,
                        echo_age_us=m[2] if m else None, points=points, ppm=ppm, median_ppm=None)
            item["warming_c"] = (round(last.temp-item["first_c"], 1)
                                 if last.temp is not None and item["first_c"] is not None else None)
            boards.append(item)
        if (len(boards) == 12 and (all(b["age_s"] <= 5 for b in boards) or all(b["done"] for b in boards))
                and all(b["ppm"] is not None for b in boards[:-1])):
            relative = [b["ppm"] for b in boards[:-1]] + [0.]
            center = statistics.median(relative)
            for b, v in zip(boards, relative):
                b["median_ppm"] = round(v-center, 3)
        refs = witnesses(observers, boards, now)
        return dict(run=run, leader=LEADER, boards=boards, references=refs)

    def export(self, run):
        with self.lock:
            if run not in self.runs:
                raise KeyError(run)
            tracks = [(s, t.agent, list(t.rows.values())) for s, t in self.runs[run].items()]
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow("run slot agent seq event group local_us compute_end_us duration_us temp_c temp_age_ms "
                        "a_local_us b_leader_us c_leader_us d_local_us local_minus_leader_us rtt_us "
                        "echo_age_us rx_unix_s".split())
        for slot, agent, rows in sorted(tracks):
            for r in sorted(rows):
                m = r.measurement()
                writer.writerow([run,slot,agent,r.seq,KINDS[r.kind],r.group,r.tick,
                                 (r.tick+r.duration)&MASK if r.kind==1 else None,
                                 r.duration if r.kind==1 else None,r.temp,r.age_ms,
                                 *(r.echo or (None,)*4),*(m or (None,)*3),r.rx])
        return out.getvalue().encode("utf-8")


watch = Watch()
