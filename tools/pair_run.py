# -*- coding: utf-8 -*-
"""Пара колёс на старой установке (docs/pair.md): по датчику на колесе, окна невесомости, общий залп, свидетель
между колёсами, расстояние. Блок — одно расстояние, восемь шагов по --step-min минут, колёса всегда навстречу
в невесомости. План серии (расстояния по порядку, зёрна, главные проверки) записывается и запечатывается хешем
до первого блока.

    python tools/pair_run.py --plan --gaps 15,30,45     записать план серии: data/pair/plan.json и его хеш
    python tools/pair_run.py --block 1                  блок 1 словами, проверка, время — ничего не запускает
    python tools/pair_run.py --block 1 --start          пуск блока 1 (колёса стоят на расстоянии блока)
    разбор: python tools/pair_report.py

Поле (обе катушки, --level) включено во всех шагах — режим установки (решение экспериментатора 09.12.2026).
Шаги блока — два условия, восемь шагов в порядке ABBA BAAB (что первым — по зерну блока): у C и E одинаковы и
линейный, и квадратичный дрейф аккумуляторов и тепла:
  C  агенты с датчиком считают в случайные моменты (p3=2) — контроль для E
  E  в окнах невесомости (p3=1)
Во всех шагах залп по своему протоколу, без роутера (gw 1): платы колёс в залпе уходят с роутера, вся их связь с
сервером — через ведущего (агент моторов, №10); перед тактом 1 — такт излучения (ve 1): все платы в один миг
передают находки на каналах 1, 6, 11. Вид каждого цикла выбирает ведущий сам, случайно — настоящий (простые) или
контрольный (составные из тех же окон; радио, ток и размер те же). Разбор сравнивает моменты залпов двух видов;
моменты — по журналу ведущего, ось колеса вокруг залпа — по отчёту ведущего (прошивка 09.12.2026).

Состав — с сервера: считают агенты колёс 1 и 2 с датчиком обода (ICM-42688; на старой установке №6 и №14).
Заземление — агенты на месте G и агенты колёс без датчика: у них шумовой источник (аппаратный ГСЧ платы, src 2), они
«проходят невесомость» по часам раз в оборот 0,82 с (p3=1) и входят в общий залп; во всех шагах одинаково
(--no-noise — агенты без датчика стоят). Свидетели (статика, телефон) только меряют.
Перед блоком: сторож безопасности включён, сегодня пройдена лестница включения (docs/safety.md), расстояние в
окне «между колёсами» совпадает с планом.

Для прогона на имитаторах: --url http://127.0.0.1:8291 --step-min 0.5 --base-min 0 --settle 0.3 --plan-file <файл>.
"""
import argparse, hashlib, json, os, random, sys, time, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://127.0.0.1:8090")
ap.add_argument("--plan", action="store_true", help="записать план серии и хеш (один раз, до первого блока)")
ap.add_argument("--plan-file", default=os.path.join(ROOT, "data", "pair", "plan.json"))
ap.add_argument("--gaps", default="15,30,45", help="расстояния между ободами, см (для --plan): каждое дважды, ABC CBA")
ap.add_argument("--block", type=int, help="номер блока по плану (1…)")
ap.add_argument("--gap", type=float, help="без плана (черновик, пилот): расстояние блока, см")
ap.add_argument("--start", action="store_true", help="запустить блок")
ap.add_argument("--step-min", type=float, default=3.0, help="длина шага, мин")
ap.add_argument("--rpm", type=float, default=73.2, help="невесомость, об/мин (колесо 1: тахометр и обод 30.10)")
ap.add_argument("--level", type=int, default=1000, help="уровень катушек (во всех шагах), ‰ (1000 — 100 %%)")
ap.add_argument("--base-min", type=float, default=2, help="эталон статики при вращении перед блоком, мин (0 — уже записанный)")
ap.add_argument("--min-v", type=float, default=7.4, help="пары катушек перед блоком — не ниже, В")
ap.add_argument("--ground-min", type=int, default=None,
                help="сколько агентов заземления нужно (по docs/safety.md — не меньше, чем считающих; 0 — только "
                     "решением экспериментатора)")
