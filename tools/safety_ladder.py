"""Лестница включения (docs/safety.md, § 3): по одной ступени, под сторожем, заземление считает с самого начала.

    python tools/safety_ladder.py              лестница словами и время — ничего не запускает
    python tools/safety_ladder.py --start      пуск: состав с сервера, заземление — место G и шумовые агенты колёс
    python tools/safety_ladder.py --start --from 4      после тревоги: ступенью ниже (0 и нужный контроль — всё равно)

Состав берётся с сервера: колёса — агенты колёс 1 и 2 с датчиком для окон (не катушки, не статические; на старой
установке — только платы с ICM-42688 обода, docs/pair.md). Заземление — агенты на месте G («заземление» в составе) и
агенты колёс без датчика с шумовым источником (аппаратный ГСЧ платы: окна по часам раз в оборот 0,82 с, p3=1 —
«проходят невесомость», docs/pair.md; --no-noise — стоят). Без заземления лестница не запускается (--ground-min 0 —
только решением экспериментатора).
Сторож безопасности должен быть включён.

  0 · эталон   колёса стоят, поле выкл; считает только заземление (с датчиком — в случайные моменты, p3=2;
               шумовое — по часам, p3=1) — контроль
  1            стоят, поле выкл; агенты колёс считают паразитно (p3=2) — контроль
  2            колесо 1 на невесомости, поле выкл, все паразитно — контроль ступеней 3–5
  3            колесо 1: один его агент в окнах невесомости (p3=1), остальные паразитно
  4            половина колеса 1 в окнах, потом все
  5            колесо 1 в окнах, катушка 1: 10 → 30 → 100 %
  6            колесо 2 одно: контроль (все паразитно), один в окнах, все, поле 10 → 30 → 100 %
  7            оба навстречу: контроль, по одному с колеса, все, поле 10 → 30 → 100 %
  8 · клапан   оба, поле 100 %, все в окнах; агенты заземления по одному выходят из счёта (до --valve-min)

Каждая ступень — --step-min минут (по умолчанию 5). Программа идёт без перемешивания. Что-то странное — сторож
выключает поле, останавливает моторы и обрывает программу; продолжить может только человек, ступенью ниже (--from).

Залп — по умолчанию (--no-volley — без него): все считающие — участники общего залпа, ведущий времени — агент моторов.
Платы остаются на роутере (gw 0) и не молчат: через посредника и в молчании телеметрии у сервера нет — сторож не
видел бы ток шины и температуру, а программа не смогла бы подтвердить настройку и снять итоги шага. В залпе
не больше 16 плат: сначала те, кто в окнах невесомости, потом заземление, потом паразитные; кто не влез — отдаёт
находки сразу (в плане это видно). Шаг — одной группой со своими параметрами у каждого агента: залп общий, и
группа, применённая после другой, сменила бы той список слотов.

Для прогона на имитаторах: --url http://127.0.0.1:8091 --step-min 0.1 --base-min 0 --settle 0.3.
"""
import argparse, json, sys, time, urllib.error, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://127.0.0.1:8090")
ap.add_argument("--start", action="store_true", help="запустить лестницу")
ap.add_argument("--from", dest="frm", type=int, default=0, choices=range(0, 9), metavar="N",
                help="начать со ступени N (0 и нужный контроль идут всё равно)")
ap.add_argument("--step-min", type=float, default=5.0, help="длина ступени, мин")
ap.add_argument("--volley", action=argparse.BooleanOptionalAction, default=True, help="общий залп (--no-volley — без)")
ap.add_argument("--rpm", type=float, default=73.2, help="невесомость, об/мин (колесо 1: тахометр и обод 30.10)")
ap.add_argument("--valve-min", type=int, default=0, help="сколько агентов заземления оставить в счёте в конце клапана")
ap.add_argument("--base-min", type=float, default=2, help="эталон статики перед лестницей, мин (0 — уже записанный)")
ap.add_argument("--settle", type=float, default=1.0, help="множитель установления")
ap.add_argument("--partial", action="store_true", help="запускать, даже если кого-то нет на связи")
ap.add_argument("--noise", action=argparse.BooleanOptionalAction, default=True,
                help="агенты колёс без датчика (шумовой источник) — в заземление (--no-noise — стоят)")
