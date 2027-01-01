"""Physical wheel order, shared by the monitor and stationary bench."""
import json
from pathlib import Path

MAP_FILE = Path(__file__).resolve().parents[1]/"docs"/"marking-wheel1.json"
DEC26_MAP = MAP_FILE.with_name("marking-wheel1-20261226.json")
MAP_FILE_2 = Path(__file__).resolve().parents[1]/"data"/"marking-wheel2.json"
CHANNELS = ("A68", "B68", "A69", "B69")
DIRECTIONS = ("from_supply", "to_supply")
WHEEL1 = frozenset((22,23,25,26,27,28))
WHEEL1_TACH = 29
BMI, MPU = "BMI160", "MPU6500"
CAL_MODELS = {"bmi-cal1": BMI, "bmi-cal2": BMI, "bmi-cal3": BMI, "bmi-cal-air1": BMI, "bmi-cal-air2": BMI, "mpu-cal1": MPU, "bmi-cal-air3": BMI, "mpu-cal-air3": MPU, "bmi-cal-air4": BMI, "mpu-cal-air4": MPU, "bmi-cal-air5": BMI, "mpu-cal-air5": MPU}
CAL_VERSIONS = tuple(CAL_MODELS)


def _wheel_map(direction, wheel, *, path=None):
    """One source of truth for passage order. Channel IDs stay hardware based."""
    if direction not in DIRECTIONS:
        raise ValueError("Укажите направление прохождения датчиков")
    if type(wheel) is not int or wheel not in (1, 2):
        raise ValueError("Укажите номер колеса 1 или 2")
    if path is None:
        path = MAP_FILE if wheel == 1 else MAP_FILE_2
    try:
        src = json.loads(path.read_text(encoding="utf-8-sig"))
        cells = src["cells"]
        if (src["direction"] != "from supply" or src["SA0"] != {"-":"0x68", "+":"0x69"}
                or not isinstance(cells, list) or len(cells) != 6):
            raise ValueError
        ids = {c["confirmed_agent"] for c in cells}
        if (len(ids) != 6 or (wheel == 1 and ids != WHEEL1)
                or (wheel == 2 and not ids.isdisjoint(WHEEL1))):
            raise ValueError
        # A legacy map identifies channels only. A model, when specified,
        # constrains all six cells, even if the order stays the same.
        models = {row["sensor_model"] for row in [src, *cells] if "sensor_model" in row}
        if wheel == 1:
            models.add(BMI)
        if len(models) > 1 or not models.issubset({BMI, MPU}):
            raise ValueError
        layout = []
        for pos, c in enumerate(cells, 1):
            agent = c["confirmed_agent"]
            channels = c["physical_channels"]
            if (type(agent) is not int or not 1 <= agent <= 255
                    or type(c["position_from_supply"]) is not int or c["position_from_supply"] != pos
                    or not isinstance(channels, list) or sorted(channels) != sorted(CHANNELS)):
                raise ValueError
            # Physical neighbours can share a bus. Pin assignments stay fixed.
            if wheel == 1 and (c["bus_A"] != ("D4/D1" if agent in (22,23) else "D4/D5")
                    or c["bus_B"] != "D8/D9"):
                raise ValueError
            for j, ch in enumerate(channels):
                layout.append([agent, CHANNELS.index(ch)+1, (pos-1)*4+j+1])
        if direction == "to_supply":
            layout.reverse()
        return layout, next(iter(models), None)
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        name = "первого" if wheel == 1 else "второго"
        raise ValueError(f"Проверьте физическую карту {name} колеса") from exc


def wheel_layout(direction, wheel=1):
    return _wheel_map(direction, wheel)[0]


def december_layout():
    """Original wheel used in December 26–29 recordings, before rewiring."""
    return _wheel_map("from_supply", 1, path=DEC26_MAP)[0]


def required_model(ids, wheel):
    if wheel is not None:
        return _wheel_map("from_supply", wheel)[1]
    return BMI if WHEEL1.intersection(ids) else None


def wheel_inventory():
    """Both directions come from a single read per wheel. Missing maps stay empty."""
    out = {"1": {}, "2": {}}
    declared = {}
    for wheel in (1, 2):
        try:
            rows, declared[str(wheel)] = _wheel_map("from_supply", wheel)
        except ValueError:
            continue
        out[str(wheel)] = {"from_supply": rows, "to_supply": rows[::-1]}
    return out, declared


def available_layouts():
    return wheel_inventory()[0]


def _resolve(ids, direction):
    if len(ids) != 6 or any(type(i) is not int for i in ids):
        return None, None
    members = set(ids)
    if len(members) != 6 or (members != WHEEL1 and members & WHEEL1):
        return None, None
    wheel = 1 if members == WHEEL1 else 2
    rows = wheel_layout(direction, wheel)
    if members != {a for a, _, _ in rows}:
        return None, None
    return wheel, rows


def wheel_id(ids):
    """Identify a complete set of agents. Passage order is checked separately."""
    try:
        return _resolve(ids, "from_supply")[0]
    except (TypeError, ValueError):
        return None


def passage(ids, direction=None):
    if direction in (None, "manual"):
        return [[a, i, None] for a in ids for i in range(1,5)]
    _, rows = _resolve(ids, direction)
    if not rows or list(ids) != [a for a, _, _ in rows[::4]]:
        raise ValueError("Порядок агентов не совпадает с направлением обхода")
    return rows
