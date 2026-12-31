"""Four matching ±8 g sensors per XIAO. Calibration and window dispatch."""
import json
import math
import secrets
import struct
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path

import p3cal
import bmi_advice
import bmi_layout
from bmi_layout import BMI, MPU, CAL_MODELS, CAL_VERSIONS, CHANNELS, DIRECTIONS, passage

# 16 Hz per sensor, 6 s segments. Bounds are engineering gates for the pilot.
STEP = 6_000_000
MAX_ROWS = 16 * 600
FRAME = struct.Struct("<Hhhh")


def decode(packet):
    if not isinstance(packet, list) or len(packet) != 6:
        raise ValueError("bc")
    mask, errors, base, group, offset, raw = packet
    if (any(type(x) is not int for x in packet[:5]) or not 0 <= mask <= 15
            or errors < 0 or not 0 <= base < 2**53 or not 0 <= group < 2**32
            or abs(offset) >= 2**53 or not isinstance(raw, str) or len(raw) > 1152):
        raise ValueError("metadata")
    b = bytes.fromhex(raw)
    if len(b) % 32 or (b and mask != 15):
        raise ValueError("incomplete frame")
    rows = []
    for k in range(0, len(b), 32):
        points = []
        for i in range(4):
            dt, x, y, z = FRAME.unpack_from(b, k+8*i)
            points.append((base+32*dt, x, y, z))
        if rows and points[0][0] <= rows[-1][0][0][0]:
            raise ValueError("timestamps")
        rows.append((points, group, offset))
    return mask, errors, rows


def segment(points, origin):
    import numpy as np
    if len(points) < 80:
        return None
    a = np.array(points, dtype=float)
    t = (a[:, 0]-origin)/1e6
    y = a[:, 1:]/4096
    if np.max(np.abs(y)) >= 7.98 or np.max(np.diff(t)) > .18 or np.min(np.diff(t)) <= 0:
        return None
    fit = p3cal.seg_fit(t.tolist(), y.tolist())
    if not p3cal.good(fit):
        return None
    # Fit two independent quadratures; their lengths need not be equal.
    def harmonic(w):
        h = np.column_stack((np.ones(len(t)), np.cos(w*t), np.sin(w*t)))
        coef = np.linalg.lstsq(h, y, rcond=None)[0]
        return float(np.mean(np.sum((h@coef-y)**2, axis=1))), coef
    w = fit["w"]
    for step in (.02, .002, .0002):
        w = min((w+step*k for k in range(-5, 6)), key=lambda x: harmonic(x)[0])
    loss, coef = harmonic(w)
    if loss > .05**2 or w <= 0.5 or w > 12:
        return None
    fit.update(c=coef[0].tolist(), w=w, basis=coef[1:].T.tolist(), noise=math.sqrt(loss))
    return fit


def phase(seg, model):
    import numpy as np
    # At top the gravity contribution opposes the inward acceleration.
    basis = np.array(seg["basis"])
    target = -np.array(model["to_axis"])
    xy = np.linalg.lstsq(basis, target, rcond=None)[0]
    if np.linalg.norm(basis@xy-target) > .08:
        return None
    return math.degrees(math.atan2(xy[1], xy[0])) % 360