ap.add_argument("--ground-min", type=int, default=1,
                help="сколько агентов заземления нужно (0 — без заземления, только решением экспериментатора)")
A = ap.parse_args()

P3 = {"mode": 0, "dc": 0, "bits": 256, "det": 0, "pl": 1, "tmax": 73}   # фаза 3: числа только из датчиков
FIELD = (100, 300, 1000)            # 10, 30, 100 % уровня катушки
VOLLEY_MAX = 16                     # предел прошивки: слотов залпа
STEADY, MODE, SPIN = 5, 8, 20       # установление, с: только поле · смена состава · разгон или остановка колёс
OVER = 11                           # на шаг сверх измерения и установления: проверка, настройка, итоги


def get(p):
    return json.load(urllib.request.urlopen(A.url + p, timeout=15))


def post(p, b):
    r = urllib.request.Request(A.url + p, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(r, timeout=20))
    except urllib.error.HTTPError as e:
        return json.load(e)


def say(t):
    print(f"{time.strftime('%H:%M:%S')} {t}", flush=True)


# ---------- состав ----------
fleet = [b for b in get("/api/fleet")["agents"] if not b.get("retired") and b.get("kind") in ("A", "B")]
live = {a["mac"]: a for a in get("/api/dash")["agents"] if a.get("mac")}
W, G, OFF, IDLE, NOFW, NOISE, EMU = {"1": [], "2": []}, [], [], [], [], [], set()
for b in sorted(fleet, key=lambda b: b["id"]):
    rim = b.get("slot") not in ("coil", "G", "S") and str(b.get("wheel")) in W
    if not (rim or b.get("slot") == "G"):
        continue
    a = live.get(b["mac"]) or {}
    if a.get("status") not in ("online", "late", "quiet"):
        OFF.append(b["id"])
        continue
    sr = [int(x.get("src") or 0) for x in (a.get("p3") or {}).get("s") or []]   # 0 ICM-20948 · 1 ICM-42688 · 2 шум
    if sr and all(x == 2 for x in sr):
        EMU.add(b["mac"])                      # датчика нет: шумовой источник
    if rim and not any(x != 2 for x in sr):    # датчика для окон нет
        if b["mac"] in EMU and A.noise:
            NOISE.append(b["mac"])             # шумовой источник: заземление
            continue
        IDLE.append(b["mac"])                  # прошивка без окон (или --no-noise): агент стоит (старая установка)
        if int(a.get("sens") or 0) & 1:
            NOFW.append(b["mac"])              # датчик обода есть, а прошивка окон по нему не умеет
        continue
    (G if b.get("slot") == "G" else W[str(b["wheel"])]).append(b["mac"])
G += NOISE                                     # заземление: место G и шумовые агенты колёс
ID = {b["mac"]: b["id"] for b in fleet}
nm = lambda ms: " ".join(f"№{ID[m]}" for m in ms) or "—"
if len(G) < A.ground_min:
    sys.exit(f"заземления {len(G)}, нужно {A.ground_min}: агенты колёс без датчика идут в заземление с новой прошивкой "
             "(шумовой источник), или поставьте агентов на место G («заземление») в составе — без него не запускаем "
             "(--ground-min 0 — только решением экспериментатора)")
if NOFW:
    print(f"✗ датчик обода есть, а прошивка окон по нему не умеет: {nm(NOFW)} — нужна новая (OTA, по слову экспериментатора)")
if not W["1"] or not W["2"]:
    sys.exit(f"нужны оба колеса с датчиком для окон: колесо 1 — {len(W['1'])}, колесо 2 — {len(W['2'])}")
W1, W2 = W["1"], W["2"]


# ---------- шаги ----------
def mot(which):
    if which is None:
        return {"pair": "opposite", "mode": "off", "dir": 1}
    return {"pair": {"1": "only1", "2": "only2", "12": "opposite"}[which], "mode": "rpm", "dir": 1, "rpm": A.rpm}


def coil(which, k):
    """which — какие катушки ("1", "2", "12"), k — номер уровня (0, 1, 2) или None — поле выкл."""
    if k is None:
        return {"1": "выкл", "2": "выкл"}
    return {"1": "+" if "1" in which else "выкл", "2": "+" if "2" in which else "выкл", "level": FIELD[k]}


