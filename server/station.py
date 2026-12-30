"""Compact, read-only telemetry for the working console. Locations are local metadata."""
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import bmi_cal
import static_four
from bmi_layout import CHANNELS, WHEEL1, available_layouts, wheel_inventory

PRIMARY = 8
SEEN = 5
DEFAULT = [dict(kind=k,agent=None,names=list(v)) for k,v in static_four.LABELS.items()]


def validate(groups, *, reading=False):
    if not isinstance(groups, list) or len(groups) > 28:
        raise ValueError("Проверьте список ячеек")
    used = {PRIMARY, *WHEEL1}
    if not reading:
        used.update(a for a, _, _ in available_layouts()["2"].get("from_supply", ()))
    result = []
    for item in groups:
        if not isinstance(item, dict) or item.get("kind") not in (*static_four.LABELS,"single"):
            raise ValueError("Выберите тип подключения")
        agent, names = item.get("agent"), item.get("names")
        if agent is not None:
            if type(agent) is not int or not 1 <= agent <= 65535 or agent in used:
                raise ValueError("Номер занят или неверен. Проверьте привязку к колесу и статике")
            used.add(agent)
        if (not isinstance(names, list) or len(names) != len(static_four.LABELS.get(item['kind'],('S',)))
                or any(not isinstance(n, str) or not 1 <= len(n.strip()) <= 48 for n in names)):
            raise ValueError("У каждой точки должно быть название до 48 символов")
        result.append(dict(agent=agent, kind=item["kind"], names=[n.strip() for n in names]))
    return result


def read_groups(directory):
    try:
        saved=validate(json.loads((Path(directory)/"static-positions.json").read_text(encoding="utf8")),
                       reading=True)
        return saved
    except FileNotFoundError:
        return validate(DEFAULT)


def save_groups(directory, groups):
    groups = validate(groups)
    target = Path(directory)/"static-positions.json"
    with NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf8") as stream:
        temp = Path(stream.name)
        json.dump(groups, stream, ensure_ascii=False, indent=2)
    try:
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return groups


def four(packet):
    """Latest packet only, in hardware channel order. BMI_CAL uses ±8 g."""
    try:
        mask, errors, rows = bmi_cal.decode(packet.get("bc"))
    except (ValueError, TypeError, OverflowError):
        return None
    out = [None]*4
    if mask == 15 and rows:
        for i in range(4):
            # Mean of per-sample magnitudes. This is not the witness's vertical component.
            out[i] = round(sum(math.hypot(*r[0][i][1:]) for r in rows) / (len(rows)*4096), 6)
    return dict(mask=mask, errors=errors, g=out, n=len(rows))


def witness(sensor, now):
    age = sensor.get("age")
    live = age is not None and age < 10
    last = sensor.get("last") or {}
    valid = (live and not last.get("gap") and not last.get("sat")
             and now-(last.get("t1") or 0) < 20)
    mean = last.get("mean") if valid else None
    sd = last.get("sd") if valid else None
    base = sensor.get("base") or {}
    dc = base.get("dc") if base.get("fits") else None
    return dict(agent=sensor["id"], live=live, age=age, text=sensor.get("text"),
                status=sensor.get("status"), time=last.get("t1"), hz=sensor.get("hz"),
                g=mean[0]/1e6 if mean and mean[0] is not None else None,
                sd=sd[0] if sd else None, baseline=bool(dc),
                delta=round(mean[0]-dc[0], 2) if mean and mean[0] is not None and dc else None)


