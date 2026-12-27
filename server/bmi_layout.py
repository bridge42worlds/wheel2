"""Physical order of wheel 1, shared by the monitor and stationary bench."""
import json
from pathlib import Path

MAP_FILE = Path(__file__).resolve().parents[1]/"docs"/"marking-wheel1-20261226.json"
CHANNELS = ("A68", "B68", "A69", "B69")
DIRECTIONS = ("from_supply", "to_supply")
WHEEL1 = frozenset((22,23,25,26,27,28))


def wheel_layout(direction):
    """One source of truth for passage order. Channel IDs stay hardware based."""
    if direction not in DIRECTIONS:
        raise ValueError("Укажите направление прохождения датчиков")
    try:
        src = json.loads(MAP_FILE.read_text(encoding="utf8"))
        cells = src["cells"]
        if (src["direction"] != "from supply" or src["SA0"] != {"-":"0x68", "+":"0x69"}
                or len(cells) != 6 or {c["confirmed_agent"] for c in cells} != WHEEL1):
            raise ValueError
        layout = []
        for pos, c in enumerate(cells, 1):
            agent = c["confirmed_agent"]
            channels = c["physical_channels"]
            if (type(agent) is not int or c["position_from_supply"] != pos
                    or c["bus_A"] != ("D4/D1" if agent in (22,23) else "D4/D5")
                    or c["bus_B"] != "D8/D9" or sorted(channels) != sorted(CHANNELS)
                    or any(a[0] == b[0] for a,b in zip(channels, channels[1:]))):
                raise ValueError
            for j, ch in enumerate(channels):
                layout.append([agent, CHANNELS.index(ch)+1, (pos-1)*4+j+1])
        if direction == "to_supply":
            layout.reverse()
        return layout
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Проверьте физическую карту первого колеса") from exc


def passage(ids, direction=None):
    if direction in (None, "manual"):
        return [[a, i, None] for a in ids for i in range(1,5)]
    rows = wheel_layout(direction)
    if ids != [a for a, _, _ in rows[::4]]:
        raise ValueError("Порядок агентов не совпадает с направлением обхода")
    return rows