def group(win, para, ground, label):
    """Одна группа на шаг: win — в окнах невесомости (p3=1), para — паразитно (p3=2), ground — заземление (с датчиком
    p3=2, шумовое — p3=1: по часам раз в оборот). Залп: сначала окна, потом заземление, потом паразитные — до 16;
    остальные через роутер."""
    order = list(win) + list(ground) + list(para)
    inv = set(order[:VOLLEY_MAX]) if A.volley else set()
    own = {}
    for m in order:
        own[m] = {"role": 0, "p3": 1 if m in win or m in EMU else 2, "vl": 1 if m in inv else 0, "gw": 0}
    cfg = {**P3, "p3": 2, "vl": 1 if A.volley else 0, "gw": 0}
    return {"targets": order, "cfg": cfg, "own": own, "label": label}, [m for m in order if m not in inv] if A.volley else []


STEPS, NOTES = [], {}


def step(stage, name, rot, field, win=(), para=(), ground=None, control=False, control_for=None):
    ground = G if ground is None else ground
    g, out = group(win, para, ground, name)
    s = {"name": f"{stage} · {name}", "minutes": A.step_min, "mot": mot(rot), "coil": field, "groups": [g],
         "stage": stage, "rest": False,
         "quiet": False,                # без молчания: сторожу нужны ток шины и температура плат каждую секунду
         "layers": {"rot": {None: "■■ стоят", "1": "⟳ колесо 1", "2": "⟳ колесо 2", "12": "⟳⟲ навстречу"}[rot],
                    "field": {k: v for k, v in field.items() if k in ("1", "2")},
                    "w1": {"role": "gen", "way": "p3", "noise": "датчики"}, "w2": {"role": "gen", "way": "p3", "noise": "датчики"}}}
    if control:
        s["control"] = True
    if control_for:
        s["control_for"] = control_for
    if out:
        NOTES[s["name"]] = out
    prev = STEPS[-1] if STEPS else {"mot": mot(None), "groups": None, "coil": coil("", None)}
    moving = lambda m: m["mode"] != "off"
    turn = moving(prev["mot"]) != moving(s["mot"]) or prev["mot"]["pair"] != s["mot"]["pair"]
    settle = SPIN if turn else MODE if prev["groups"] != s["groups"] else STEADY
    s["settle_s"] = round(settle * A.settle, 1)
    STEPS.append(s)