ap.add_argument("--noise", action=argparse.BooleanOptionalAction, default=True,
                help="агенты колёс без датчика (шумовой источник) — в заземление (--no-noise — стоят)")
ap.add_argument("--settle", type=float, default=1.0, help="множитель установления")
ap.add_argument("--partial", action="store_true", help="запускать, даже если кого-то нет на связи")
ap.add_argument("--no-ladder-check", action="store_true", help="не искать сегодняшнюю лестницу (только имитаторы)")
A = ap.parse_args()

P3 = {"role": 0, "mode": 0, "dc": 0, "bits": 256, "det": 0, "pl": 1, "tmax": 73}   # числа только из датчиков
VOLLEY = {"vl": 1, "vc": 2, "gw": 1, "ve": 1}   # без роутера, такт излучения; вид цикла — случайно у ведущего
VOLLEY_MAX = 16
COND = {
    "C": ("в случайные моменты", 2),
    "E": ("в окнах невесомости", 1),
}
CTRL = {"E": "C"}
SWAP = {"C": "E", "E": "C"}
FIELD = f"обе катушки, {A.level / 10:g} %, во всех шагах".replace(".", ",")
PRIMARY = [
    "свидетель: |a| за 0,5 с после начала залпа минус 1,5 с до него — настоящие против контрольных, шаги E",
    "пара колёс: корреляция вдоль оси колеса №1 и №2 за 1 с после начала залпа (отсчёты через ведущего) — настоящие "
    "против контрольных, шаги E",
]
GROUND = ("заземление: агенты на месте G (датчик — окна в случайные моменты, p3=2) и агенты колёс без датчика "
          "(шумовой источник: аппаратный ГСЧ, окна по часам раз в оборот 0,82 с, p3=1) — во всех шагах одинаково, в залпе"
          if A.noise else "заземление: только агенты на месте G; агенты колёс без датчика стоят")
RULE = ("достоверно — |z| ≥ 4 с поправкой на число главных проверок и тот же знак в обеих половинах серии (ABC и CBA); "
        "зависимость от расстояния — только если отличие между расстояниями достоверно тем же правилом; "
        "до конца серии разбор не показывает, какой вид залпа какой")
SPIN, MODE, STEADY = 20, 8, 5              # установление, с: разгон · смена окон · только поле
OVER = 11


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


def plan_doc(gaps, seed):
    rng = random.Random(seed)
    first = list(gaps)
    rng.shuffle(first)
    order = first + first[::-1]                # ABC CBA: линейный дрейф серии одинаков у всех расстояний
    blocks = [{"n": i + 1, "gap": g, "half": 1 if i < len(first) else 2, "seed": rng.randrange(1 << 30)}
              for i, g in enumerate(order)]
    return {"what": "пара колёс, старая установка (docs/pair.md)", "version": 2, "gaps": list(gaps), "blocks": blocks,
            "step_min": A.step_min, "rpm": A.rpm, "level": A.level, "volley": VOLLEY, "p3": P3, "field": FIELD,
            "conditions": {k: v[0] for k, v in COND.items()}, "controls": CTRL,
            "order": "в блоке ABBA BAAB: C E E C E C C E или E C C E C E E C (зерно блока)",
            "primary": PRIMARY, "rule": RULE, "ground": GROUND}


# ---------- план ----------
if A.plan:
    gaps = [float(x) for x in A.gaps.replace(";", ",").split(",") if x.strip()]
    if len(gaps) < 2 or len(set(gaps)) != len(gaps):
        sys.exit("--gaps: два и больше разных расстояния, через запятую")
    os.makedirs(os.path.dirname(A.plan_file), exist_ok=True)
    if os.path.exists(A.plan_file):
        sys.exit(f"план уже записан: {A.plan_file} — после записи его не меняют (новая серия — новым файлом)")
    text = json.dumps(plan_doc(gaps, random.SystemRandom().randrange(1 << 30)), ensure_ascii=False, indent=1,
                      sort_keys=True)
    open(A.plan_file, "w", encoding="utf-8").write(text)
    doc = json.loads(text)
    print(f"план записан: {A.plan_file}\nхеш sha256: {hashlib.sha256(text.encode()).hexdigest()}")
    print("блоки: " + " · ".join(f"{b['n']}: {b['gap']:g} см" for b in doc["blocks"]))
    sys.exit(0)

