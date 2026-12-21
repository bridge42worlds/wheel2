"""Модель поиска верха (прошивка p3_windows.cpp: вход по ea, чтение wd мс, верх — fit_top).

Колесо с 12 датчиками; обороты плавают; каждый датчик повёрнут как попало, у него свой радиус (k), сдвиг нуля
до ±50 мg по каждой оси (MPU-6050 по паспорту), шум ~8 мg на отсчёт, квант 1/8192 g. Датчик пишет 1000 записей
в секунду по своим часам. Прошивка опрашивает |a| раз в 5 мс, у порога — раз в 1 мс; вход — два опроса подряд
ниже ea; буфер сбрасывается при входе и читается через wd мс (на следующем такте задачи); верх — середина
«галочки» по записям. Сравниваем с настоящим верхом (радиус датчика смотрит вверх).

  python tools/top_sim.py [--sec 60] [--rpm 74] [--ea 100] [--wd 18] [--drift 3] [--bias 50] [--noise 8]
"""
import argparse
import math
import random
import sys

sys.stdout.reconfigure(encoding="utf-8")
G = 9.80665


def fit_top(m, dt):
    """Как p3::fit_top: m ≈ A + B·|t − t0|, t_i = (i + 0.5)·dt; t0 — грубо по записям, потом шагом 1/8."""
    n = len(m)
    if n < 7:
        return None

    def sse(c):
        u = [abs((i + 0.5) * dt - c) for i in range(n)]
        su, sm = sum(u), sum(m)
        suu = sum(x * x for x in u)
        sum_ = sum(x * y for x, y in zip(u, m))
        vu = suu - su * su / n
        B = (sum_ - su * sm / n) / vu if vu > 0 else 0
        A = (sm - B * su) / n
        return sum((y - A - B * x) ** 2 for x, y in zip(u, m)), B

    best = min(range(n), key=lambda i: sse((i + 0.5) * dt)[0])
    if best < 2 or best > n - 3:
        return None
    cands = [(best + 0.5 + k / 8) * dt for k in range(-8, 9)]
    bc = min(cands, key=lambda c: sse(c)[0])
    if sse(bc)[1] <= 0:
        return None
    return bc


