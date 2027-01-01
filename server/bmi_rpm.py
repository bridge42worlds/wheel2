"""Wheel, BMI calibration streams only. No actuation or automatic start."""
import math
import statistics
import time

import bmi_cal
from bmi_layout import WHEEL1, WHEEL1_TACH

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


def ramp_agreement(points, limit):
    """Compare simultaneous residuals only if all channels show a rising trend."""
    rows=[[chord_rate(a,b) for a,b in zip(q,q[LAG:])] for q in points]
    if any(statistics.median(row[-5:])-statistics.median(row[:5])<=3 for row in rows):
        return False
    common=[statistics.median(column) for column in zip(*rows)]
    offsets=[statistics.median(x-y for x,y in zip(row,common)) for row in rows]
    means=[statistics.mean(row) for row in rows]
    return max(offsets)-min(offsets)<=limit and max(means)-min(means)<=limit


def channels(packet, isolated=None, suspect=None):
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
    limit=max(2.0,rpm*.12)
    if max(rates)-min(rates)>limit and not ramp_agreement(points,limit):
        if suspect is None:raise ValueError("disagreement")
        suspect.append(max(rates))
    return rpm, errors, frames[-1][0][0][0]


class Rim:
    """Called under the server lock, using only fresh registered live packets."""
    def __init__(self, ids=WHEEL1):
        self.ids = frozenset(ids)
        self.rows = {}
        self.cooling = set()
        self.modern = set()
        self.fault = 0
        self.history = {}
        self.clocks = {}
        self.last_isolated = {}
        self.suspect = {}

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

    def aligned(self, ids=None):
        """Compare the same second on the leader's clock, never by packet arrival."""
        ids = self.ids if ids is None else ids
        groups = {self.clocks.get(i,(0,0))[0] for i in ids}
        if len(groups) != 1 or 0 in groups:
            return dict(state="need_sync", groups={
                i: self.clocks.get(i, (0, 0))[0] for i in sorted(ids)
            })
        if any(not self.history.get(i) for i in ids):
            return dict(state="incomplete")
        ends = [max(self.history[i])+self.clocks[i][1] for i in ids]
        if max(ends)-min(ends) > 1250000:
            return dict(state="stale")
        end = min(ends)
        rates = {}
        for i in sorted(ids):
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
        if agent not in self.ids:
            return
        modern=packet.get("fw") in ("bmi-cal-air3","mpu-cal-air3","bmi-cal-air4","mpu-cal-air4","bmi-cal-air5","mpu-cal-air5")
        (self.modern.add if modern else self.modern.discard)(agent)
        data=packet.get("bc")
        restarting=modern and isinstance(data,list) and len(data)==6 and (
            data[3]==0 and any(g for g,_ in self.clocks.values()) or
            isinstance(data[5],str) and len(data[5])<13*64)
        if modern and (packet.get("cool")==1 or restarting):
            if packet.get("cool")==1:self.cooling.add(agent)
            self.rows.pop(agent,None)
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            return
        self.cooling.discard(agent)
        prev = self.rows.get(agent)
        if modern and prev and now-prev[0]>MAX_AGE:
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            prev=None
        if modern and prev and isinstance(data,list) and len(data)==6 and type(data[2])==int and data[2]<prev[1]-2_000_000:
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            prev=None
        if packet.get("fw") not in (SOURCE, "bmi-cal3","bmi-cal-air1","bmi-cal-air2","bmi-cal-air3","mpu-cal-air3","bmi-cal-air4","mpu-cal-air4","bmi-cal-air5","mpu-cal-air5"):
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            if self.rows.pop(agent, None):
                self.fault += 1
            return
        try:
            isolated = []
            suspect=[]
            rpm, errors, stamp = channels(data, isolated, suspect if modern else None)
            if prev and stamp == prev[1]:
                return  # replay cannot refresh the watchdog
            if prev and (stamp < prev[1] or errors != prev[2] or now-prev[0] > MAX_AGE):
                self.fault += 1
                self.history.pop(agent,None)
            self._sync(agent,packet["bc"])
            if suspect:
                # Retain the individual peaks of excluded boards. On K1 up to
                # three can be excluded if the independent gyro agrees at read().
                other=[i for i in self.suspect if
                        i!=agent and i in self.rows and now-self.rows[i][0]<=MAX_AGE
                        and self.rows[i][3] is not None]
                if (not prev or not data[3] or len(other)>=3 or
                        (other and (self.ids!=WHEEL1 or max([suspect[0],*(self.suspect[i] for i in other)])>=80))):
                    raise ValueError("multiple or unsynchronized disagreements")
                self.suspect[agent]=suspect[0]
            else:
                self.suspect.pop(agent,None)
            if isolated:
                self.last_isolated[agent] = isolated[0]
            self.rows[agent] = (now,stamp,errors,rpm)
        except (TypeError,ValueError,OverflowError):
            self.history.pop(agent,None)
            self.clocks.pop(agent,None)
            self.fault += 1
            self.rows[agent] = (now,0,None,None)

    def read(self, now=None, *, tachometers=()):
        if not self.rows:
            return None
        now = time.monotonic() if now is None else now
        fresh={i:v for i,(t,_,_,v) in self.rows.items() if v is not None and 0 <= now-t <= MAX_AGE}
        excluded=set(fresh).intersection(self.suspect)
        ids=set(fresh)-excluded
        if self.modern==self.ids and ids and all(self.history.get(i) for i in ids):
            ends={i:max(self.history[i])+self.clocks[i][1] for i in ids}
            slow={i for i in ids if max(ends.values())-ends[i]>1250000}
            if slow and (len(ids-slow)>=5 or (self.ids==WHEEL1 and len(ids-slow)>=3)):
                ids-=slow
        rates=[fresh[i] for i in ids]
        result = dict(source=SOURCE, count=len(rates), fault=self.fault, rpm=None, reason=None)
        result["last_isolated"] = self.last_isolated.copy()
        result.update(missing=sorted(self.ids-ids),cooling=sorted(self.cooling))
        reduced=self.ids==WHEEL1 and 3<=len(ids)<=4
        degraded=(len(ids)==5 or reduced) and len(self.ids)==6 and self.modern==self.ids
        if excluded:result["disagreeing"]=sorted(excluded)
        if not degraded and len(rates) != len(self.ids):
            result['reason'] = 'incomplete'
            return result
        aligned = result['aligned'] = self.aligned(ids)
        # Keep the most recent estimates for overspeed and for the regulator.
        # Only the between-board residual is evaluated on a shared time interval.
        rpm = statistics.median(rates)
        result['peak_rpm'] = max([*fresh.values(),*(self.suspect[i] for i in excluded)])
        result['board_rpm'] = {i: round(row[3],3) for i,row in self.rows.items() if i in ids}
        result['raw_spread'] = round(max(rates)-min(rates), 3)
        if aligned["state"] == "matched":
            result['spread'] = aligned["spread"]
            reference = statistics.median(aligned["rates"].values())
        elif degraded or any(group for group,_ in self.clocks.values()):
            result['reason'] = "invalid_measurement" if aligned["state"]=="invalid" else "clock"
            return result
        else:
            result['spread'] = result['raw_spread']
            reference = rpm
        if result['spread'] > max(3.,reference*.25):
            result['reason'] = 'disagreement'
            return result
        if reduced:
            meters=[t for t in tachometers if t.get('id')==WHEEL1_TACH and not t.get('coil')]
            t=meters[0] if len(meters)==1 else {}
            gyro,period=t.get('gyro'),t.get('period')
            if (not t.get('ready') or t.get('errors')!=0 or not 0<=time.time()-t.get('at',0)<1.5
                    or gyro is None or not math.isfinite(gyro) or gyro<0
                    or (period is not None and (not math.isfinite(period) or period<=0))):
                result['reason']='Нет свежего подтверждения №29'
                return result
            result['peak_rpm']=max(result['peak_rpm'],gyro,period or 0)
            if abs(gyro-rpm)>max(3.,rpm*.12) or (period is not None and abs(period-rpm)>max(3.,rpm*.12)):
                result['reason']='Расхождение с №29'
                return result
            result['verified_tach']=WHEEL1_TACH
        result['rpm'] = 0. if max(rates)<0.9 else round(rpm,3)
        return result


rim = Rim()
second = Rim(())


def set_second(rows):
    global second
    ids = {a for a, _, _ in rows}
    if ids & WHEEL1 or len(ids)!=6:
        ids = set()
    if ids != second.ids:
        second = Rim(ids)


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
