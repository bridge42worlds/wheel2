"""Wheel 1, BMI calibration streams only. No actuation or automatic start."""
import math
import statistics
import time

import bmi_cal
from bmi_layout import WHEEL1

MAX_AGE = 2.25  # reports every second, plus delivery jitter
SOURCE = "bmi-cal2"
LAG = 3  # 187.5 ms at 16 Hz; a 75 rpm chord spans about 84 degrees.


def chord_rate(first, last):
    elapsed = last[0] - first[0]
    if not LAG*54000 <= elapsed <= LAG*71000:
        raise ValueError("sampling")
    half_chord = math.dist(first[1:], last[1:])/8192
    if half_chord > .95:
        raise ValueError("chord")
    return 60e6*math.asin(half_chord)/(math.pi*elapsed)


def channel_rates(points, isolated=None):
    """Isolate one unusable chord per board snapshot; require all four axes triples."""
    rates = []
    discarded = 0
    for q in points:
        samples = []
        for first,last in zip(q,q[LAG:]):
            try:
                samples.append(chord_rate(first,last))
            except ValueError as exc:
                if str(exc) != "chord" or discarded:
                    raise
                discarded += 1
                if isolated is not None:
                    isolated.append(dict(channel=len(rates)+1, first_us=first[0], last_us=last[0]))
        rates.append(statistics.median(samples))
    return rates


def channels(packet, isolated=None):
    mask, errors, frames = bmi_cal.decode(packet)
    if mask != 15 or len(frames) < 13:
        raise ValueError("incomplete")
    points = []
    for index in range(4):
        q = [points[index] for points, _, _ in frames]
        if any(not 54000 <= b[0]-a[0] <= 71000 for a,b in zip(q,q[1:])):
            raise ValueError("sampling")
        if any(math.hypot(*v[1:]) > 2.5*4096 for v in q):
            raise ValueError("acceleration")
        # At constant speed the fixed centripetal term and bias cancel.
        # For gravity rotating through theta, chord / g = 2 sin(theta / 2).
        points.append(q)
    rates = channel_rates(points, isolated)
    rpm = statistics.median(rates)
    if max(rates)-min(rates) > max(2.0, rpm*.12):
        raise ValueError("disagreement")
    return rpm, errors, frames[-1][0][0][0]


class Rim:
    """Called under the server lock, using only fresh registered live packets."""
    def __init__(self):
        self.rows = {}
        self.fault = 0
        self.history = {}
        self.clocks = {}
        self.last_isolated = {}

    def _sync(self, agent, bc):
        _, _, frames = bmi_cal.decode(bc)
        _, group, offset = frames[-1]
        prior = self.clocks.get(agent)
        discontinuity = prior and (prior[0] != group or abs(prior[1]-offset)>50000)
        if discontinuity and prior[0]:
            self.fault += 1
        if not group or discontinuity:
            self.history.pop(agent, None)
        self.clocks[agent] = group, offset
        if group:
            h = self.history.setdefault(agent, {})
            # Two successive ring snapshots overlap. Each encodes times in
            # 32 us units relative to a different origin. Reuse the sample
            # only when all four raw triples match within that quantization.
            last = max(h, default=-1)
            for points,_,_ in frames:
                stamp = points[0][0]
                if h and stamp <= last+32:
                    old = min(h, key=lambda t:abs(t-stamp))
                    if abs(old-stamp)<=32 and all(a[1:]==b[1:] for a,b in zip(h[old],points)):
                        continue
                h[stamp] = points
            cutoff = max(h)-4000000
            self.history[agent] = {t:v for t,v in h.items() if t>=cutoff}

    def aligned(self):
        """Compare the same second on the leader's clock, never by packet arrival."""
        groups = {self.clocks.get(i,(0,0))[0] for i in WHEEL1}
        if len(groups) != 1 or 0 in groups:
            return dict(state="need_sync", groups={
                i: self.clocks.get(i, (0, 0))[0] for i in sorted(WHEEL1)
            })
        if any(not self.history.get(i) for i in WHEEL1):
            return dict(state="incomplete")
        ends = [max(self.history[i])+self.clocks[i][1] for i in WHEEL1]
        if max(ends)-min(ends) > 1250000:
            return dict(state="stale")
        end = min(ends)
        rates = {}
        for i in sorted(WHEEL1):
            h, off = self.history[i], self.clocks[i][1]
            times = sorted(h)
            first = min(range(len(times)), key=lambda j:abs(times[j]+off-(end-1000000)))
            selected = times[first:first+17]
            if (len(selected)!=17 or abs(selected[-1]+off-end)>35000 or
                    abs(selected[0]+off-end+1000000)>35000 or
                    any(not 54000 <= b-a <= 71000 for a,b in zip(selected, selected[1:]))):
                return dict(state="incomplete")
            try:
                values = channel_rates([[h[t][ch] for t in selected] for ch in range(4)])
            except ValueError:
                return dict(state="invalid")
            rates[i] = round(statistics.median(values),3)
        return dict(state="matched", group=next(iter(groups)), end_us=end, rates=rates,
                    spread=round(max(rates.values())-min(rates.values()),3))

    def take(self, agent, packet, now):
        if agent not in WHEEL1:
            return
        prev = self.rows.get(agent)
        if packet.get("fw") not in (SOURCE, "bmi-cal3","bmi-cal-air1","bmi-cal-air2"):
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            if self.rows.pop(agent, None):
                self.fault += 1
            return
        try:
            isolated = []
            rpm, errors, stamp = channels(packet.get("bc"), isolated)
            if prev and stamp == prev[1]:
                return  # replay cannot refresh the watchdog
            if prev and (stamp < prev[1] or errors != prev[2] or now-prev[0] > MAX_AGE):
                self.fault += 1
                self.history.pop(agent,None)
            self._sync(agent,packet["bc"])
            if isolated:
                self.last_isolated[agent] = isolated[0]
            self.rows[agent] = (now,stamp,errors,rpm)
        except (TypeError,ValueError,OverflowError):
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            self.fault += 1
            self.rows[agent] = (now,0,None,None)

    def read(self, now=None):
        if not self.rows:
            return None
        now = time.monotonic() if now is None else now
        rates = [v for t,_,_,v in self.rows.values() if v is not None and 0 <= now-t <= MAX_AGE]
        result = dict(source=SOURCE, count=len(rates), fault=self.fault, rpm=None, reason=None)
        result["last_isolated"] = self.last_isolated.copy()
        if len(rates) != len(WHEEL1):
            result['reason'] = 'incomplete'
            return result
        aligned = result['aligned'] = self.aligned()
        # Keep the most recent estimates for overspeed and for the regulator.
        # Only the between-board residual is evaluated on a shared time interval.
        rpm = statistics.median(rates)
        result['peak_rpm'] = max(rates)
        result['board_rpm'] = {i: round(row[3],3) for i,row in self.rows.items()}
        result['raw_spread'] = round(max(rates)-min(rates), 3)
        if aligned["state"] == "matched":
            result['spread'] = aligned["spread"]
            reference = statistics.median(aligned["rates"].values())
        elif any(group for group,_ in self.clocks.values()):
            result['reason'] = "invalid_measurement" if aligned["state"]=="invalid" else "clock"
            return result
        else:
            result['spread'] = result['raw_spread']
            reference = rpm
        if result['spread'] > max(3.,reference*.25):
            result['reason'] = 'disagreement'
        else:
            result['rpm'] = 0. if max(rates)<0.9 else round(rpm,3)
        return result


