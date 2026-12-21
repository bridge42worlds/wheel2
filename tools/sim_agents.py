"""Имитация агентов для проверки сервера и панели без плат.

    python tools/sim_agents.py [секунд] [--port 5015]

Лучше — с отдельным сервером, чтобы ни данные, ни команды не смешались с настоящими:
    python server/monitor.py --http 8091 --udp 5015 --data data/test/sim --no-beacon

Агенты шлют телеметрию на 127.0.0.1:<порт> в тех же форматах, что прошивка, и
принимают команды CFG на своём адресе 127.0.0.x:5007:
  №1 (127.0.0.1) — с ICM-42688 на ободе: колесо r = 450 мм, обороты ступенями по 30 с
       35 → 40 → 44,6 (невесомость) → 50 → 55 → 50 → 44,6 → 40 (за 4 минуты, переход 3 с);
       гироскоп врёт на +1,2 % (масштаб), у акселерометра смещение нуля (12, −8, 15) мg,
       шум 4 мg и вибрация 23 Гц 30 мg; обороты, k, форму кривой (пакет imc) считает тот
       же WheelTracker, что в прошивке — масштаб гироскопа он сам подстраивает по тяжести.
       Настоящие обороты (для «тахометра») — rpm_at(t) в этом файле;
  №2 (127.0.0.2) — с MLX90393: поле катушки 340 мкТл вдоль трубки плюс поле
       Земли 50 мкТл, вращающееся с колесом;
  три статических №40–42 (127.0.0.3–5, MAC …5a, …5b, …5c) — роль S: 500 Гц (1000 Гц,
       среднее по 2), тяжесть по z, белый шум 70 мкg/√Гц; у второго всегда
       линия сети 50 Гц. По расписанию (с запуска):
         каждые 75 с, начиная со 180-й, — толчок у всех сразу (15 Гц, 15 мg);
         300–420 с — линия 37 Гц 400 мкg по z у первого;
         480–540 с — у третьего значения кратны 256 (грубый режим датчика).
       Первые три минуты чистые — успеть записать эталон.
  --gens N — ещё N простых генераторов (№21…, 127.0.0.6…). У первых двух — аккумулятор
       шины (INA219: напряжение садится под нагрузкой).
  --pair — пара колёс (docs/pair.md): второй агент с ICM-42688 на ободе №4 (127.0.0.29), окна фазы 3
       по датчику обода у №1 и №4; генераторы --gens — платы без датчика с шумовым источником (src 2,
       окна по часам раз в оборот: заземление). --pair-effect МКГ — подложенный «эффект» для проверки разбора.
  --mot — агент моторов №30 и агенты катушек №31, №32 (роль 3, 127.0.0.30–32): команды
       MOT a=… b=… r=… w=… — мосты плавно идут к цели, нет команд w с — встают (сторож);
       в телеметрии mot. Катушкой агент становится по составу: место «coil» и колесо.
Все генераторы, получив run=1, «считают»: простые и кандидаты растут (сообща — медленнее),
поглотитель (role=1) принимает простые и выпускает кадры; под счётом агент греется к 63 °C,
стоя — остывает к 46 °C. Новый номер настройки (cid) — счётчики с нуля, кроме остановки (run 1 → 0) с той
же работой: итоги замирают — как keep_stats в прошивке. Молчание (tl 2) — молчат и пакеты обода и поля.
"""
import argparse, base64, json, math, os, random, socket, sys, threading, time
from collections import deque

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
from analysis import G, WheelTracker   # noqa: E402
import p3cal                          # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("seconds", nargs="?", type=float, default=300)
ap.add_argument("--port", type=int, default=5005)
ap.add_argument("--gens", type=int, default=0, help="ещё N простых генераторов (№21…)")
ap.add_argument("--mot", action="store_true", help="агент моторов №30 и агенты катушек №31, №32")
ap.add_argument("--pair", action="store_true", help="второй агент с ICM-42688 на ободе (№4) — пара колёс (docs/pair.md)")
ap.add_argument("--pair-effect", type=float, default=0, metavar="МКG",
                help="подложить «эффект» для проверки разбора: после настоящих залпов 0,5 с свидетели +МКG по z, "
                     "а у агентов обода 1 с общий сигнал 10 мg вдоль оси")
ap.add_argument("--spike", type=float, default=0, help="через столько секунд ток пар вырастет на 60 %% на 20 с "
                "(проверка сторожа безопасности, docs/safety.md § 4)")
ARGS = ap.parse_args()
DUR = ARGS.seconds
SRV = ("127.0.0.1", ARGS.port)
R = 0.45
stop = threading.Event()
T_START = time.time()


RPM_STEPS = (35.0, 40.0, 44.6, 50.0, 55.0, 50.0, 44.6, 40.0)    # по 30 с: ровные обороты — для калибровки обода
GYRO_SCALE = 1.012                                 # гироскоп показывает на 1,2 % больше
ACC_BIAS = (0.012, -0.008, 0.015)                  # смещение нуля акселерометра, g (в осях датчика)


