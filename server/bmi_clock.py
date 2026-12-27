"""Temporary ESP-NOW clock for calibration. Called under monitor.lock."""
import time

import bmi_layout
from bmi_layout import BMI, CAL_MODELS, CAL_VERSIONS

active = {}
LEADERS = ("mpu24-net19","mpu24-net20","mpu24-net21")

def selected(mac, desired):
    entry = active.get(mac)
    if entry:
        old, new, deadline = entry
        if old == desired and time.monotonic() < deadline:
            return new
        active.clear()  # one shared time source, never leave a partial group
    return desired

def start(boards, control, ids, seconds, replay):
    if replay or not isinstance(ids, list) or not 2 <= len(ids) <= 6 or any(
            type(i) is not int or not 1 <= i <= 255 or i == 24 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Нужны 2–6 разных агентов калибровки и прямая связь с установкой")
    if type(seconds) is not int or not 15 <= seconds <= 540:
        raise ValueError("Длительность от 15 до 540 секунд")
    desired = control["desired"]
    if any(selected(m, desired.get(m)) != desired.get(m) for m in list(active)):
        raise ValueError("Метки времени уже включены")
    if any(c.get("vl") and c.get("run") for c in desired.values()):
        raise ValueError("Уже работает другая группа синхронизации")
    targets = []
    for i in ids + [24]:
        matches = [(m,b) for m,b in boards.items() if b["id"] == i and b.get("ip")]
        if len(matches) != 1:
            raise ValueError(f"Агент №{i} не найден или его номер повторяется")
        m,b = matches[0]
        c = desired.get(m, {})
        v = b.get("values") or {}
        if (not b.get("registered") or b.get("fw") not in (LEADERS if i == 24 else CAL_VERSIONS)
            or time.time() - (b.get("tel_t") or 0) > 4 or v.get("cid") != c.get("cid")
            or any(v.get(k) != 0 or c.get(k,0) != 0 for k in ("role","run","mode"))
            or any(c.get(k) for k in ("vl","rb","det","dc","gw","ve","pc","p3","dur","tl","vm"))
            or (i == 24 and (b.get("p3") or {}).get("done") != 2)):
            raise ValueError(f"Агент №{i} не готов. Проверьте версию прошивки, режим ожидания и завершение теста №24")
        targets.append(m)
    models = {CAL_MODELS[boards[m]["fw"]] for m in targets[:-1]}
    required = bmi_layout.required_model(ids, bmi_layout.wheel_id(ids))
    if len(models) != 1 or (required and required not in models):
        raise ValueError("Для калибровки колеса нужны датчики одной модели, совпадающей с картой")
    cid = control["next_cid"]
    control["next_cid"] += 1
    until = time.monotonic()+seconds
    for m in targets:
        c = desired[m]
        # pc suppresses window generation. vm selects the beacon sender, never change role.
        new = dict(c,cid=cid,bits=256,p3=1,pc=1,vl=2,run=1,vm=int(m==targets[-1]),
                   grp=list(ids),gm=targets[:-1],dur=seconds,va=0,kn=0)
        active[m] = (dict(c),new,until)
    return {"cid":cid,"seconds":seconds,"leader":24,"agents":ids}

def status(boards, control):
    result = []
    for m in list(active):
        selected(m, control["desired"].get(m))
    for m in active:
        _, cfg, deadline = active[m]
        b = boards.get(m, {})
        pkt = b.get("p3") or {}
        bc = pkt.get("bc") or []
        live = (time.time()-pkt.get("t",0) < 2.5 and
                (b.get("values") or {}).get("cid") == cfg["cid"] and (b.get("values") or {}).get("run"))
        group = bc[3] if live and len(bc)==6 else 0
        vl = b.get("vl") or {}
        pulses = vl.get("ms" if cfg["vm"] else "syn") if (
            live and vl.get("on") and time.time()-vl.get("t",0)<2.5
            and bool(vl.get("m"))==bool(cfg["vm"])) else None
        result.append(dict(beacons=pulses, id=24 if cfg["vm"] else cfg["grp"][cfg["gm"].index(m)], leader=bool(cfg["vm"]), group=group,
                           offset_us=bc[4] if group else None, live=bool(live),
                           remaining=max(0,int(deadline-time.monotonic()))))
    return result

def mpu_temperature(who, raw):
    if type(raw) is not int or not -32768 <= raw <= 32767:
        return None
    if who == 0x70:
        return round(21 + raw/333.87, 2)
    if who in (0x68,0x69):
        return round(36.53 + raw/340, 2)
    return None


def temperatures(boards):
    rows = []
    now = time.time()
    for b in boards.values():
        fw = b.get("fw")
        if fw not in CAL_VERSIONS and fw not in LEADERS:
            continue
        p = b.get("p3") or {}
        fresh = now - p.get("t",0) < 4 and p.get("fw",fw)==fw
        raw = p.get("bt")
        valid = fresh and CAL_MODELS.get(fw)==BMI and isinstance(raw,list) and len(raw)==4
        values = [round(23+x/512,2) if type(x) is int and -32768<x<32768 else None
                  for x in (raw if valid else [None]*4)]
        errors = p.get("bte") if fresh else None
        mask = xyz_errors = None
        bc = p.get("bc")
        if fresh and isinstance(bc,list) and len(bc)==6:
            mask,xyz_errors = bc[:2]
            if mask != 15:
                values = [None]*4  # firmware suspends temperature polling
        mt = p.get("mt")
        if (fresh and fw in LEADERS[1:] and isinstance(mt,list) and len(mt)==13
                and all(type(v) is int for v in mt)):
            errors = mt[1]
            if 0 <= mt[4] < 5000:
                values = [mpu_temperature(mt[5+2*i],mt[6+2*i]) if mt[0] & (1<<i) else None
                          for i in range(4)]
        rows.append(dict(id=b["id"],fw=fw,imu=values,mask=mask,xyz_errors=xyz_errors,
                         fresh=fresh,esp=(b.get("values") or {}).get("temp")
                         if now-(b.get("tel_t") or 0)<4 else None,errors=errors))
    return sorted(rows,key=lambda r:r["id"])