C2 = "2 · колесо 1 на невесомости, поле выкл, все паразитно"
C6 = "6 · колесо 2 одно, поле выкл, все паразитно"
C7 = "7 · оба навстречу, поле выкл, все паразитно"
ALL = W1 + W2
half = W1[:(len(W1) + 1) // 2]                 # половина колеса 1 — если она не «один» и не «все»
fr = A.frm

step(0, "эталон: колёса стоят, считает только заземление", None, coil("", None), control=True)
if fr <= 1:
    step(1, "колёса стоят, поле выкл, агенты колёс паразитно", None, coil("", None), para=ALL, control=True)
if fr <= 5:
    step(2, C2.split(" · ", 1)[1], "1", coil("", None), para=ALL, control=True)
if fr <= 3:
    step(3, f"колесо 1: в окнах №{ID[W1[0]]}, остальные паразитно", "1", coil("", None), win=W1[:1],
         para=[m for m in ALL if m != W1[0]], control_for=C2)
if fr <= 4:
    if 1 < len(half) < len(W1):
        step(4, f"колесо 1: в окнах половина ({nm(half)})", "1", coil("", None), win=half,
             para=[m for m in ALL if m not in half], control_for=C2)
    step(4, "колесо 1: в окнах все", "1", coil("", None), win=W1, para=W2, control_for=C2)
if fr <= 5:
    for k in range(3):
        step(5, f"колесо 1 в окнах, катушка 1: {FIELD[k] // 10} %", "1", coil("1", k), win=W1, para=W2, control_for=C2)
if fr <= 6:
    step(6, C6.split(" · ", 1)[1], "2", coil("", None), para=ALL, control=True)
    step(6, f"колесо 2: в окнах №{ID[W2[0]]}", "2", coil("", None), win=W2[:1], para=[m for m in ALL if m != W2[0]],
         control_for=C6)
    step(6, "колесо 2: в окнах все", "2", coil("", None), win=W2, para=W1, control_for=C6)
    for k in range(3):
        step(6, f"колесо 2 в окнах, катушка 2: {FIELD[k] // 10} %", "2", coil("2", k), win=W2, para=W1, control_for=C6)
step(7, C7.split(" · ", 1)[1], "12", coil("", None), para=ALL, control=True)
if fr <= 7:
    one = [W1[0], W2[0]]
    step(7, f"оба: в окнах по одному (№{ID[W1[0]]}, №{ID[W2[0]]})", "12", coil("", None), win=one,
         para=[m for m in ALL if m not in one], control_for=C7)
    step(7, "оба: в окнах все", "12", coil("", None), win=ALL, control_for=C7)
    for k in range(3):
        step(7, f"оба в окнах, обе катушки: {FIELD[k] // 10} %", "12", coil("12", k), win=ALL, control_for=C7)
for n in range(len(G) - 1, max(0, A.valve_min) - 1, -1):
    out = G[n:]
    step(8, f"клапан: из счёта вышли {nm(out)} — заземления {n} из {len(G)}", "12", coil("12", 2), win=ALL,
         ground=G[:n], control_for=C7)

PROG = {"name": "лестница включения (docs/safety.md)" + (f" с {fr}" if fr else ""),
        "baseline_min": A.base_min, "repeat": 1, "shuffle": False, "settle_s": 8, "rest": 0, "z": 4, "confirm": 1,
        "redo": 1, "again": 0, "pause_lost": True, "targets": ALL + G + IDLE, "steps": STEPS}

# ---------- план словами ----------
print(f"колесо 1: {nm(W1)} · колесо 2: {nm(W2)} · заземление: место G — {nm([m for m in G if m not in NOISE])}, "
      f"шумовые агенты колёс — {nm(NOISE)}"
      + (f" · нет на связи: {' '.join(f'№{i}' for i in OFF)}" if OFF else ""))
if IDLE:
    print(f"  без датчика, стоят: {nm(IDLE)}")
if len(G) < 4:
    print(f"  заземления {len(G)} — в docs/safety.md 4–5 агентов" + (" (решение экспериментатора)" if len(G) < 1 else ""))
print(f"  залп {'да' if A.volley else 'нет (--no-volley)'} · невесомость {A.rpm:g} об/мин · ступень {A.step_min:g} мин".replace(".", ","))
T = A.base_min * 60 + (10 if A.base_min else 0)
if A.base_min:
    print(f"эталон статики {A.base_min:g} мин (колёса стоят, агенты стоят)")
for i, s in enumerate(STEPS, 1):
    T += s["minutes"] * 60 + s["settle_s"] + OVER
    tag = "контроль" if s.get("control") else "опыт"
    print(f"{i:3d}. {s['name']}  ({tag})")
    if s["name"] in NOTES:
        print(f"       вне залпа (в нём нет места), находки — сразу: {nm(NOTES[s['name']])}")
print(f"всего ≈ {T / 60:.0f} мин, ступеней {len(STEPS)}; найдётся аномалия — плюс пара «опыт — контроль», испорчен — повтор")
if not A.start:
    sys.exit(0)

# ---------- пуск ----------
if OFF and not A.partial:
    sys.exit(f"не все на связи ({' '.join(f'№{i}' for i in OFF)}) — включите или --partial")
sg = get("/api/safety")
if not sg.get("on"):
    sys.exit("сторож безопасности выключен — включите: POST /api/safety {\"on\": true}")
d = get("/api/dash")
if d.get("program") or d.get("session"):
    sys.exit("уже идёт программа или сессия")
r = post("/api/program/start", {"program": PROG})
if not r.get("ok"):
    sys.exit(f"лестница не запустилась: {r.get('error')}")
say(f"лестница — программа №{r.get('id')}; сторож: ток +{sg['cfg']['pct']} % и +{sg['cfg']['ma']} мА, "
    f"плата {sg['cfg']['tmax']} °C, пара {sg['cfg']['low_v']} В — ход на планшетке")