def rot():
    """Случайный поворот (кватернион)"""
    q = [random.gauss(0, 1) for _ in range(4)]
    s = math.sqrt(sum(x * x for x in q))
    w, x, y, z = (v / s for v in q)
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec", type=float, default=60)
    ap.add_argument("--rpm", type=float, default=74)
    ap.add_argument("--ea", type=float, default=100, help="порог входа, мg")
    ap.add_argument("--wd", type=float, default=18, help="время чтения, мс")
    ap.add_argument("--drift", type=float, default=3, help="обороты плавают на ±столько %")
    ap.add_argument("--bias", type=float, default=50, help="сдвиг нуля до ±столько мg по оси")
    ap.add_argument("--cal", type=float, default=None, metavar="МG",
                    help="вычитать сдвиг, найденный калибровкой с ошибкой до ±МG по оси (tools/test_p3cal.py: в плоскости ~2)")
    ap.add_argument("--noise", type=float, default=8, help="шум на отсчёт, мg")
    ap.add_argument("--rspread", type=float, default=3, help="радиусы датчиков ±столько %")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    random.seed(a.seed)

    w0 = a.rpm * 2 * math.pi / 60
    r0 = G / (w0 * w0)                      # k = 1 на номинальной скорости
    NS = 12
    sens = []
    for j in range(NS):
        sens.append(dict(ang=math.radians(30 * j + random.uniform(-3, 3)),   # где стоит на ободе — не точно
                         r=r0 * (1 + random.uniform(-a.rspread, a.rspread) / 100), R=rot(),
                         b=[random.uniform(-a.bias, a.bias) / 1000 for _ in range(3)],
                         bc=None,
                         ph=random.random() * 1e-3,         # фаза часов датчика
                         st="wait", armed=False, below=0, next_poll=0.0, t_end=0, t_in=0,
                         errs=[], pos=[], nohit=0, wins=0, last_in=0.0, mins=[]))
    for s_ in sens:                          # найденный калибровкой сдвиг: настоящий + ошибка калибровки
        s_["bc"] = [b + random.uniform(-(a.cal or 0), a.cal or 0) / 1000 for b in s_["b"]]

    dt = 1e-4                                # шаг модели 0,1 мс
    t, phi = 0.0, 0.0                        # угол колеса
    walk = 0.0
    hist = []                                # (t, phi, w, alpha) для настоящего верха и показаний
    w_prev = w0

    def omega(t):
        nonlocal walk
        # плавный дрейф: медленная волна ±drift/2 и сглаженное блуждание (колесо тяжёлое — скачков скорости нет)
        walk += random.gauss(0, 3e-6)
        walk = max(-a.drift / 200, min(a.drift / 200, walk))
        return w0 * (1 + 0.5 * a.drift / 100 * math.sin(2 * math.pi * t / 7.3) + walk)

    def reading(s, th, w, al):
        """Показание акселерометра датчика, g: f = a − g в плоскости колеса, повёрнуто в датчик, + сдвиг + шум"""
        k = w * w * s["r"] / G
        at = al * s["r"] / G
        # в осях колеса — от оси наружу, по ходу, вдоль оси: центростремительное стоит, тяжесть (1 g вверх)
        # вращается; θ — от верха
        f = [-k + math.cos(th), -math.sin(th) + at, 0.0]
        R = s["R"]
        v = [sum(R[i][c] * f[c] for c in range(3)) + s["b"][i] + random.gauss(0, a.noise / 1000) for i in range(3)]
        if a.cal:                                    # поправка калибровки: вычесть найденный сдвиг (с его ошибкой)
            v = [x - y for x, y in zip(v, s["bc"])]
        return [round(x * 8192) / 8192 for x in v]

    n_steps = int(a.sec / dt)
    tops = {j: [] for j in range(NS)}       # настоящие моменты верха
    samples = {j: [] for j in range(NS)}    # записи буфера текущего окна: модуль
    for step in range(n_steps):
        w = omega(t)
        al = (w - w_prev) / dt
        w_prev = w
        phi_new = phi + w * dt
        for j, s in enumerate(sens):
            th0 = (phi + s["ang"]) % (2 * math.pi)
            th1 = (phi_new + s["ang"]) % (2 * math.pi)
            if th1 < th0:                                     # прошёл верх
                frac = (2 * math.pi - th0) / ((th1 - th0) % (2 * math.pi) or 1e-9)
                tops[j].append(t + frac * dt)
            th = th1 if th1 < math.pi else th1 - 2 * math.pi  # −π..π, 0 — верх
            # часы датчика: запись в буфер раз в 1 мс
            if s["st"] == "in":
                tick = math.floor((t + dt - s["ph"]) * 1000) - math.floor((t - s["ph"]) * 1000)
                if tick:
                    v = reading(s, th, w, al)
                    samples[j].append(math.sqrt(sum(x * x for x in v)))
                if t >= s["t_end"] and math.floor(t * 1000) != math.floor((t - dt) * 1000):   # такт задачи 1 мс
                    m = samples[j][:]
                    samples[j] = []
                    s["st"] = "wait"
                    s["next_poll"] = t
                    s["wins"] += 1
                    s["mins"].append(min(m) if m else 0)
                    t0 = fit_top(m, 1000.0)                     # мкс от входа
                    if t0 is not None:
                        tt = s["t_in"] + t0 * 1e-6
                        s["pos"].append(t0 / (1000.0 * len(m)) * 1000)
                        near = min(tops[j], key=lambda x: abs(x - tt)) if tops[j] else None
                        if near is not None:
                            e = (tt - near) * w * 180 / math.pi             # градусы, по кругу ±180
                            s["errs"].append((e + 180) % 360 - 180)
                continue
            if t < s["next_poll"]:
                continue
            v = reading(s, th, w, al)
            am = math.sqrt(sum(x * x for x in v))
            thr = a.ea / 1000
            if am > thr + 0.4:
                s["armed"] = True
            entered = False
            if s["armed"] and am < thr:
                s["below"] += 1
                if s["below"] >= 2:
                    s["armed"], s["below"] = False, 0
                    s["st"], s["t_in"], s["t_end"] = "in", t, t + a.wd / 1000
                    samples[j] = []
                    s["last_in"] = t
                    entered = True
            else:
                s["below"] = 0
            if not entered:
                if t - s["last_in"] > 1.5 * 2 * math.pi / w:
                    s["nohit"] += 1
                    s["last_in"] = t
                fast = s["armed"] and am < thr + 0.15
                s["next_poll"] = t + (0.001 if fast else 0.005)
        phi = phi_new
        t += dt

    print(f"{a.sec:.0f} с, {a.rpm} об/мин ±{a.drift} %, вход {a.ea:.0f} мg, чтение {a.wd:.0f} мс, сдвиг нуля до ±{a.bias:.0f} мg, "
          f"шум {a.noise:.0f} мg, радиусы ±{a.rspread} %")
    print("датчик   k     окон  верх найден  ошибка верха: средняя  разброс  95 %   где в окне ‰  дно мg  без входа")
    allerr = []
    for j, s in enumerate(sens):
        e = s["errs"]
        allerr += e
        k = (w0 * w0 * s["r"]) / G
        if e:
            mu = sum(e) / len(e)
            sd = math.sqrt(sum((x - mu) ** 2 for x in e) / len(e))
            p95 = sorted(abs(x) for x in e)[int(0.95 * (len(e) - 1))]
            pos = sum(s["pos"]) / len(s["pos"])
            print(f"К{j + 1:<3} {k:6.3f} {s['wins']:6d} {len(e):8d}   {mu:+16.2f}° {sd:7.2f}° {p95:5.2f}° {pos:10.0f} "
                  f"{1000 * sum(s['mins']) / len(s['mins']):8.0f} {s['nohit']:8d}")
        else:
            print(f"К{j + 1:<3} {k:6.3f} {s['wins']:6d} {0:8d}   —  без входа {s['nohit']}")
    if allerr:
        allerr.sort(key=abs)
        mu = sum(allerr) / len(allerr)
        print(f"все: {len(allerr)} верхов, ошибка средняя {mu:+.2f}°, |ошибка| медиана {abs(allerr[len(allerr) // 2]):.2f}°, "
              f"95 % {abs(allerr[int(0.95 * (len(allerr) - 1))]):.2f}°, наибольшая {abs(allerr[-1]):.2f}°")


if __name__ == "__main__":
    main()