if os.path.exists(A.plan_file):
    text = open(A.plan_file, encoding="utf-8").read()
    PLAN = json.loads(text)
    SHA = hashlib.sha256(text.encode()).hexdigest()
    same = all(PLAN.get(k) == v for k, v in (("step_min", A.step_min), ("rpm", A.rpm), ("level", A.level),
                                              ("volley", VOLLEY), ("p3", P3), ("rule", RULE), ("primary", PRIMARY),
                                              ("ground", GROUND), ("field", FIELD),
                                              ("conditions", {k: v[0] for k, v in COND.items()})))
    if not same:
        sys.exit("план в файле не совпадает с этим запуском (--step-min, --rpm, --level, --no-noise или сам скрипт меняли "
                 "после записи плана)")
    if not A.block or not 1 <= A.block <= len(PLAN["blocks"]):
        sys.exit(f"нужен --block от 1 до {len(PLAN['blocks'])}")
    BLK = PLAN["blocks"][A.block - 1]
    TAG = f"план {SHA[:8]}"
    NB = len(PLAN["blocks"])
else:
    if A.gap is None:
        sys.exit("план не записан: --plan --gaps … (серия) или --gap СМ (черновик, пилот)")
    print("◐ план не записан — блок пойдёт черновиком (пилот): в выводы серии не идёт")
    SHA, TAG, NB = "", "черновик", 1
    BLK = {"n": A.block or 1, "gap": A.gap, "half": 1, "seed": random.randrange(1 << 30)}
GAP = float(BLK["gap"])

# ---------- состав ----------
fleet = [b for b in get("/api/fleet")["agents"] if not b.get("retired") and b.get("kind") in ("A", "B")]
live = {a["mac"]: a for a in get("/api/dash")["agents"] if a.get("mac")}
ID = {b["mac"]: b["id"] for b in fleet}
nm = lambda ms: " ".join(f"№{ID.get(m, '?')}" for m in ms) or "—"
ACT, IDLE, G, NOISE, EMU, OFF, NOFW = {"1": [], "2": []}, [], [], [], set(), [], []
srcs = lambda a: [int(x.get("src") or 0) for x in (a.get("p3") or {}).get("s") or []]   # 0 ICM-20948 · 1 ICM-42688 · 2 шум
for b in sorted(fleet, key=lambda b: b["id"]):
    a = live.get(b["mac"]) or {}
    on = a.get("status") in ("online", "late", "quiet")
    sr = srcs(a)
    if sr and all(x == 2 for x in sr):
        EMU.add(b["mac"])                      # датчика нет: шумовой источник
    if b.get("slot") == "G":
        (G if on else OFF).append(b["mac"])
        continue
    w = str(b.get("wheel"))
    if b.get("slot") in ("coil", "S") or w not in ACT:
        continue
    if not on:
        OFF.append(b["mac"])
        continue
    if int(a.get("sens") or 0) & 1:            # датчик обода ICM-42688
        ACT[w].append(b["mac"])
        if 1 not in sr:                        # прошивка без окон по датчику обода
            NOFW.append(b["mac"])
    elif b["mac"] in EMU and A.noise:
        NOISE.append(b["mac"])                 # без датчика, шумовой источник: заземление
    else:
        IDLE.append(b["mac"])                  # прошивка без шумового источника (или --no-noise): стоит
