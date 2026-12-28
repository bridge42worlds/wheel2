"""Temporary ESP-NOW clock for calibration. Called under monitor.lock."""
import time

import bmi_layout
from bmi_layout import BMI, CAL_MODELS, CAL_VERSIONS

active = {}
LEADERS = ("mpu24-net19","mpu24-net20","mpu24-net21")
bridge = {}

def group_id(ids):
    value = 2166136261 ^ len(ids)
    for i in ids:
        value = ((value ^ i) * 16777619) & 0xffffffff
    return value

def stop():
    active.clear()
    if bridge:
        bridge["send"]("BCLOCK stop",bridge["ip"])
        bridge.clear()

def selected(mac, desired):
    entry = active.get(mac)
    if entry:
        old, new, deadline = entry
        if old == desired and time.monotonic() < deadline:
            return new
        stop()  # one shared time source, never leave a partial group
    return desired

def start(boards, control, ids, seconds, replay, leader=24, send=None):
    rim_leader = isinstance(ids, list) and leader in ids and leader not in (10,24)
    if type(leader)!=int or (leader not in (10,24) and not rim_leader):
        raise ValueError("Выберите №10, №24 или участника обода")
    if rim_leader and ids[0] != leader:
        raise ValueError("Ведущий обода должен открывать список участников")
    if replay or not isinstance(ids, list) or not (2 <= len(ids) <= 6 or ((leader==10 or rim_leader) and len(ids)==12)) or any(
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
    legacy = False
    if leader == 10:
        found = [(m,b) for m,b in boards.items() if b.get("id")==10]
        if len(found)!=1 or not send or 10 in ids:
            raise ValueError("Для меток нужен отдельный агент №10")
        master, board = found[0]
        mt = board.get("mtel") or {}
        mot = mt.get("mot") or {}
        legacy = board.get("fw")=="bmi-bridge2"
        if (not board.get("registered") or board.get("fw") not in ("bmi-bridge2","bmi-bridge3","bmi-bridge4")
                or not board.get("ip") or time.time()-board.get("last",0)>3
                or mt.get("role")!=3 or not mt.get("rcap") or mt.get("bwr")
                or (not legacy and (mt.get("bclk") or [1])[0]!=0) or not mot.get("ok")
                or any(mot.get(ch)!=[0,0,0] for ch in ("a","b"))):
            raise ValueError("Для меток нужен свободный №10 с остановленными выходами")
        if legacy:
            base=desired.get(master,{})
            if (base.get("role")!=3 or base.get("cid")!=mt.get("cid") or mt.get("run")
                    or any(base.get(k) for k in ("run","vl","p3","det","dc","gw","ve","pc","dur","tl","vm"))):
                raise ValueError("Проверьте режим ожидания №10")
    for i in ids + ([24] if leader==24 else []):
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
    members = targets[:-1] if leader==24 else targets
    if rim_leader and any(boards[m]["fw"] not in ("bmi-cal-air5","mpu-cal-air5") for m in members):
        raise ValueError("Метки с обода требуют cal-air5 у всех участников")
    models = {CAL_MODELS[boards[m]["fw"]] for m in members}
    required = bmi_layout.required_model(ids, bmi_layout.wheel_id(ids))
    if len(ids)==12:
        if not rim_leader and board.get("fw")!="bmi-bridge4":
            raise ValueError("Для двух колёс обновите №10 до bmi-bridge4")
        for w, part in enumerate((ids[:6],ids[6:]),1):
            if bmi_layout.wheel_id(part)!=w:
                raise ValueError("Проверьте карты двух колёс")
            actual={CAL_MODELS[boards[m]["fw"]] for m in members[6*(w-1):6*w]}
            if len(actual)!=1 or bmi_layout.required_model(part,w) not in actual|{None}:
                raise ValueError("Не совпадают модели датчиков и карта")
    elif len(models) != 1 or (required and required not in models):
        raise ValueError("Для калибровки колеса нужны датчики одной модели, совпадающей с картой")
    cid = control["next_cid"]
    control["next_cid"] += 1
    until = time.monotonic()+seconds
    for m in targets:
        c = desired[m]
        # pc suppresses window generation. vm selects the beacon sender, never change role.
        new = dict(c,cid=cid,bits=256,p3=1,pc=1,vl=2,run=1,vm=int(m not in members or boards[m]["id"]==leader),
                   grp=list(ids),gm=members,dur=seconds,va=0,kn=0)
        active[m] = (dict(c),new,until)
    if legacy:
        # Existing fixed role M supports pass timing. No P3 capture on the motor.
        cfg = dict(base,cid=cid,vl=2,run=1,vm=1,grp=list(ids),gm=members,
                   dur=seconds,p3=0,pc=0,va=0,kn=0)
        active[master]=(dict(base),cfg,until)
    elif leader==10:
        vid = group_id(ids)
        bridge.update(mac=master,ip=board["ip"],send=send,until=until,vid=vid)
        try:
            send(f"BCLOCK {vid} {len(ids)} {seconds}",board["ip"])
        except Exception:
            active.clear()
            bridge.clear()
            raise
    return {"cid":cid,"seconds":seconds,"leader":leader,"agents":ids}

def status(boards, control):
    result = []
    for m in list(active):
        selected(m, control["desired"].get(m))
    if bridge and active:
        board=boards.get(bridge["mac"],{})
        clock=(board.get("mtel") or {}).get("bclk")
        ok=isinstance(clock,list) and len(clock)==3 and clock[0]==bridge["vid"]
        result.append(dict(id=10,leader=True,group=clock[0] if ok else 0,
                           live=bool(ok and clock[1] and time.time()-board.get("last",0)<2.5),
                           beacons=clock[1] if ok else None,offset_us=0,
                           remaining=max(0,int(bridge["until"]-time.monotonic()))))
    for m in active:
        _, cfg, deadline = active[m]
        b = boards.get(m, {})
        if cfg["vm"] and cfg.get("role")==3:
            mt=b.get("mtel") or {}
            live=bool(mt.get("cid")==cfg["cid"] and mt.get("run") and time.time()-b.get("last",0)<2.5)
            result.append(dict(id=10,leader=True,group=group_id(cfg["grp"]),live=live,
                               beacons=None,offset_us=0,remaining=max(0,int(deadline-time.monotonic()))))
            continue
        pkt = b.get("p3") or {}
        bc = pkt.get("bc") or []
        live = (time.time()-pkt.get("t",0) < 2.5 and
                (b.get("values") or {}).get("cid") == cfg["cid"] and (b.get("values") or {}).get("run"))
        group = bc[3] if live and len(bc)==6 else 0
        vl = b.get("vl") or {}
        pulses = vl.get("ms" if cfg["vm"] else "syn") if (
            live and vl.get("on") and time.time()-vl.get("t",0)<2.5
            and bool(vl.get("m"))==bool(cfg["vm"])) else None
        result.append(dict(beacons=pulses, id=b["id"] if b.get("id") is not None else 24 if cfg["vm"] else cfg["grp"][cfg["gm"].index(m)], leader=bool(cfg["vm"]), group=group,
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