rim = Rim()


class StepMeter:
    """Read-only wheel 1 measurements. Never authorizes motion or changes the guard."""
    SETTLE = 10.0
    ROUNDS = 3

    def __init__(self):
        self.last = None
        self.history = []
        self.reset("idle")

    def reset(self, state):
        self.state = state
        self.step = None
        self.samples = []
        self.seen = {}

    def observe(self, motor, swap, source, now):
        if self.last is not None and not 0 < now-self.last <= MAX_AGE:
            self.reset("gap")
        self.last = now
        if not isinstance(motor, dict) or not motor.get("ok") or motor.get("wdf"):
            return self.reset("unavailable")
        bridge = "b" if swap else "a"
        fields = motor.get(bridge)
        if not isinstance(fields, list) or len(fields) != 3 or any(type(x) != int for x in fields):
            return self.reset("unavailable")
        target, actual, state = fields
        if not target or actual != target or state != 2:
            return self.reset("ramping" if target else "idle")
        key = (bridge, actual, source.fault)
        if key != self.step:
            self.reset("settling")
            self.step, self.start = key, now
        if now-self.start < self.SETTLE:
            return
        report = source.read(now)
        if not report or report["rpm"] is None or not report["rpm"]:
            return self.reset("invalid")
        if self.state == "measured":
            return
        self.state = "measuring"
        # Exclude packets whose acquisition spans the settling interval.
        # Count a round only after every board has provided a new packet.
        if any(row[0] < self.start+self.SETTLE+1.1 or row[1] == self.seen.get(i)
               for i,row in source.rows.items()):
            return
        self.seen = {i: row[1] for i,row in source.rows.items()}
        self.samples.append(report["rpm"])
        if len(self.samples) == self.ROUNDS:
            self.state = "measured"
            self.history.append(dict(bridge=bridge, pwm_pct=actual/10,
                                     mean_rpm=round(statistics.mean(self.samples),3),
                                     min_rpm=min(self.samples), max_rpm=max(self.samples),
                                     elapsed_s=round(now-self.start,2)))
            self.history = self.history[-32:]

    def brief(self, now):
        fresh = self.last is not None and 0 <= now-self.last <= MAX_AGE
        return dict(state=self.state if fresh else "unavailable",
                    wait_s=self.SETTLE, rounds=len(self.samples) if fresh else 0,
                    required=self.ROUNDS, history=list(self.history))


steps = StepMeter()