WIT = [a for a in live.values() if (a.get("kind") == "S" or a.get("ph")) and a.get("status") in ("online", "late", "quiet")]   # статика, телефон
W1, W2 = ACT["1"], ACT["2"]
ALL = W1 + W2
GR = G + NOISE                                 # заземление: место G и шумовые агенты колёс
GMIN = len(ALL) if A.ground_min is None else A.ground_min


def group(win):
    """Одна группа на шаг (залп общий на весь состав): в окнах (p3=1) или в случайные моменты (p3=2) — агенты с
    датчиком; заземление с датчиком — p3=2, шумовое — p3=1 (по часам раз в оборот), во всех шагах одинаково.
    Слоты залпа: сначала агенты колёс, потом заземление — до 16."""
    order = ALL + GR
    inv = set(order[:VOLLEY_MAX])
    p3 = lambda m: (1 if win else 2) if m in ALL else 1 if m in EMU else 2
    own = {m: {"role": 0, "p3": p3(m), "vl": 1 if m in inv else 0, "gw": 1 if m in inv else 0} for m in order}
    return {"targets": order, "cfg": {**P3, **VOLLEY, "p3": 2}, "own": own, "label": "пара: окна" if win else "пара: случайно"}


rng = random.Random(BLK["seed"])
first = ["C", "E", "E", "C"] if rng.random() < 0.5 else ["E", "C", "C", "E"]
SEQ = first + [SWAP[c] for c in first]          # ABBA BAAB: суммы мест и их квадратов у C и E равны
MOT = {"pair": "opposite", "mode": "rpm", "dir": 1, "rpm": A.rpm}
STEPS = []
for i, code in enumerate(SEQ):
    desc, p3 = COND[code]
    prev = STEPS[-1] if STEPS else None
    s = {"name": f"{code} · {desc}", "minutes": A.step_min, "mot": MOT,
         "coil": {"1": "+", "2": "+", "level": A.level},
         "groups": [group(p3 == 1)], "quiet": False, "rest": False,
         "set": {"pair": code, "gap": f"{GAP:g}", "blk": str(BLK["n"]), "half": str(BLK["half"]), "pass": "1" if i < 4 else "2"},
         "layers": {"rot": "⟳⟲ навстречу", "field": {"1": "+", "2": "+"},
                    "w1": {"role": "gen", "way": "p3", "noise": "датчик"}, "w2": {"role": "gen", "way": "p3", "noise": "датчик"}}}
    if code in CTRL:
        s["control_for"] = f"{CTRL[code]} · {COND[CTRL[code]][0]}"
    else:
        s["control"] = True
    settle = SPIN if prev is None else MODE if prev["groups"] != s["groups"] else STEADY
    s["settle_s"] = round(settle * A.settle, 1)
    STEPS.append(s)

PROG = {"name": f"пара колёс · {GAP:g} см · блок {BLK['n']}/{NB} · {TAG}", "baseline_min": A.base_min,
        "baseline_mot": MOT if A.base_min else None, "repeat": 1, "shuffle": False, "settle_s": 8, "rest": 0, "z": 4,
        "confirm": 1, "redo": 1, "again": 0, "pause_lost": True, "static_spoil": True, "plan_sha": SHA,
        "targets": ALL + GR + IDLE, "steps": STEPS}

# ---------- план словами ----------
print(f"блок {BLK['n']}/{NB} ({TAG}) · между ободами {GAP:g} см · половина серии {BLK['half']}")
print(f"считают (датчик обода): колесо 1 — {nm(W1)} · колесо 2 — {nm(W2)}")
print(f"заземление: место G — {nm(G)} · шумовые агенты колёс (ГСЧ, по часам раз в оборот) — {nm(NOISE)}")
print(f"стоят: {nm(IDLE)} · свидетели: "
      + (" ".join(f"№{a.get('id')}" for a in WIT) or "—") + (f" · нет на связи: {nm(OFF)}" if OFF else ""))
print(f"колёса навстречу {A.rpm:g} об/мин · поле: {FIELD} · шаг {A.step_min:g} мин".replace(".", ","))
print("залп: без роутера (gw 1) — связь плат колёс с сервером через ведущего; такт излучения (ve 1) — в один миг на "
      "каналах 1, 6, 11; вид цикла — случайно у ведущего")