def analyse(ids, samples, direction=None):
    import numpy as np
    layout = passage(ids, direction)
    keys = [(agent, ch-1) for agent, ch, _ in layout]
    # Use only one clock domain for the full wheel. Never use UDP arrival time.
    common = set.intersection(*({g for _, g, _ in samples[a] if g} for a in ids))
    sync = len(ids) > 1 and len(common) == 1
    group = next(iter(common)) if sync else 0
    # A group is derived from the participant list. Reject crossing a
    # leader restart or separate sync sessions under the same group ID.
    if sync:
        for agent in ids:
            paired = [(row[0][0],off) for row,g,off in samples[agent] if g==group]
            if any(t1-t0>5_000_000 or abs(o1-o0)>50_000
                   for (t0,o0),(t1,o1) in zip(paired,paired[1:])):
                raise ValueError("Общие часы прерывались. Начните новую запись после синхронизации.")
    fits = {k: {} for k in keys}
    for agent in ids:
        buckets = {}
        for row, g, off in samples[agent]:
            if sync and g != group:
                continue
            for i, (t, x, y, z) in enumerate(row):
                t += off if sync else 0
                buckets.setdefault((i, t//STEP), []).append((t, x, y, z))
        for (i, slot), pts in buckets.items():
            seg = segment(pts, slot*STEP+STEP//2)
            if seg:
                fits[agent, i][slot] = seg
    sensors, models = [], {}
    for k, (_, ch, place) in zip(keys, layout):
        slots = sorted(fits[k])
        row = dict(agent=k[0], sensor=k[1]+1, segments=len(slots), state="need_speeds")
        if place is not None:
            row.update(place=place, channel=CHANNELS[ch-1])
        sensors.append(row)
        if len(slots) < 5:
            continue
        train = [fits[k][n] for n in slots[:-1]]
        model = p3cal.sens_fit(train)
        if not model:
            continue
        # Require two independent observations of both ends of the speed range.
        speeds = sorted(s["w"]**2 for s in train)
        if speeds[-2] < 1.5*speeds[1]:
            continue
        hold = fits[k][slots[-1]]
        predicted = np.array(model["bias_mg"])/1000 + np.array(model["to_axis"])*(
            model["r_mm"]/1000/p3cal.G*hold["w"]**2)
        err = float(np.linalg.norm(predicted-hold["c"]))
        row.update(holdout_mg=round(1000*err, 2), state="check_fit")
        if (err > .035 or model["rms_mg"] > 35 or not 30 <= model["r_mm"] <= 1500
                or phase(hold, model) is None):
            continue
        row.update(state="fit", model=model)
        models[k] = model

    edges = []
    pairs = list(zip(keys, keys[1:]))
    if len(ids) == 6:
        pairs.append((keys[-1], keys[0]))
    for a, b in pairs:
        edge = {"from": [a[0], a[1]+1], "to": [b[0], b[1]+1], "state": "need_fit"}
        edges.append(edge)
        if a[0] != b[0] and not sync:
            edge["state"] = "need_sync"
            continue
        if a not in models or b not in models:
            continue
        angles = []
        for slot in sorted(fits[a].keys() & fits[b].keys()):
            left, right = fits[a][slot], fits[b][slot]
            if abs(left["w"]-right["w"]) > .02:
                continue
            x, y = phase(left, models[a]), phase(right, models[b])
            if x is not None and y is not None:
                angles.append((y-x+180)%360-180)
        if len(angles) < 3:
            edge["state"] = "need_overlap"
            continue
        angle = float(np.median(angles))
        spread = float(max(abs(x-angle) for x in angles))
        state = "order" if angle <= 0 else "gap" if angle >= 18 else "uncertain" if (
            spread >= min(angle, 18-angle)) else "covered"
        edge.update(state=state, step_deg=round(angle, 3), overlap_deg=round(18-angle, 3),
                    spread_deg=round(spread, 3), segments=len(angles))
    return dict(group=group, sensors=sensors, edges=edges,
                fitted=len(models), positions=len(keys))


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.ids = []
        self.direction = "manual"
        self.layout = []
        self.wheel = None
        self.sensor_model = self.model_error = None
        self.active = False
        self.generation = 0

    def start(self, ids, direction="manual", wheel=None):
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 6
                or any(type(i) is not int or not 1 <= i <= 255 for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Нужны 1–6 разных номеров агентов в порядке прохождения верха")
        layout = passage(ids, direction)
        number = check_wheel(ids, direction, wheel)
        required = bmi_layout.required_model(ids, number)
        with self.lock:
            if self.active:
                raise ValueError("Сначала остановите текущую запись")
            self.ids = list(ids)
            self.direction, self.layout = direction, layout
            self.wheel = number
            self.required_model = required
            self.sensor_model = self.model_error = None
            self.data = {a: deque(maxlen=MAX_ROWS) for a in ids}
            self.info = {a: {} for a in ids}
            self.started = time.time()
            self.generation += 1
            self.active = True

    def take(self, agent, mac, pkt, rx):
        with self.lock:
            if not self.active or agent not in self.ids:
                return
            mask, errors, rows = decode(pkt["bc"])
            info = self.info[agent]
            buf = self.data[agent]
            if type(pkt.get("ms")) is not int:
                raise ValueError("clock")
            if info and info["ms"]-2000 <= pkt["ms"] < info["ms"]:
                return
            # Old offline recordings had no fw. The live receiver requires a
            # known calibration firmware before passing a packet to take().
            fw = pkt.get("fw", "bmi-cal1")
            model = CAL_MODELS.get(fw)
            expected = self.sensor_model or self.required_model
            if not model or (expected and model != expected):
                self.model_error = (f"№{agent} — несовместимая прошивка {fw}. "
                                    "Проверьте модели датчиков и начните новую запись")
                self.active = False
                raise ValueError(self.model_error)
            self.sensor_model = model
            if info and (info["mac"] != mac or pkt["ms"] < info["ms"]-2000
                         or rx-info["rx"] > 10):
                buf.clear()
            if not info or info.get("errors") != errors or mask != 15:
                buf.clear()
            info.update(mac=mac, mask=mask, errors=errors, rx=rx, ms=pkt["ms"],
                        fw=fw, sensor_model=model)
            for r in rows:
                if not buf or r[0][0][0]-buf[-1][0][0][0] > 30000:
                    buf.append(r)

    def snapshot(self, fit=False, stop=False):
        with self.lock:
            if stop:
                self.active = False
            ids = list(self.ids)
            info = {i: dict(self.info[i], samples=len(self.data[i])) for i in ids}
            out = dict(active=self.active, generation=self.generation, agents=ids, info=info,
                       sensor_model=self.sensor_model,
                       start=getattr(self, "started", None), range_g=8, width_deg=18, version=1)
            direction = self.direction
            if direction in DIRECTIONS:
                out.update(version=2, direction=direction, layout=self.layout, wheel=self.wheel)
            if self.model_error:
                out["model_error"] = self.model_error
                return out
            if not fit or not ids:
                return out
            data = {i: list(self.data[i]) for i in ids}
            if not out["sensor_model"] and any(data.values()):
                out["sensor_model"] = BMI  # legacy offline samples
        if out["version"] == 2 and out["layout"] != passage(ids, direction):
            raise ValueError("Карта изменилась во время записи")
        out.update(analyse(ids, data, direction))
        if out["version"] == 2:
            out["advice"] = profile_advice(out)
        return out

    def save(self, directory):
        result = self.snapshot(fit=True)
        if result.get("model_error"):
            raise ValueError(result["model_error"])
        if result["active"] or not result.get("positions") or result["fitted"] != result["positions"]:
            raise ValueError("Нужна остановленная запись с проверкой всех датчиков")
        # Preserve a complete mapped calibration for mechanical corrections.
        # Only window_commands can accept a profile for actual acquisition.
        if result["version"] == 2:
            advice = result.pop("advice")
            if advice.get("error"):
                raise ValueError(advice["error"])
        elif any(e["state"] != "covered" for e in result["edges"]):
            raise ValueError("Проверьте порядок, синхронизацию и перекрытие")
        folder = Path(directory)/"bmi-cal"
        folder.mkdir(exist_ok=True, parents=True)
        path = folder/f"{time.time_ns()}.json"
        path.write_text(json.dumps(result, allow_nan=False, indent=2), encoding="utf8")
        return path.name


session = Session()


def check_wheel(ids, direction, wheel=None):
    number = bmi_layout.wheel_id(ids)
    if direction not in DIRECTIONS and number is not None:
        raise ValueError("Для колеса выберите направление прохождения")
    if wheel is not None and (type(wheel) is not int or wheel not in (1, 2) or number != wheel):
        raise ValueError("Выбранное колесо не совпадает с составом агентов")
    if direction in DIRECTIONS and number is None:
        raise ValueError("Нет карты для выбранного состава")
    return number


def profile_model(profile):
    """Legacy profiles without model metadata were exclusively BMI160."""
    model = profile.get("sensor_model", BMI)
    if model not in (BMI, MPU):
        raise ValueError("Неизвестная модель датчиков профиля")
    for board in profile.get("info", {}).values():
        if (board.get("sensor_model", model) != model
                or ("fw" in board and CAL_MODELS.get(board["fw"]) != model)):
            raise ValueError("В профиле смешаны разные модели датчиков")
    return model


def profile_advice(profile):
    """Recalculate from measurements, never trust advice embedded in a file."""
    if profile.get("version") != 2:
        return None
    try:
        ids, direction = profile["agents"], profile["direction"]
        number = check_wheel(ids, direction, profile.get("wheel"))
        model = profile_model(profile)
        required = bmi_layout.required_model(ids, number)
        if required and model != required:
            raise ValueError("Модель датчиков профиля не совпадает с картой колеса")
        if (number is None or direction not in DIRECTIONS or profile.get("layout") != passage(ids, direction)
                or profile.get("range_g") != 8 or profile.get("width_deg") != 18):
            raise ValueError("Карта или параметры изменились. Повторите калибровку")
        advice = bmi_advice.recommend(profile)
        # Geometry may be measurable even though the firmware cannot arm this map.
        try:
            window_commands(dict(profile, active=False), 1)
        except ValueError as exc:
            advice.update(ready=False, reason=str(exc))
        return advice
    except ValueError as exc:
        return {"error": str(exc)}
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError):
        return {"error": "Проверьте полноту данных профиля"}


def window_commands(result, revision):
    """Translate a saved, verified profile to four physical slots per board."""
    ids = result["agents"]
    model = profile_model(result)
    mapped = result["version"] == 2
    if (result["version"] not in (1,2) or result["range_g"] != 8 or result["width_deg"] != 18
            or result["active"] or not 1 <= len(ids) <= 6 or len(set(ids)) != len(ids)
            or result["fitted"] != 4*len(ids) or not 0 < revision < 2**31):
        raise ValueError("Несовместимый профиль")
    sensors = {(s["agent"], s["sensor"]): s for s in result["sensors"]}
    edges = {(tuple(e["from"]), tuple(e["to"])): e for e in result["edges"]}
    if mapped:
        if result.get("direction") not in DIRECTIONS:
            raise ValueError("Нет направления профиля")
        wheel = check_wheel(ids, result["direction"], result.get("wheel"))
        required = bmi_layout.required_model(ids, wheel)
        if required and required != model:
            raise ValueError("Модель датчиков профиля не совпадает с картой колеса")
        layout = passage(ids, result["direction"])
        if (result.get("layout") != layout or len(sensors) != 24 or len(edges) != 24
                or len(result["sensors"]) != 24 or len(result["edges"]) != 24):
            raise ValueError("Карта профиля изменилась. Повторите калибровку")
        for a, ch, place in layout:
            row = sensors.get((a,ch), {})
            if row.get("place")!=place or row.get("channel")!=CHANNELS[ch-1]:
                raise ValueError("Профиль не соответствует датчикам")
    else:
        if bmi_layout.wheel_id(ids) is not None or "layout" in result or "direction" in result:
            raise ValueError("Нужен новый профиль с физической картой и направлением")
        layout = passage(ids)
    order = [(a, ch) for a, ch, _ in layout]
    if len(ids) == 6:
        order.append(order[0])
    if len(ids) > 1 and not result["group"]:
        raise ValueError("Нет общего времени")
    for pair in zip(order, order[1:]):
        e = edges.get(pair)
        if (not e or e["state"] != "covered" or not 12 <= e["step_deg"] <= 17.8
                or e["step_deg"] + e["spread_deg"] >= 18):
            raise ValueError("Неподходящий стык датчиков")
    commands = {}
    for agent in ids:
        values = []
        angle = 0
        channels = [ch for a,ch,_ in layout if a==agent]
        # Only the dedicated 8 kHz MPU FIFO driver serialises full 18° gates
        # per controller. Neither cal-air5 nor the BMI FIFO path requires it.
        if mapped and model == MPU and any((x-y)%2 == 0 for x,y in zip(channels, channels[1:])):
            raise ValueError(f"№{agent} · mpu-dual2 не поддерживает перекрытие окон одной шины. Для парной укладки используйте mpu-cal-air5")
        for j, i in enumerate(channels):
            if j:
                angle += edges[((agent, channels[j-1]), (agent, i))]["step_deg"]
            sensor = sensors[agent, i]
            m = sensor["model"]
            if (sensor["state"] != "fit" or not 30 <= m["r_mm"] <= 1500
                    or any(len(m[k]) != 3 for k in ("bias_mg", "to_axis", "axis"))):
                raise ValueError("Неполная калибровка")
            values.extend([*(v/1000 for v in m["bias_mg"]), *m["to_axis"],
                           *m["axis"], m["r_mm"]/1000, angle])
        if not all(math.isfinite(v) for v in values):
            raise ValueError("Ошибка коэффициентов")
        head = (f"BW2 {agent} {revision} " + "".join(map(str,channels)) if mapped
                else f"BW1 {agent} {revision}")
        commands[agent] = head + " " + " ".join(f"{v:.8g}" for v in values)
    return commands


def _load_windows(directory, name, revision, *, stop=False, direction=None, wheel=None):
    if not isinstance(name, str) or not name.endswith(".json") or not name[:-5].isdigit():
        raise ValueError("Неверное имя профиля")
    try:
        result = json.loads((Path(directory)/"bmi-cal"/name).read_text(encoding="utf8"))
        if stop:
            return None, [(result["info"][str(i)]["mac"], i, "") for i in result["agents"]]
        if direction is not None and result.get("direction","manual") != direction:
            raise ValueError("Направление не совпадает с профилем. Выберите соответствующую запись")
        if wheel is not None:
            check_wheel(result["agents"], result.get("direction","manual"), wheel)
        if result.get("version") == 2:
            advice = profile_advice(result)
            if advice.get("error"):
                raise ValueError(advice["error"])
        commands = window_commands(result, revision)
        return profile_model(result), [(result["info"][str(i)]["mac"], i, cmd) for i, cmd in commands.items()]
    except (OSError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("Не удалось загрузить профиль") from exc


def load_windows(directory, name, revision, *, stop=False, direction=None, wheel=None):
    """Legacy BW1/BW2 hardware: only paired BD2 supports MPU6500 capture."""
    model, commands = _load_windows(directory, name, revision, stop=stop, direction=direction, wheel=wheel)
    if not stop and model != BMI:
        raise ValueError("Для MPU6500 нужен совместный запуск двух колёс")
    return commands


RADIO_VERSIONS = ("bmi-air1", "bmi-air2", "bmi-air3", "bmi-air4")
DUAL_VERSION = "bmi-dual2"
DUAL_BY_MODEL = {BMI: DUAL_VERSION, MPU: "mpu-dual2"}
DUAL_VERSIONS = ("bmi-dual1", *DUAL_BY_MODEL.values())
WINDOW_VERSIONS = ("bmi-win1", "bmi-win2", *DUAL_VERSIONS, *RADIO_VERSIONS)
FW_MODELS = {**CAL_MODELS, **dict.fromkeys(WINDOW_VERSIONS, BMI),
             **{fw:model for model, fw in DUAL_BY_MODEL.items()}}


def dispatch_dual(directory, profiles, registry, send, *, stop=False, turns=240,
                  batch=1, directions=None):
    """Only arm acquisition. The twelve ESPs own the barrier and the clocks."""
    pending, offline = [], []
    revision = 0
    if stop:
        # A broken map, missing profile or a stale heartbeat must not prevent stop.
        for a in registry.values():
            if a.get("fw") in DUAL_VERSIONS and a.get("registered"):
                agent = a["id"]
                if a.get("ip"):
                    pending.append((agent, a["ip"], f"BW1 {agent} 0"))
                else:
                    offline.append(agent)
    else:
        if type(batch) is not int or batch not in (1, 10):
            raise ValueError("Для совместного счёта выберите 1 или 10 оборотов")
        if type(turns) is not int or not batch <= turns <= 3000:
            raise ValueError("Длина серии от размера группы до 3000 оборотов")
        if (not isinstance(profiles, list) or len(profiles) != 2
                or not isinstance(directions, list) or len(directions) != 2
                or any(d not in DIRECTIONS for d in directions)):
            raise ValueError("Для каждого колеса нужны профиль и направление")
        revision = secrets.randbelow(2**31-1) + 1
        for wheel, (name, direction) in enumerate(zip(profiles, directions), 1):
            model, commands = _load_windows(directory, name, revision, wheel=wheel, direction=direction)
            expected_fw = DUAL_BY_MODEL[model]
            if len(commands) != 6:
                raise ValueError("Для каждого колеса нужны шесть ячеек")
            for mac, agent, cmd in commands:
                a = registry.get(mac, {})
                p = a.get("p3") or {}
                bw = p.get("bw") or {}
                now = time.time()
                if (not cmd.startswith("BW2 ") or not a.get("registered") or a.get("id") != agent
                        or a.get("fw") != expected_fw or p.get("fw", expected_fw) != expected_fw
                        or not a.get("ip")
                        or now-(a.get("last") or 0) > 5 or now-(p.get("t") or 0) > 5
                        or bw.get("now_v") != 2 or not isinstance(bw.get("dual"), dict)):
                    raise ValueError(f"№{agent} не подтвердил готовность {expected_fw} и ESP-NOW v2")
                if bw.get("rev") != 0:
                    raise ValueError(f"Сначала завершите предыдущую серию на №{agent} кнопкой «Сброс пары»")
                cmd = f"BD2 {cmd[4:]} {len(pending)} {batch} {turns}"
                if len(cmd) >= 1280:
                    raise ValueError("Команда не помещается в буфер агента")
                pending.append((agent, a["ip"], cmd))
        if len({a for a, _, _ in pending}) != 12 or len({ip for _, ip, _ in pending}) != 12:
            raise ValueError("Проверьте номера и адреса всех двенадцати агентов")
    # Idempotent control datagrams. Delivery is verified by the peer barrier,
    # never inferred from a successful sendto.
    for repeat in range(3):
        if repeat:
            time.sleep(.05)
        for _, ip, cmd in pending:
            send(cmd, ip)
    return dict(revision=revision, sent=[a for a, _, _ in pending], offline=offline,
                batch=batch, turns=turns)


def dispatch(directory, name, registry, send, *, stop=False, turns=240, direction=None,
             observer=None, mode=None, observe=None, bridge_ack=None, wheel=None):
    """Resolve entire group before arming. A stop reaches every available member."""
    revision = 0 if stop else (time.time_ns() % 2147483646 + 1)
    commands = load_windows(directory, name, revision or 1, stop=stop, direction=direction, wheel=wheel)
    pending, offline = [], []
    versions = {registry.get(mac, {}).get("fw") for mac, _, _ in commands}
    radio = len(commands)==6 and len(versions)==1 and next(iter(versions)) in RADIO_VERSIONS
    live = radio and versions != {"bmi-air1"}
    switchable = radio and versions == {"bmi-air4"}
    if mode is None:
        mode = "N1" if switchable else "U1"
    if observe is None:
        observe = radio and not switchable  # preserve the established UDP workflow
    maps = {agent:cmd.split()[3] for _,agent,cmd in commands if cmd.startswith("BW2 ")}
    if not stop:
        if maps and versions not in ({"bmi-air3"}, {"bmi-air4"}, {"bmi-win2"}):
            raise ValueError("Нужны шесть плат одной версии bmi-air4, bmi-air3 или bmi-win2")
        if mode not in ("N1","N2","U1","U2") or type(observe) is not bool:
            raise ValueError("Проверьте режим радио и наблюдения")
        if not switchable and mode != "U1":
            raise ValueError("Для выбранного режима нужны шесть плат bmi-air4")
        if observe and not radio:
            raise ValueError("Для записи таблиц требуется полный комплект с радиообменом")
        if type(turns) is not int or not 1 <= turns <= 3000:
            raise ValueError("Укажите целое число оборотов от 1 до 3000")
        if turns != 240 and not live:
            raise ValueError("Настройка числа оборотов доступна для шести плат bmi-air2 и новее")
    for slot, (mac, agent, cmd) in enumerate(commands):
        if radio:
            cmd += f" {slot}"
            if live:
                cmd += f" {turns}"
            if switchable and not stop:
                cmd += f" {mode}"
        a = registry.get(mac, {})
        if switchable and not stop:
            p = a.get("p3") or {}
            bw = p.get("bw") or {}
            if time.time()-p.get("t",0)>5 or bw.get("radio_v") != 1:
                raise ValueError(f"№{agent} не подтвердил поддержку выбора радио")
            if mode.startswith("N") and bw.get("now_v") != 2:
                raise ValueError(f"№{agent} не подтвердил готовность ESP-NOW v2")
        if (not a.get("registered") or a.get("id") != agent or (not (stop or radio) and a.get("fw") not in ("bmi-win1","bmi-win2"))
                or a.get("fw") not in WINDOW_VERSIONS
                or not a.get("ip") or time.time()-(a.get("last") or 0) > 5):
            offline.append(agent)
        else:
            pending.append((agent, a["ip"], f"BW1 {agent} 0" if stop else cmd))
    if offline and not stop:
        raise ValueError(f"Проверьте связь и единую прошивку (bmi-air требует 6 агентов), номера {offline}")
    result = dict(revision=revision, sent=[a for a, _, _ in pending], offline=offline, maps=maps)
    motor = next((a for a in registry.values() if a.get("id")==10 and a.get("registered")
                  and a.get("kind")=="M" and a.get("ip") and time.time()-(a.get("last") or 0)<5
                  and (a.get("mtel") or {}).get("bwm")==1), None)
    bridge = not stop and radio and observe and mode.startswith("N")
    if bridge:
        if not motor or not observer or not bridge_ack:
            raise ValueError("Для наблюдения ESP-NOW нужен мост №10. Доступен запуск без записи.")
        macs = [mac.replace(":","").lower() for mac,_,_ in commands]
        if len(set(macs)) != 6 or any(len(m)!=12 or set(m)-set("0123456789abcdef") for m in macs):
            raise ValueError("Для моста нужны шесть адресов из реестра")
    if not stop and radio:
        result.update(mode=mode, observation=("bridge" if bridge else "udp" if observe else "off"))
    # Attach before arming. Slot order follows the validated profile, including reverse travel.
    if observer is not None and (stop or not observe):
        observer.stop()
    if motor and not bridge and (motor.get("mtel") or {}).get("bwr"):
        send("BWM1 0",motor["ip"])
    try:
        if not stop and radio and observe and observer is not None:
            warning = observer.start(directory, revision, pending, turns, name, direction,
                                     mode=mode, bridge_ip=motor["ip"] if bridge else None)
            if warning:
                if switchable:
                    raise ValueError(warning)
                result["observer_warning"] = warning
                result["observation"] = "unavailable"
        if bridge:
            ttl = min(7200, 600 + 2*turns)
            send(f"BWM1 {revision} {ttl} E " + " ".join(macs), motor["ip"])
            if not bridge_ack(motor["ip"], revision):
                raise ValueError("Нет подтверждения моста №10. Команды сбора не отправлены.")
        for agent, ip, cmd in pending:
            send(cmd, ip)
    except Exception:
        if bridge:
            send("BWM1 0", motor["ip"])
        if observer is not None and radio and not stop:
            observer.stop()
        raise
    return result


@lru_cache(maxsize=256)
def _profile_summary(path, modified, size, map_signature):
    # Cache display data only. A change of either physical map invalidates it.
    # Dispatch always reopens and validates the whole profile.
    profile = json.loads(path.read_text(encoding="utf8"))
    model = profile_model(profile)
    direction = profile.get("direction", "manual")
    if profile.get("version") != 2:
        return "manual" if direction == "manual" else "invalid", None, None, model
    number = bmi_layout.wheel_id(profile.get("agents"))
    return direction, number, profile_advice(profile), model


def capturing(packet, now):
    """BW acquisition runs independently of the legacy generator flag."""
    if not packet or now - packet.get("t", 0) >= 5:
        return False
    report = packet.get("bw")
    if not isinstance(report, dict) or not report.get("rev") or report.get("fault"):
        return False
    if isinstance(report.get("dual"), dict):
        return not report["dual"].get("done")
    # Radio includes one alignment turn. Window-only firmware runs 240 gates.
    target = report.get("target", 241 if "air" in report else 240)
    armed = report.get("armed")
    return type(armed) is int and type(target) is int and 0 <= armed < target


def windows(directory, registry, *, layouts=None, declared_models=None):
    profiles = sorted((Path(directory)/"bmi-cal").glob("[0-9]*.json"),
                      key=lambda p: (len(p.stem), p.stem), reverse=True)
    directions, wheels, advice, profile_models = {}, {}, {}, {}
    if layouts is None or declared_models is None:
        available, declared_models = bmi_layout.wheel_inventory()
        if layouts is None:
            layouts = available
    firmware = {a["id"]: FW_MODELS[a["fw"]] for a in registry.values()
                if a.get("registered") and isinstance(a.get("fw"), str) and a["fw"] in FW_MODELS}
    wheel_models, signature = {}, []
    for key, rows in layouts.items():
        layout = rows.get("from_supply", [])
        models = {firmware[a] for a, _, _ in layout if a in firmware}
        wheel_models[key] = "mixed" if len(models) > 1 else next(iter(models), None)
        signature.append((tuple(map(tuple, layout)), declared_models.get(key)))
    for path in profiles:
        if path.stem.isdigit():
            try:
                st = path.stat()
                direction, number, report, model = _profile_summary(path, st.st_mtime_ns, st.st_size, tuple(signature))
            except (OSError, ValueError, AttributeError, TypeError, RecursionError):
                direction, number, report, model = "invalid", None, None, None
            directions[path.name] = direction
            wheels[path.name] = number
            profile_models[path.name] = model
            if report is not None:
                advice[path.name] = report
    status = []
    for a in registry.values():
        if a.get("fw") in WINDOW_VERSIONS and a.get("registered"):
            p = a.get("p3") or {}
            status.append(dict(agent=a["id"], age=round(time.time()-p.get("t", 0), 2),
                               fw=a["fw"], sensor_model=FW_MODELS[a["fw"]],
                               report=p.get("bw")))
    return dict(profiles=list(directions), directions=directions, boards=status,
                profile_wheels=wheels, profile_models=profile_models,
                wheel_models=wheel_models, advice=advice)