def rpm_at(t):
    i, x = int(t // 30) % len(RPM_STEPS), t % 30
    a, b = RPM_STEPS[i - 1], RPM_STEPS[i]
    return a + (b - a) * min(1.0, x / 3.0)        # переход 3 с, дальше ровно


# настройки счёта (как same_work в прошивке): всё, кроме номера, run и параметров «на ходу»
WORK_KEYS = ("src", "bits", "nb", "all", "td", "mode", "nr", "k", "pre", "cpu", "role", "sm", "sf", "cf", "sh", "bgr")


AG = {}                      # номер → имитатор: посредник «слышит» участников залпа
# Фаза колёс (по попаданиям, vl=2): отставание колеса 2 от колеса 1, °. Без поправки уходит (моторы разные), с поправкой
# агента моторов (MOT ph=…) сходится к заданному за несколько секунд — как на модели tools/pass_sim.py.
PH = {"d12": random.uniform(0, 360), "lag10": -1, "pb": 1, "err": 0.0, "trim": 0.0, "i": 0.0, "t": time.time()}


def phase_step(now):
    """Фаза колёс за прошедшее время: уход 3 °/с без поправки; с поправкой ПИ (1,3 ‰/°, 0,4 ‰/(°·с)) — к отставанию."""
    dt = min(1.0, now - PH["t"])
    PH["t"] = now
    if PH["lag10"] >= 0:
        e = (PH["d12"] - PH["lag10"] / 10.0 + 180.0) % 360.0 - 180.0
        if abs(e) < 90:
            PH["i"] = max(-100.0, min(100.0, PH["i"] + 0.4 * e * dt))
        PH["trim"] = max(-120.0, min(120.0, 1.3 * e + PH["i"]))
        PH["err"] = e
    else:
        PH["trim"] = PH["i"] = PH["err"] = 0.0
    # поправка 1 ‰ ≈ 0,6 °/с; мотор 2 слабее на 5 ‰ — без поправки колесо 2 отстаёт всё больше, 3 °/с
    PH["d12"] = (PH["d12"] + 0.6 * (5.0 - PH["trim"]) * dt + random.gauss(0, 0.2)) % 360.0


def is_prime(n):
    if n % 2 == 0:
        return False
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for a in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def rand_prime():
    while True:
        n = random.getrandbits(256) | (1 << 255) | 1
        if is_prime(n):
            return n


def vl_len(c):
    """Длина цикла залпа, с (как у счётчиков имитации): накачка vn оборотов, разброс, окно сервера."""
    return c["vn"] * 60.0 / 74.0 + c["vj"] / 1000 + c["vs"] / 1000 + 0.1


def vl_kind(k, vc):
    """Вид залпа цикла k: 0 — настоящий, 1 — контрольный; vc = 2 — случайно, один и тот же у всех плат."""
    return (1 if random.Random(k * 7919 + 13).random() < 0.5 else 0) if vc == 2 else int(vc)


def volley_now():
    """Идёт залп (кто-то из генераторов в нём): (длина цикла, vc, с какого момента) или None."""
    for a in list(AG.values()):
        if a.vl_since is not None:
            return vl_len(a.cfg), a.cfg["vc"], a.vl_since
    return None


def effect_on(t, span):
    """--pair-effect: момент t — в первых span с после начала настоящего залпа? Возвращает (цикл, с от начала) или None."""
    v = volley_now() if ARGS.pair_effect else None
    if not v:
        return None
    L, vc, since = v
    k = int((t - T_START) / L)
    dt = t - (T_START + k * L)
    if k < 0 or dt >= span or T_START + k * L < since or vl_kind(k, vc) != 0:
        return None
    return k, dt


class Agent:
    def __init__(self, ip, mac, aid, sk):
        self.ip, self.mac, self.id, self.sk = ip, mac, aid, sk
        AG[aid] = self
        self.cfg = {"cid": 0, "run": 0, "src": 1, "bits": 256, "nb": 8, "all": 0, "td": 1000, "mode": 0, "nr": 1,
                    "tmax": 70, "k": 24, "pre": 1, "cpu": 240, "txp": 20, "ping": 100, "led": 1, "tp": 1000,
                    "role": 0, "sm": 1, "sf": 0, "cf": 0, "sh": 0, "bgr": 0, "tl": 0, "tq": 0, "rmm": 450, "afs": 2,
                    "avg": 2,
                    "p3": 0, "win": 30, "wo": 0, "fm": 0, "vl": 0, "vm": 0, "vn": 5, "vj": 40, "vr": 1, "vs": 80, "vc": 0, "gw": 0, "gt": 20, "ve": 0,
                    "mg": 1, "kn": 0, "pp": 15, "ea": 100, "wd": 18,
                    "pc": 0, "c0x": 0, "c0y": 0, "c0z": 0, "c1x": 0, "c1y": 0, "c1z": 0}
        self.cal_pts, self.cal_t0, self.cal_seq, self.cal = [], None, 0, None   # калибровка медленным вращением (pc=1)
        self.pmn = {"pfx": 0.0, "ptrig": 0.0, "ptx": 0.0, "pskip": 0.0, "pheard": 0.0}   # по попаданиям: счётчики
        self.grp = []                                # слоты залпа (или группа): номера агентов
        self.fed = False                             # ICM-42688 на ободе: окна фазы 3 по нему, пакет p3 — всегда
        self.emu = False                             # датчика нет, шумовой источник (src 2): пакет p3 — всегда
        self.vl_since = None                         # с какого момента плата в залпе (журнал залпов "ev")
        self.axh = deque(maxlen=200)                 # обод: (время, вдоль оси мg или None) 20 Гц — ось вокруг залпа
        self.ax_k = {}                               # ведущий: до какого залпа ось участника уже отдана
        self.p3n = [{"wins": 0.0, "recs": 0.0, "cands": 0.0, "primes": 0.0} for _ in range(2)]
        self.vln = {"cyc": 0.0, "vol": 0.0, "bal": 0.0, "tx": 0.0, "syn": 0.0}
        self.rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rx.bind((ip, 5007))
        self.rx.settimeout(0.01)
        self.tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.tx.bind((ip, 0))
        self.seq = 0
        self.t0 = time.time()
        self.n = {"pr": 0.0, "cand": 0.0, "prx": 0.0, "stx": 0.0}
        self.cid_seen, self.temp, self.t_cnt, self.bat = 0, 46.0, time.time(), None

    def count(self):
        """Счёт за время с прошлой телеметрии: простые у генератора, принятые простые и кадры у поглотителя."""
        now = time.time()
        dt, self.t_cnt = now - self.t_cnt, now
        if self.cfg["cid"] != self.cid_seen:
            # как keep_stats в прошивке (config.h): остановка (run 1 → 0) с той же работой — итоги замирают, не обнуляются
            old, new = getattr(self, "cfg_seen", None) or {}, self.cfg
            same = all(old.get(k) == new.get(k) for k in WORK_KEYS)
            if not (same and old.get("run") == 1 and new.get("run") == 0):
                self.n = {k: 0.0 for k in self.n}
            self.cid_seen = self.cfg["cid"]
        self.cfg_seen = dict(self.cfg)
        run = self.cfg.get("run") == 1
        if run and self.cfg.get("role") == 1:
            self.n["prx"] += random.uniform(15, 25) * dt
            self.n["stx"] += random.uniform(8, 12) * dt
        elif run:
            rate = (8 if self.cfg.get("mode") == 1 else 28) * random.uniform(0.7, 1.3)
            self.n["pr"] += rate * dt
            self.n["cand"] += rate * 22 * dt
        self.temp += ((63.0 if run else 46.0) - self.temp) * (1 - math.exp(-dt / 40))
        if self.bat is not None:                     # пара 18650 под нагрузкой: садится, ток — по делу агентов
            self.bat["i"] = (1400.0 if run else 600.0) * random.uniform(0.95, 1.05)
            if ARGS.spike and ARGS.spike <= time.time() - T_START < ARGS.spike + 20:
                self.bat["i"] *= 1.6                 # --spike: ток вырос — сторож должен поднять тревогу
            self.bat["v"] -= self.bat["i"] / 1000 * dt * 0.00012
            self.bat["q"] += self.bat["i"] * dt / 3600
            self.bat["n"] += 1

    def head(self, typ):
        ms = int((time.time() - self.t0) * 1000)
        return {"v": 2, "type": typ, "mac": self.mac, "id": self.id, "fw": "sim", "sk": self.sk, "seq": self.seq,
                "up": ms // 1000, "ms": ms}

    def phase3(self, dt):
        """Фаза 3, как в прошивке: пакет "p3" (два датчика ICM-20948, окна невесомости при 74 об/мин; p3=2 — заземление:
        окна той же длины в случайные моменты, в среднем раз в оборот — счёт тот же, "on" = режим) и пакет "vl"
        (залп: общее время от ведущего, такты, баланс). Счётчики растут, пока run=1; сменился номер — с нуля."""
        c = self.cfg
        if c["cid"] != getattr(self, "p3_cid", None):
            self.p3_cid = c["cid"]
            for x in self.p3n:
                x.update({k: 0.0 for k in x})
            self.vln = {k: 0.0 for k in self.vln}
        T = 60.0 / 74.0                              # оборот, с
        run = c.get("run") == 1
        one = self.fed or self.emu                   # ICM-42688 обода или шумовой источник — один «датчик», 200 Гц
        if (c.get("p3") and c.get("role") == 0) or one:
            sens = self.p3n[:1] if one else self.p3n
            hz = 200.0 if one else 1125.0
            for x in sens:
                if run and c.get("p3") and c.get("role") == 0:
                    w = dt / T
                    r = w * c["win"] / 360.0 * T * hz
                    x["wins"] += w
                    x["recs"] += r
                    x["cands"] += r
                    x["primes"] += r / 88.6 * random.uniform(0.6, 1.4)
            cal = {"cal": p3cal.seg_to_tel(self.cal_seq, self.cal)} if self.cal and self.fed else {}
            cb = [c["c0x"], c["c0y"], c["c0z"]]
            cbk = {"cb": cb} if any(cb) and self.fed else {}
            self.send({**self.head("p3"), "pc": c.get("pc", 0), "on": c["p3"] if run else 0, "win": c["win"], "wo": c["wo"], "fm": c["fm"], "free": 4,
                       "finds": int(sum(x["primes"] for x in sens)),
                       "s": [{"i": i, "src": 2 if self.emu else 1 if self.fed else 0, "bus": i, "addr": 0 if one else 104,
                              "who": 0 if one else 234, "fifo": 0 if one else 4096, "mag": 0 if one else 1,
                              "err": 0, "cfg": [0] * 6 if one else [1, 2, 0, 1, 0, 1], "st": 0,
                              "w": 0 if self.emu else round(2 * math.pi / T, 3), "k": 0 if self.emu else 1.0,
                              "a": round(random.uniform(0, 2), 3), "wins": int(x["wins"]), "drop": 0, "trunc": 0,
                              "recs": int(x["recs"]), "cands": int(x["cands"]), "primes": int(x["primes"]),
                              "us": int(x["cands"] * 900), "last": [0] * 8, **(cal if i == 0 else {}),
                              **(cbk if i == 0 else {})} for i, x in enumerate(sens)]})
        part = c.get("vl") and run and c.get("role") == 0 and not c.get("vm") and self.id in self.grp
        if part and self.vl_since is None:
            self.vl_since = time.time()
        elif not part:
            self.vl_since = None
        if c.get("vl"):
            master = bool(c.get("vm"))
            slot = self.grp.index(self.id) if self.id in self.grp else -1
            n = self.vln
            if run:
                cyc = dt / (c["vn"] * T + c["vj"] / 1000 + c["vs"] / 1000 + 0.1)
                n["cyc"] += cyc
                n["vol"] += cyc
                n["bal"] += cyc
                n["syn"] += 2 * cyc
                n["tx"] += 3 * c["vr"] * cyc if slot >= 0 else 2 * cyc
            ng = len(self.grp)
            p = {**self.head("vl"), "on": 1 if run else 0, "m": 1 if master else 0, "lock": 1 if run else 0, "slot": slot,
                 "cyc": int(n["cyc"]), "off": random.randint(-300, 300), "syn": int(n["syn"]), "miss": 0, "skip": 0,
                 "vol": int(n["vol"]), "bal": int(n["bal"]), "lbal": 1, "kind": 0, "own": random.randint(3, 12),
                 "tab": min(60, ng * 8), "h": [max(0, ng - 1)] * 3, "late": [random.randint(50, 200), random.randint(200, 600)],
                 "rssi": -48, "len": int(1000 * (c["vn"] * T + 0.3)), "tx": int(n["tx"]), "odrop": 0, "tfull": 0}
            if self.vl_since is not None:            # журнал залпов, как в прошивке: [цикл, начало мс, вид, своих, сошлись]
                L = vl_len(c)
                k1 = int((time.time() - T_START) / L)
                ev = [[k, int((T_START + k * L - self.t0) * 1000), vl_kind(k, c["vc"]), random.randint(0, 3), 1]
                      for k in range(max(0, k1 - 5), k1 + 1) if T_START + k * L >= self.vl_since]
                if ev:
                    p["ev"] = ev
            v = volley_now() if master and run else None
            if v:                                    # журнал залпов ведущего: своих 0, «сошлись» — у всех
                L, vc, since = v
                k1 = int((time.time() - T_START) / L)
                ev = [[k, int((T_START + k * L - self.t0) * 1000), vl_kind(k, vc), 0, 1]
                      for k in range(max(0, k1 - 5), k1 + 1) if T_START + k * L >= since]
                if ev:
                    p["ev"] = ev
            if master:
                p.update({"mc": int(n["cyc"]), "ms": int(n["syn"]), "mb": int(n["bal"]), "mlb": 1, "mk": 0, "mrev": c["vn"],
                          "mh": [ng] * 3})
            self.send(p)
            if c.get("vl") == 2:                     # по попаданиям: отчёт ведущего раз в секунду, а не по залпам
                if master and run:
                    self.pass_report(c, ng)
                return
            kv = int((time.time() - T_START) / v[0]) if v else int(n["cyc"])   # номер залпа — как в журнале залпов
            if master and run and kv != getattr(self, "vp_cyc", 0):     # посредник: отчёт о залпе серверу
                self.vp_cyc = kv
                part = [AG[i] for i in self.grp if i in AG]
                st = [[a.id, k, a.cfg["cid"], 0, 0, int(a.temp), int(a.bat["v"] * 1000) if a.bat else 0, 160, int(a.n["pr"]), int(a.n["cand"]),
                       int(sum(x["wins"] for x in a.p3n)), 0, 0, int(a.vln["vol"]), int(a.vln["bal"]), -48, -52,
                       1 if a.off_router() else 0, int(a.vln["vol"]) if a.cfg.get("ve") and a.off_router() else 0]
                      for k, a in enumerate(part)]
                self.send({**self.head("vp"), "cid": c["cid"], "cyc": self.vp_cyc, "kind": 0, "bal": 1, "ns": ng,
                           "h": [ng] * 3, "rev": 811, "nf": len(part), "rl": 0, "st": st})
                self.send({**self.head("vp"), "cid": c["cid"], "cyc": self.vp_cyc, "kind": 0,
                           "f": [[a.id, random.randint(0, 1), random.randint(0, 4000), "%064X" % rand_prime()] for a in part]})
                if v:                                # ось колеса участников с датчиком обода вокруг прошлых залпов
                    L, vc, since = v
                    rows = []
                    for a in part:
                        if not a.fed:
                            continue
                        k = int((time.time() - 1.06 - T_START) / L)     # последний залп, после начала которого прошла секунда
                        t0 = T_START + k * L
                        if k <= self.ax_k.get(a.id, -1) or t0 < since:
                            continue
                        self.ax_k[a.id] = k
                        h = list(a.axh)
                        xs = []
                        for j in range(40):
                            tj = t0 - 1.0 + 0.05 * j
                            near = min(h, key=lambda q: abs(q[0] - tj)) if h else None
                            xs.append(near[1] if near and abs(near[0] - tj) <= 0.03 else None)
                        rows.append([a.id, k, xs])
                    if rows:
                        self.send({**self.head("vp"), "cid": c["cid"], "cyc": self.vp_cyc, "kind": 0, "ax": rows})

    def pass_report(self, c, ng):
        """Ведущий «по попаданиям» (vl=2): раз в секунду — vp с pm=1: обороты колёс и фаза по меткам верха (pw), кто что
        прислал (ph), состояния участников со счётчиками излучений (st, 24 поля), находки (f)."""
        now = time.time()
        if now - getattr(self, "pm_t", 0.0) < 1.0:
            return
        dt = min(2.0, now - getattr(self, "pm_t", now - 1.0))
        self.pm_t = now
        self.vp_cyc = getattr(self, "vp_cyc", 0) + 1
        part = [AG[i] for i in self.grp if i in AG]
        rpm = rpm_at(now - T_START)
        per = rpm / 60.0 * 24 * dt                   # попаданий за отчёт на оба колеса (каждое — кадр находки)
        heard = []
        for k, a in enumerate(part):
            mine = per / max(1, len(part))           # свои кадры находки
            sk = per * random.uniform(0.0, 0.01)     # не излучил: шло окно своего датчика
            a.pmn["pfx"] += mine
            a.pmn["ptrig"] += per
            a.pmn["pskip"] += sk
            a.pmn["ptx"] += per - sk
            a.pmn["pheard"] += per - mine
            heard.append([k, round(mine), round(per - sk)])
        st = [[a.id, k, a.cfg["cid"], 0, 0, int(a.temp), int(a.bat["v"] * 1000) if a.bat else 0, 160, int(a.n["pr"]),
               int(a.n["cand"]), int(sum(x["wins"] for x in a.p3n)), 0, 0, 0, 0, -48, -52, 1 if a.off_router() else 0, 0,
               *[int(a.pmn[x]) for x in ("pfx", "ptrig", "ptx", "pskip", "pheard")]] for k, a in enumerate(part)]
        lock = PH["lag10"] >= 0
        pw = [int(rpm * 100), int(rpm * 100 * (1 + PH["trim"] / 7050.0)), int(PH["d12"] * 10), round(per / 2), round(per / 2),
              1 if lock else 0, int(PH["err"] * 10), int(PH["trim"])]
        self.send({**self.head("vp"), "cid": c["cid"], "cyc": self.vp_cyc, "kind": 0, "bal": 0, "ns": ng,
                   "h": [len(part), len(part), 0], "rev": int(60000 / max(1.0, rpm)), "nf": len(part), "rl": 0,
                   "pm": 1, "tms": int(dt * 1000), "pw": pw, "ph": heard, "st": st})
        nf = sum(1 for _ in range(int(per)) if random.random() < 0.28)   # ~0,28 простых на окно
        if nf and part:
            self.send({**self.head("vp"), "cid": c["cid"], "cyc": self.vp_cyc, "kind": 0,
                       "f": [[random.choice(part).id, random.randint(0, 1), random.randint(0, int(dt * 1000)),
                              "%064X" % rand_prime()] for _ in range(nf)]})

    def off_router(self):
        """Через посредника: генератор в залпе с gw — «без роутера», сам серверу не пишет."""
        c = self.cfg
        lead = any(a.cfg.get("vm") and a.cfg.get("vl") and a.cfg.get("run") == 1 for a in AG.values())   # ведущий молчит — плата сама возвращается
        return bool(lead and c.get("gw") and c.get("vl") and not c.get("vm") and c.get("run") == 1 and c.get("role") == 0)

    def set_list(self, k, v):
        if k == "grp":
            self.grp = [int(x) for x in v.split(",") if x.strip().isdigit()]

    def send(self, p):
        if self.cfg.get("tl") == 2 or self.off_router():
            return
        self.tx.sendto(json.dumps(p).encode(), SRV)

    def poll_cmd(self):
        try:
            data, _ = self.rx.recvfrom(4096)
        except socket.timeout:
            return
        if self.off_router():                        # без роутера команда сервера не доходит — только через посредника
            return
        self.apply_cmd(data.decode())

    def apply_cmd(self, text):
        data = text.encode()
        for tok in data.decode().split()[1:]:
            k, _, v = tok.partition("=")
            self.set_list(k, v)
            if k in self.cfg:
                try:
                    self.cfg[k] = int(v)
                except ValueError:
                    pass
        ack = {"v": 2, "type": "ack", "mac": self.mac, "id": self.id, "cid": self.cfg["cid"], "ok": 1, "err": ""}
        if not self.off_router():
            self.tx.sendto(json.dumps(ack).encode(), SRV)

    def tel(self, sens=0, extra=None):
        self.count()
        p = self.head("tel")
        p.update({"rssi": -40, "temp": round(self.temp, 1), "heap": 160000, "cpu0": 3.0, "cpu1": 0.0, "rf": 1, "st": 1,
                  "work": 100.0, "ts": 0, "udpf": 0, "wdisc": 0, "wrsn": 0, "age": 1.0,
                  "txr": self.cfg["txp"], "tls": self.cfg["tl"], "sens": sens, **self.cfg,
                  **{k: int(v) for k, v in self.n.items()}})
        if self.bat is not None:
            p["bat"] = {"v": round(self.bat["v"], 3), "i": round(self.bat["i"], 1), "q": round(self.bat["q"], 2),
                        "n": self.bat["n"], "a": 64, "err": 0}
        if extra:
            p.update(extra)
        self.send(p)


def rot_axis():
    """Ориентация датчика в трубке: ось колеса — по x датчика, к центру — по -z (как получилось)."""
    return [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]


def mul(m, v):
    return [sum(m[i][j] * v[j] for j in range(3)) for i in range(3)]


def run_imu(ag):
    tr = WheelTracker(r_mm=450)
    rot = rot_axis()
    fs, theta, t, nxt = 200, 0.0, 0.0, 1.0
    revs, rcs, samples, raw, n = [], [], [], [], 0
    last = time.time()
    while not stop.is_set():
        ag.poll_cmd()
        now = time.time()
        steps = int((now - last) * fs)
        if steps <= 0:
            time.sleep(0.005)
            continue
        last += steps / fs
        ta = last - steps / fs                       # настоящее время отсчёта — для подложенного эффекта
        for _ in range(steps):
            dt = 1 / fs
            t += dt
            ta += dt
            w = rpm_at(t) / 60 * 2 * math.pi
            theta += w * dt
            c, s = math.cos(theta), math.sin(theta)
            f_lab = (-w * w * R * c, -w * w * R * s + G, 0.0)
            f_body = [-(f_lab[0] * c + f_lab[1] * s) / G, (-f_lab[0] * s + f_lab[1] * c) / G, 0.0]
            vib = 0.03 * math.sin(2 * math.pi * 23 * t)              # вибрация колеса
            f = [v + b + vib * (i == 2) + random.gauss(0, 0.004) for i, (v, b) in enumerate(zip(mul(rot, f_body), ACC_BIAS))]
            e = effect_on(ta, 1.0)                   # --pair-effect: общий для обоих колёс сигнал вдоль оси (x датчика)
            if e:
                f[0] += 0.010 * math.sin(2 * math.pi * 3 * e[1] + random.Random(e[0]).random() * 6.283)
            wv = [v * GYRO_SCALE + random.gauss(0, 0.002) for v in mul(rot, [0, 0, w])]
            if ag.cfg.get("pc"):                     # калибровка, как прошивка: отрезок 6 с → окружность тяжести
                if ag.cal_t0 is None:
                    ag.cal_t0 = ta
                ag.cal_pts.append((ta - ag.cal_t0, [round(v * 8000) / 8000 for v in f]))
                if ta - ag.cal_t0 >= 6.0:
                    sg = p3cal.seg_fit([q[0] for q in ag.cal_pts], [q[1] for q in ag.cal_pts])
                    if sg:
                        ag.cal_seq += 1
                        ag.cal = sg
                    ag.cal_pts, ag.cal_t0 = [], None
            else:
                ag.cal_pts, ag.cal_t0 = [], None
            r = tr.add(f, wv, dt)
            if r:
                revs.append([round(r["t"], 2), round(r["period"], 4), round(r["rpm"], 3), round(r["k"], 4),
                             round(r["k_r"], 4), round(r["r_mm"], 1), round(r["fmin"], 4), round(r["fmax"], 4)])
                rcs.append([round(r["t"], 2), round(r["kc"], 4), round(r["a0"], 4), round(r["ph1"], 4),
                            None if r["eps"] is None else round(r["eps"], 5), round(r["gs"], 5), round(r["h2"], 4),
                            *[round(x, 4) for x in r["m"]], 1 if r["flat"] else 0])
            n += 1
            if n % 10 == 0:
                wf = tr.wheel_frame(f)
                ag.axh.append((ta, round(wf[2] * 1000) if wf else None))
                samples.append([round(x * 1000) for x in wf] if wf else [0, 0, 0, round(math.sqrt(sum(x * x for x in f)) * 1000)])
                raw.append([round(x * 2048) for x in f] + [round(x * 180 / math.pi * 16.4) for x in wv])
        if t >= nxt:
            nxt += ag.cfg["tp"] / 1000
            ag.tel(1, {"imu": {"addr": 104, "who": 71, "cfg": [15, 7, 7, 68], "err": 0}})
            ag.phase3(ag.cfg["tp"] / 1000)           # окна фазы 3 по ICM-42688 обода и залп
            ua = tr.axis_unit()
            p = ag.head("imu")
            p.update({"n": n, "hz": 200.0, "w": round(tr.w_now, 4), "t": 31.5, "revs": len(tr.revs),
                      "r_set": ag.cfg["rmm"], "err": 0, "rev": revs[-6:], "frame": 1 if tr.radial else 0,
                      "s": samples[-20:]})
            if ua and tr.radial:
                p["ax"] = [round(x * 1000) for x in ua]
                p["rd"] = [round(x * 1000) for x in tr.radial]
            if ag.cfg["tl"] != 2:                    # молчание: как прошивка — пакеты датчика тоже не уходят
                ag.send(p)
                q = ag.head("imr")
                q.update({"alsb": 2048, "glsb": 16.4, "raw": raw[-20:]})
                ag.send(q)
                c = ag.head("imc")
                c.update({"gs": round(tr.gs, 5), "rc": rcs[-6:]})
                ag.send(c)
            ag.seq += 1
            revs, rcs, samples, raw, n = [], [], [], [], 0


def run_mag(ag):
    t, nxt = 0.0, 1.0
    buf = []
    last = time.time()
    while not stop.is_set():
        ag.poll_cmd()
        now = time.time()
        if now - last < 0.05:
            time.sleep(0.01)
            continue
        last = now
        t += 0.05
        th = 2 * math.pi * rpm_at(t) / 60 * t
        b = [340 + random.gauss(0, 0.5), 50 * math.cos(th) + random.gauss(0, 0.5), 50 * math.sin(th) + random.gauss(0, 0.5)]
        buf.append(b)
        if t >= nxt:
            nxt += ag.cfg["tp"] / 1000
            ag.tel(2, {"mag": {"addr": 12, "gain": 7, "err": 0}})
            ab = [math.sqrt(sum(x * x for x in v)) for v in buf]
            p = ag.head("mag")
            p.update({"n": len(buf), "gain": 7, "err": 0, "b": [round(sum(v[i] for v in buf) / len(buf), 2) for i in range(3)],
                      "babs": round(sum(ab) / len(ab), 2), "bmin": round(min(ab), 2), "bmax": round(max(ab), 2),
                      "t": 30.0, "s": [[round(x * 10) for x in v] for v in buf[-20:]]})
            if ag.cfg["tl"] != 2:
                ag.send(p)
            ag.seq += 1
            buf = []


def run_gen(ag):
    """Простой генератор: только телеметрия раз в tp и счёт по команде."""
    nxt = time.time() + random.uniform(0, 1)
    while not stop.is_set():
        ag.poll_cmd()
        if time.time() >= nxt:
            nxt += ag.cfg["tp"] / 1000
            ag.tel(0)
            ag.phase3(ag.cfg["tp"] / 1000)
            ag.seq += 1
        time.sleep(0.02)


def run_mot(ag):
    """Агент моторов или катушки (роль 3): MOT a=… b=… r=… w=… — цель мостов в ‰ со знаком, разгон r мс до
    полной, сторож w с; CFG — как у всех. Телеметрия раз в tp: mot = {a: [цель, сейчас, состояние], b: …}."""
    ag.cfg.update({"role": 3, "run": 0})
    tgt, cur, ramp, wd = {"a": 0, "b": 0}, {"a": 0.0, "b": 0.0}, 500, 5
    t_cmd, wdf, last, nxt = time.time(), 0, time.time(), time.time()
    while not stop.is_set():
        try:
            data, _ = ag.rx.recvfrom(4096)
            toks = data.decode().split()
            kv = dict(t.partition("=")[::2] for t in toks[1:])
            if toks and toks[0] == "RLY":            # посредник: настройка участнику залпа — «по эфиру»
                to = int(kv.get("to", 0))
                if to in AG and " CFG " in data.decode():
                    AG[to].apply_cmd(data.decode().split(" ", 2)[2])
            elif toks and toks[0] == "MOT":
                for w in ("a", "b"):
                    if w in kv:
                        tgt[w] = max(-1000, min(1000, int(float(kv[w]))))
                if "ph" in kv:                       # фаза колёс: отставание колеса 2, десятые градуса (−1 — выкл)
                    PH["lag10"], PH["pb"] = int(float(kv["ph"])), int(float(kv.get("pb", PH["pb"])))
                ramp, wd = int(float(kv.get("r", ramp))), max(1, int(float(kv.get("w", wd))))
                t_cmd, wdf = time.time(), 0
            else:
                for k, v in kv.items():
                    ag.set_list(k, v)
                    if k in ag.cfg:
                        try:
                            ag.cfg[k] = int(v)
                        except ValueError:
                            pass
                ag.cfg["role"] = 3
                ack = {"v": 2, "type": "ack", "mac": ag.mac, "id": ag.id, "cid": ag.cfg["cid"], "ok": 1, "err": ""}
                ag.tx.sendto(json.dumps(ack).encode(), SRV)
        except socket.timeout:
            pass
        now = time.time()
        dt, last = now - last, now
        if now - t_cmd > wd and (tgt["a"] or tgt["b"]):          # сторож: команд не было — мосты встают
            tgt, wdf = {"a": 0, "b": 0}, 1
        for w in ("a", "b"):
            stp = 1000 * dt / max(0.05, ramp / 1000)
            cur[w] += max(-stp, min(stp, tgt[w] - cur[w]))
        if now >= nxt:
            nxt = now + ag.cfg["tp"] / 1000
            st = lambda w: 0 if not tgt[w] and abs(cur[w]) < 1 else 2 if abs(cur[w] - tgt[w]) < 1 else 1 if abs(tgt[w]) > abs(cur[w]) else 3
            phase_step(now)
            ag.tel(0, {"mot": {"a": [tgt["a"], round(cur["a"]), st("a")], "b": [tgt["b"], round(cur["b"]), st("b")], "wdf": wdf,
                               "ph": [1 if PH["lag10"] >= 0 else 0, PH["lag10"], PH["pb"], int(PH["err"] * 10), int(PH["trim"]), 300]}})
            ag.phase3(ag.cfg["tp"] / 1000)             # ведущий залпа — агент моторов
            ag.seq += 1


def run_static(ag, k):
    """Статический акселерометр, роль S: отсчёты осей пакетами "acc" по 140, tel раз в tp.
    В молчании отсчёты копятся (кольцо 12288), переполнилось — старые пропадают, как в прошивке."""
    hz, lsb = 500.0, 16384.0
    sig = 70e-6 * math.sqrt(hz / 2)
    rng = np.random.default_rng(100 + k)
    tilt = rng.normal(0, 0.01, 2)
    ring, head, sent, lost = np.zeros((12288, 3), np.int16), 0, 0, 0
    nxt_tel, mark_ms, last_pkt = 0.0, 0, 0.0
    ag.cfg.update({"role": 2, "led": 0})
    while not stop.is_set():
        ag.poll_cmd()
        now = time.time()
        due = int((now - ag.t0) * hz) - head                  # сколько отсчётов «набрал датчик»
        if due < 50:
            time.sleep(0.01)
            continue
        i = head + np.arange(due)
        t = i / hz
        g = rng.normal(0, sig, (due, 3))
        g[:, 0] += tilt[0]
        g[:, 1] += tilt[1]
        g[:, 2] += 1.0
        el = now - T_START
        if k == 1:                                            # сеть 50 Гц — и в эталоне, и всегда
            g[:, 2] += 150e-6 * np.sin(2 * np.pi * 50 * t)
        if k == 0 and 300 <= el < 420:
            g[:, 2] += 400e-6 * np.sin(2 * np.pi * 37 * t)
        if el >= 180:                                         # толчок у всех сразу — каждые 75 с
            tk = math.floor((el - 180) / 75) * 75 + 180       # последний толчок, с от запуска имитации
            m = (i - (T_START + tk - ag.t0) * hz) / hz        # с от толчка для каждого отсчёта
            on = (m >= 0) & (m < 1.5)
            kick = 0.015 * np.exp(-m[on] / 0.15) * np.sin(2 * np.pi * 15 * m[on])
            g[on, 0] += kick
            g[on, 2] += kick / 2
        if ARGS.pair_effect:                                  # --pair-effect: 0,5 с после настоящего залпа тяжесть больше
            for j in range(due):
                if effect_on(ag.t0 + t[j], 0.5):
                    g[j, 2] += ARGS.pair_effect * 1e-6
        raw = np.clip(np.round(g * lsb), -32767, 32767).astype(np.int64)
        if k == 2 and 480 <= el < 540:
            raw = (raw // 256) * 256
        ring[i % len(ring)] = raw.astype(np.int16)
        head += due
        mark_ms = int((now - ag.t0) * 1000)
        quiet = ag.cfg["tl"] == 2
        if not quiet and now >= nxt_tel:
            nxt_tel = now + ag.cfg["tp"] / 1000
            ag.send({**ag.head("tel"), "rssi": -45, "temp": 38.0 + k, "heap": 180000, "cpu0": 2.0, "cpu1": 1.0,
                     "udpf": 0, "wdisc": 0, "wrsn": 0, "role": 2, "cid": ag.cfg["cid"], "run": ag.cfg["run"],
                     "cpu": ag.cfg["cpu"], "txp": ag.cfg["txp"], "txr": ag.cfg["txp"], "led": ag.cfg["led"],
                     "tp": ag.cfg["tp"], "tl": ag.cfg["tl"], "tq": ag.cfg["tq"], "tls": ag.cfg["tl"],
                     "afs": ag.cfg["afs"], "avg": ag.cfg["avg"], "sens": 1,
                     "imu": {"addr": 104, "who": 71, "cfg": [3, 15, 102, 48], "fifo": [64, 5, 21], "err": 0, "ovf": 0},
                     "acc": {"ok": 1, "odr": 1000, "avg": 2, "afs": 2, "lsb": lsb, "hz": hz, "raw": head * 2,
                             "out": head, "bad": 0, "rderr": 0, "cap": len(ring), "wait": head - sent, "lost": lost,
                             "t": 31.0 + k}})
            ag.seq += 1
        if quiet:
            continue
        if head - sent > len(ring):
            lost += head - len(ring) - sent
            sent = head - len(ring)
        while head - sent >= 140 or (head > sent and now - last_pkt > 0.3):
            n = min(140, head - sent)
            part = ring[np.arange(sent, sent + n) % len(ring)]
            p = {"v": 2, "type": "acc", **{kk: v for kk, v in ag.head("acc").items() if kk not in ("v", "type")},
                 "i0": sent, "n": n, "hz": hz, "avg": 2, "afs": 2, "lsb": lsb, "mi": head, "mms": mark_ms,
                 "t": 31.0 + k, "lost": lost, "b64": base64.b64encode(part.astype("<i2").tobytes()).decode()}
            ag.tx.sendto(json.dumps(p, separators=(",", ":")).encode(), SRV)
            sent += n
            last_pkt = now


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    # в реестре плата №1 (…a0:18) списана, и состав её не берёт — для пары колёс у №1 адрес вне реестра
    a1 = Agent("127.0.0.1", "68:ee:8f:51:a0:1e" if ARGS.pair else "68:ee:8f:51:a0:18", 1, "prime_lab")
    a2 = Agent("127.0.0.2", "68:ee:8f:51:ae:20", 2, "prime_lab")
    st = [Agent(f"127.0.0.{3 + k}", f"68:ee:8f:00:00:5{'abc'[k]}", 40 + k, "prime_lab") for k in range(3)]   # статические №40–42
    a1.fed = True                                     # ICM-42688 обода: окна фазы 3 по нему (прошивка docs/pair.md)
    ths = [threading.Thread(target=run_imu, args=(a1,), daemon=True),
           threading.Thread(target=run_mag, args=(a2,), daemon=True)]
    if ARGS.pair:                                     # второе колесо со своим ICM-42688
        a4 = Agent("127.0.0.29", "68:ee:8f:51:a0:1c", 4, "prime_lab")
        a4.fed = True
        ths.append(threading.Thread(target=run_imu, args=(a4,), daemon=True))
    ths += [threading.Thread(target=run_static, args=(a, k), daemon=True) for k, a in enumerate(st)]
    for k in range(ARGS.gens):
        g = Agent(f"127.0.0.{6 + k}", f"68:ee:8f:00:01:{k:02x}", 21 + k, "prime_lab")
        if k < 2:
            g.bat = {"v": 8.15 - 0.5 * k, "i": 600.0, "q": 0.0, "n": 0}
        g.emu = ARGS.pair                             # пара колёс: генераторы — платы без датчика, шумовой источник
        ths.append(threading.Thread(target=run_gen, args=(g,), daemon=True))
    if ARGS.mot:
        for k, aid in enumerate((30, 31, 32)):
            ths.append(threading.Thread(target=run_mot, args=(Agent(f"127.0.0.{30 + k}", f"68:ee:8f:00:02:{aid:02x}", aid, "prime_lab"),), daemon=True))
    for th in ths:
        th.start()
    print(f"имитация {DUR:.0f} с на порт {SRV[1]}: №1 колесо" + (", №4 второе колесо" if ARGS.pair else "")
          + (f", эффект {ARGS.pair_effect:g} мкg после настоящих залпов" if ARGS.pair_effect else "") + ", №2 поле, статические …5a …5b …5c"
          + (f", генераторы №21–{20 + ARGS.gens}" + (" (без датчика, шумовой источник)" if ARGS.pair else "") if ARGS.gens else "") + (", моторы №30, катушки №31 №32" if ARGS.mot else ""), flush=True)
    time.sleep(DUR)
    stop.set()
    print("конец", flush=True)


if __name__ == "__main__":
    main()