T = (A.base_min * 60 + 30 if A.base_min else 0)
if A.base_min:
    print(f"эталон статики при вращении {A.base_min:g} мин")
for i, s in enumerate(STEPS, 1):
    T += s["minutes"] * 60 + s["settle_s"] + OVER
    print(f"{i:3d}. {s['name']}" + ("  (контроль)" if s.get("control") else ""))
print(f"всего ≈ {T / 60:.0f} мин, поле — {len(SEQ) * A.step_min:g} мин".replace(".", ","))

bad = []
if not W1 or not W2:
    bad.append(f"нужен датчик на обоих колёсах: колесо 1 — {len(W1)}, колесо 2 — {len(W2)}")
if NOFW:
    bad.append(f"прошивка без окон по датчику обода: {nm(NOFW)} — нужна новая (OTA, по слову экспериментатора)")
if not WIT:
    bad.append("нет свидетеля: статический датчик между колёсами (место S) не на связи")
if len(order := ALL + GR) > VOLLEY_MAX:
    print(f"◐ в залпе {VOLLEY_MAX} плат из {len(order)}: {nm(order[VOLLEY_MAX:])} отдают находки сразу")
if len(GR) < GMIN:
    bad.append(f"заземления {len(GR)}, нужно {GMIN} (docs/safety.md: не меньше, чем считающих). Агенты колёс без "
               "датчика идут в заземление с новой прошивкой (шумовой источник; OTA — по слову экспериментатора); "
               "иначе — агенты на месте G или решение экспериментатора --ground-min 0")
elif GMIN < len(ALL):
    print(f"◐ заземления {len(GR)} при {len(ALL)} считающих — меньше, чем в docs/safety.md (решение экспериментатора)")
for b in bad:
    print("✗ " + b)
if not A.start:
    sys.exit(0)

# ---------- пуск ----------
if bad:
    sys.exit("не запускаем")
if OFF and not A.partial:
    sys.exit(f"не все на связи ({nm(OFF)}) — включите или --partial")
sg = get("/api/safety")
if not sg.get("on"):
    sys.exit("сторож безопасности выключен — включите: POST /api/safety {\"on\": true}")
low = {k: v for k, v in ((sg.get("now") or {}).get("v") or {}).items() if isinstance(v, (int, float)) and 1 < v < A.min_v}
if low:
    sys.exit("аккумуляторы ниже " + f"{A.min_v:g} В: " + ", ".join(f"{k} {v:.2f} В" for k, v in low.items()) + " — зарядите")
rig = get("/api/rig")
if rig.get("gap_cm") is None or abs(float(rig["gap_cm"]) - GAP) > 0.5:
    sys.exit(f"между колёсами на сервере {rig.get('gap_cm')} см, а в блоке {GAP:g} см: поставьте колёса и задайте "
             "расстояние в окне «между колёсами» (POST /api/rig {\"gap_cm\": …})")
if not A.no_ladder_check:
    now = time.time()
    ok = [p for p in get("/api/programs").get("list", [])
          if str(p.get("name") or "").startswith("лестница включения") and p.get("state") == "done"
          and now - float(p.get("t_stop") or 0) < 18 * 3600 and "сторож" not in str(p.get("note") or "")]
    if not ok:
        sys.exit("сегодня лестница включения не пройдена до конца (docs/safety.md, § 3) — сначала она")
d = get("/api/dash")
if d.get("program") or d.get("session"):
    sys.exit("уже идёт программа или сессия")
r = post("/api/program/start", {"program": PROG})
if not r.get("ok"):
    sys.exit(f"блок не запустился: {r.get('error')}")
say(f"блок {BLK['n']} — программа №{r.get('id')}; сторож: ток +{sg['cfg']['pct']} % и +{sg['cfg']['ma']} мА, "
    f"плата {sg['cfg']['tmax']} °C — ход на планшетке")