def exchange(agents):
    """Intersection, never the minimum of six independent success counters."""
    packets = [a["bw"] or {} for a in agents]
    revisions = {p.get("rev") for p in packets}
    if len(packets) != 6 or len(revisions) != 1 or not packets[0].get("rev"):
        return None
    air = [p.get("air") or {} for p in packets]
    if any(a.get("rev") != packets[0]["rev"] for a in air):
        return None
    ends = [a.get("sent", 0)+a.get("failed", 0) for a in air]
    end = min(ends)
    start = max(0, max(ends)-256)
    out = dict(turns=end, sample=max(0, end-start), sent=None, heard=None, total=None)
    if (end and len(set(ends)) == 1 and
            len({(a.get("rounds"), a.get("hash"), a.get("total")) for a in air}) == 1):
        # Older firmware also reports 0 while waiting for missing DATA.
        total = air[0].get("total")
        if total or (total == 0 and all(a.get("assembled") for a in air)):
            out["total"] = total
    if end <= start:
        return out
    for key in ("sent", "heard"):
        masks = [p.get(key+"_bits", "") for p in packets]
        if not all(isinstance(m, str) and len(m)==64 and all(c in "0123456789abcdefABCDEF" for c in m)
                   for m in masks):
            continue
        words = [0xffffffff]*8
        for mask in masks:
            for i in range(8):
                words[i] &= int(mask[8*i:8*i+8], 16)
        out[key] = sum((words[(i//32)%8] >> (i%32)) & 1 for i in range(start, end))
    return out


def snapshot(directory, boards, sensors, now):
    layouts, declared_models = wheel_inventory()
    rows = [m.get("from_supply", []) for m in layouts.values()]
    moving = {a for row in rows for a, _, _ in row}
    sources = {a["id"]: a for a in boards.values() if a.get("registered") and a.get("id")}
    fixed = {s["id"]: witness(s, now) for s in sensors if s.get("id")}
    groups = [g for g in read_groups(directory) if g["agent"] not in moving]
    for agent in moving:
        fixed.pop(agent, None)
    # Never treat calibration traffic from a moving wheel as static.
    cells = []
    for group in groups:
        agent = group["agent"]
        a = sources.get(agent, {})
        p = a.get("p3") or {}
        data = None
        if group["kind"] == "single":
            data = fixed.pop(agent, None)
        elif group["kind"]=="bmi" and now - p.get("t", 0) < SEEN and a.get("fw") in bmi_cal.CAL_VERSIONS:
            data = four(p)
        cells.append(dict(**group, data=data))
    primary = fixed.pop(PRIMARY, dict(agent=PRIMARY, live=False))
    agents, agents2 = [_wheel_agents(row, sources, now) for row in rows]
    windows = bmi_cal.windows(directory, boards, layouts=layouts, declared_models=declared_models)
    profiles, recommendations = {}, {}
    for name, number in windows["profile_wheels"].items():
        report = windows["advice"].get(name)
        if not number or not report:
            continue
        if number == 1 and report.get("ready"):
            profiles[name] = windows["directions"][name]
        # Show the latest saved calibration even if it is diagnostic only.
        # Never substitute the speed of an older, better-looking profile.
        if str(number) not in recommendations:
            brief = {k:report[k] for k in ("rpm","ready","within_speed","error","reason") if k in report}
            gaps = sum(e["overlap_deg"] < 0 for e in report.get("edges", []))
            recommendations[str(number)] = dict(brief, profile=name, gaps=gaps,
                sensor_model=windows["profile_models"][name],
                direction=windows["directions"][name], moves=len(report.get("moves", [])))
    return dict(agents=agents, agents2=agents2, primary=primary, cells=cells, exchange=exchange(agents),
                others=list(fixed.values()), recommendations=recommendations,
                profiles=profiles, wheel_models=windows["wheel_models"], timestamp=now)


def magnetic_sample(packet, received):
    """Validate the independent, slow MLX90393 stream. Times on the board wrap at 2**32 ms."""
    def integer(x, lo, hi):
        return type(x) is int and lo <= x <= hi

    def number(x):
        return type(x) in (float, int) and -50000 <= x <= 50000

    raw, ut = packet.get("raw"), packet.get("ut")
    if not (isinstance(raw, list) and len(raw) == 3 and all(integer(x, -32768, 32767) for x in raw)
            and isinstance(ut, list) and len(ut) == 3 and all(map(number, ut))
            and number(packet.get("temp")) and integer(packet.get("gain"), 0, 7)
            and integer(packet.get("addr"), 12, 15)
            and all(integer(packet.get(k), 0, 0xffffffff) for k in ("at", "ms"))):
        return None
    delay = (packet["ms"] - packet["at"]) & 0xffffffff
    if delay >= 5000:
        return None
    return dict(t=received-delay/1000, ut=ut, raw=raw, magnitude=round(math.hypot(*ut), 3),
                temp=packet["temp"], gain=packet["gain"], addr=packet["addr"],
                clipped=any(x in (-32768, 32767) for x in raw))


def _wheel_agents(rows, sources, now):
    agents = []
    for i in range(0, len(rows), 4):
        agent = rows[i][0]
        a = sources.get(agent, {})
        p = a.get("p3") or {}
        fw = a.get("fw") if isinstance(a.get("fw"), str) else ""
        fresh = now - p.get("t", 0) < SEEN and p.get("fw", fw) == fw
        live = bool(a.get("last") and now - a["last"] < SEEN)
        bw = p.get("bw") if fresh and live and (fw in bmi_cal.WINDOW_VERSIONS or fw.startswith("bmi-sim")) else None
        bc = four(p) if fresh and live and fw in bmi_cal.CAL_VERSIONS else None
        temp = (a.get("values") or {}).get("temp") if now - (a.get("tel_t") or 0) < SEEN else None
        mag = a.get("rmag")
        if mag:
            age = max(0, now-mag["t"])
            mag = dict(mag, age=round(age, 1), fresh=age < 15)
        agents.append(dict(agent=agent, live=live, fw=fw, pulse=(a.get("values") or {}).get("pulse")==1, temp=temp, bc=bc, magnetometer=mag,
                           sensor_model=bmi_cal.FW_MODELS.get(fw),
                           bw=bw if isinstance(bw, dict) else None,
                           places=[dict(place=place, channel=ch, name=CHANNELS[ch-1])
                                   for _, ch, place in rows[i:i+4]]))
    return agents

def tachometers(boards, now):
    """Show independent tachometers, including units awaiting a wheel assignment."""
    rows = []
    for board in boards.values():
        packet = board.get("tach_packet")
        if not packet or not board.get("registered"):
            continue
        live = 0 <= now - packet["at"] < 3
        values = packet.get("data")
        ready = (live and isinstance(values, list) and len(values) == 6
                 and all(type(v) in (int, float) and math.isfinite(v) for v in values)
                 and values[0] == 1 and 0 <= values[1] < 250 and values[2] >= 10)
        bat = packet["battery"]
        good = (live and bat.get("n") and now - packet["battery_at"] < 3
                and all(type(bat.get(k)) in (int,float) and math.isfinite(bat[k]) for k in ("v","i","q")))
        rows.append(dict(id=board["id"], at=packet["at"], live=live, ready=ready, coil=board.get("fw")=="coil-bmi1",
                         gyro=values[4] if ready else None,
                         period=values[5] if ready and values[5]>0 else None,
                         errors=values[3] if ready else None,
                         volts=bat["v"] if good else None, current=bat["i"] if good else None,
                         charge=bat["q"] if good else None))
    return sorted(rows, key=lambda r:r["id"])
