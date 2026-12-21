"""Модель цикла «по попаданиям» (vl=2) и фазы колёс — проверка без плат (docs/phase3.md, раздел 13).

    python tools/pass_sim.py [--sec 60] [--rpm 74] [--win 8] [--pp 15] [--mg 0|1] [--mismatch 4] [--seed 1]
                             [--no-lock] [--svg путь.svg]

Что изображено (числа — те же, что в прошивке: volley.cpp, motor.cpp, p3_windows.cpp):
  два колеса по 12 датчиков, К1–К12 и К13–К24, датчики через 30° (с ошибкой установки ±0,5°), 6 агентов на колесо
  по 2 соседних датчика; моторы — инерция 0,4 с, у мотора 2 сила на mismatch % больше, шум нагрузки;
  окно датчика ±win/2 вокруг верха; агент видит вход по порогу (дрожание 0,3 мс), верх = вход + путь до верха;
  счёт окна: чтение буфера 7 мс (+11 мс ожидание поля при mg=1), 0,26 мс на кандидата, 8,5 мс на простое,
  записей 1125 в секунду, простое — одно на 88,6 кандидата;
  щель: находка уходит в щель 1 после своего верха (после окна следующего попадания), посередине щели — p_slot;
  эфир 24 Мбит/с: кадр находки и 12 таблиц разом, радио каждой платы слушает эфир и ждёт (CSMA: 28 мкс + случайно
  0–15 слотов по 9 мкс; совпали слоты — столкновение, но кадр всё равно излучён);
  плата не излучает, если идёт окно её датчика (p_emit); ведущий в таблицах не участвует;
  ведущий: оборот по повторному верху того же датчика, фаза колёс d12 по меткам (m_mark);
  агент моторов: поправка ПИ колесу 2 раз в 20 мс (phase_step); сервер раз в секунду держит обороты колеса 1 (ПИ
  по оборотам из отчёта ведущего), колесу 2 — тот же ШИМ, что колесу 1 (поправка — у агента моторов).

Что проверяет: звучал ли эфир во время чьего-нибудь окна; излучили ли все 12 на каждую находку; влезает ли пачка в
щель; сходится ли фаза к заданному отставанию (pp градусов) и как ровно держится.
"""
import argparse
import heapq
import math
import random
import sys

sys.stdout.reconfigure(encoding="utf-8")

ap = argparse.ArgumentParser()
ap.add_argument("--sec", type=float, default=60.0)
ap.add_argument("--rpm", type=float, default=74.0)
ap.add_argument("--win", type=float, default=8.0, help="ширина окна, градусы (±win/2)")
ap.add_argument("--pp", type=float, default=15.0, help="шаг попаданий, градусы; отставание колеса 2 — столько же")
ap.add_argument("--mg", type=int, default=0, help="1 — ждать замер поля после окна (11 мс)")
ap.add_argument("--mismatch", type=float, default=4.0, help="мотор 2 сильнее на столько %%")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--no-lock", action="store_true", help="без поправки фазы (как сейчас: только обороты)")
ap.add_argument("--svg", help="записать график ошибки фазы и поправки")
ap.add_argument("--kp", type=float, help="подбор: ‰ на градус (по умолчанию — как в прошивке)")
ap.add_argument("--ki", type=float, help="подбор: ‰ на градус·секунду")
A = ap.parse_args()
rnd = random.Random(A.seed)

# ---- прошивка: те же числа ----
PH_KP, PH_KI, PH_I_MAX, PH_TRIM_MAX, PH_I_ZONE, PH_DUTY_MAX, PH_STALE = 1.3, 0.4, 100.0, 120.0, 90.0, 790.0, 1.5
P_MARGIN = 0.001
P_USE = 0.006                                      # находка + пачка таблиц (3 мс) + запас для ведущего (3 мс)
SRV_KP, SRV_KI, SRV_IMAX, RPM_FULL = 4.0, 2.0, 300.0, 112.0
FIFO_S, MAG_S, CAND_S, PRIME_S, ODR, PRIME_P = 0.007, 0.011, 0.00026, 0.0085, 1125.0, 1 / 88.6
RATE = 24e6
DIFS, SLOT = 28e-6, 9e-6
RAMP = 500.0                                       # ‰ в секунду
DT = 0.0002

if A.kp is not None:
    PH_KP = A.kp
if A.ki is not None:
    PH_KI = A.ki
half = A.win / 2
K_ANGLE = [((k % 12) * 30.0 + rnd.gauss(0, 0.5)) for k in range(24)]   # где датчик на своём колесе, градусы
AGENT_OF = [k // 2 for k in range(24)]             # агенты 0–5 — колесо 1, 6–11 — колесо 2


def airtime(nbytes):
    return 20e-6 + (nbytes + 40) * 8 / RATE


class Wheel:
    def __init__(self, gain, phase0):
        self.gain = gain                            # об/мин на ‰
        self.rpm = 0.0
        self.ang = phase0                           # градусы, растёт по ходу
        self.duty = 0.0                             # что на мосте (с разгоном)
        self.goal = 0.0

    def step(self, dt):
        d = self.goal - self.duty
        self.duty += max(-RAMP * dt, min(RAMP * dt, d))
        load = 1.0 + 0.01 * math.sin(self.ang * math.pi / 180) + rnd.gauss(0, 0.003)
        self.rpm += (self.gain * self.duty / load - self.rpm) * dt / 0.4
        self.ang += self.rpm * 6.0 * dt


G1 = 73.0 / 705.0
wheels = [Wheel(G1, rnd.uniform(0, 360)), Wheel(G1 * (1 + A.mismatch / 100), rnd.uniform(0, 360))]

# ---- состояние ----
win_open = [None] * 24                              # время входа в окно или None
windows = []                                        # (t0, t1, k) — все окна (для проверки эфира)
events = []                                         # (время, порядок, вид, данные)
seq = 0
air = []                                            # (t0, t1, кто, что)
radio_free = 0.0                                    # эфир занят до
finds = []                                          # по каждому кадру находки: (t, k, излучили, пропустили, конец пачки)
ph = [dict(t_k=[0.0] * 12, T=0.0, t_last=0.0, t_prev=0.0, j_prev=0, dir=0, phi=0.0) for _ in range(2)]
d12 = None
d12_t = -1.0
ph_i = 0.0
ph_trim = 0.0
srv_i = [0.0, 0.0]
log = []                                            # (t, ошибка фазы, поправка, об/мин 1, об/мин 2)
stat = dict(viol=0, viol2=0, viol_find=0, late=0, burst_over=0, emits=0, emit_need=0, skips=0, coll=0)


def push(t, kind, data):
    global seq
    seq += 1
    heapq.heappush(events, (t, seq, kind, data))


def transmit(t_ready, nbytes, who, what):
    """Кадр в эфир: CSMA — ждать свободного эфира, плюс случайная пауза. Возвращает (начало, конец)."""
    global radio_free
    start = max(t_ready, radio_free) + DIFS + SLOT * rnd.randint(0, 15)
    end = start + airtime(nbytes)
    coll = start < radio_free                       # не бывает при этой модели, но оставим
    radio_free = max(radio_free, end)
    air.append((start, end, who, what))
    return start, end, coll


def check_air():
    """После прогона: какие кадры звучали во время чьего-нибудь окна (окна и кадры — по времени)."""
    ws = sorted(windows)
    i0 = 0
    for (s0, e0, who, what) in sorted(air):
        while i0 < len(ws) and ws[i0][1] < s0 - 0.2:
            i0 += 1
        for (a, b, k) in ws[i0:i0 + 40]:
            if a > e0:
                break
            if a < e0 and s0 < b:
                stat["viol"] += 1
                if s0 >= A.sec / 2:
                    stat["viol2"] += 1
                if what == "find":
                    stat["viol_find"] += 1
                break


def own_window_open(agent, t):
    for k in (2 * agent, 2 * agent + 1):
        if win_open[k] is not None:
            return True
    return False


def m_mark(k, t):
    """Ведущий: метка верха датчика k (0..23) в момент t — как m_mark в volley.cpp."""
    global d12, d12_t
    w, j = (0 if k < 12 else 1), k % 12
    p = ph[w]
    if p["t_k"][j]:
        d = t - p["t_k"][j]
        if 0.3 < d < 3.0:
            p["T"] = 0.7 * p["T"] + 0.3 * d if p["T"] > 0 else d
    p["t_k"][j] = t
    if p["t_prev"] and p["T"] > 0 and t - p["t_prev"] < p["T"] / 8:
        dj = (j - p["j_prev"]) % 12
        if dj == 1 and p["dir"] < 10:
            p["dir"] += 1
        elif dj == 11 and p["dir"] > -10:
            p["dir"] -= 1
    p["t_prev"], p["j_prev"] = t, j
    p["phi"] = (-30.0 if p["dir"] < 0 else 30.0) * j
    p["t_last"] = t
    o = ph[w ^ 1]
    if p["T"] <= 0 or o["T"] <= 0 or not o["t_last"] or t - o["t_last"] > 2.0:
        return
    phi_o = o["phi"] + 360.0 * (t - o["t_last"]) / o["T"]
    d = (p["phi"] - phi_o) if w == 0 else (phi_o - p["phi"])
    d12, d12_t = d % 360.0, t


def on_find(t_send, k, n_primes):
    """Кадр находки агента датчика k уходит в t_send; все остальные (кроме ведущего) тут же излучают таблицу."""
    me = AGENT_OF[k]
    s0, e0, _ = transmit(t_send, 87 + 32 * n_primes, me, "find")
    rows = 7
    ends = [e0]
    emitted = skipped = 0
    t_rx = e0 + 0.0003                              # приём и очередь у остальных
    for a in range(12):
        t_ready = e0 + 0.00005 if a == me else t_rx
        if own_window_open(a, t_ready):
            skipped += 1
            continue
        s, e, c = transmit(t_ready, 21 + 11 * rows, a, "tab")
        ends.append(e)
        emitted += 1
    stat["emits"] += emitted
    stat["emit_need"] += 12
    stat["skips"] += skipped
    finds.append((s0, k, emitted, skipped, max(ends)))
    return s0


def main():
    global ph_i, ph_trim
    target = A.rpm
    for w in wheels:
        w.duty = w.goal = w.base = target / RPM_FULL * 1000 * 1.0
        w.rpm = w.gain * w.duty
    prev_ang = [w.ang for w in wheels]
    t = 0.0
    next_ph = 0.0
    next_srv = 1.0
    lag = A.pp
    while t < A.sec:
        for w in wheels:
            w.step(DT)
        # окна: датчик k на колесе w — его угол наверху, когда (ang + K_ANGLE) кратно 360
        for wi, w in enumerate(wheels):
            for j in range(12):
                k = wi * 12 + j
                a = (w.ang + K_ANGLE[k]) % 360.0             # 0 — наверху
                rel = (a + 180.0) % 360.0 - 180.0            # от верха, градусы
                if win_open[k] is None and -half <= rel < -half + w.rpm * 6 * DT * 1.5 and rel < 0:
                    win_open[k] = t + rnd.gauss(0, 0.0003)
                elif win_open[k] is not None and rel >= half:
                    t0 = win_open[k]
                    win_open[k] = None
                    windows.append((t0, t, k))
                    us_deg = 1.0 / (w.rpm * 6.0)
                    t_top = t0 + half * us_deg                # как p3: вход + путь до верха
                    recs = int((t - t0) * ODR)
                    n_pr = sum(1 for _ in range(recs) if rnd.random() < PRIME_P)
                    done = t + FIFO_S + (MAG_S if A.mg else 0) + recs * CAND_S + n_pr * PRIME_S
                    # щель 1 после своего верха; опоздал — следующая (p_slot)
                    gap = (A.pp - 2 * half) * us_deg
                    mid = max(P_MARGIN, (gap - P_USE) / 2)        # посередине щели (p_slot)
                    for kk in range(1, 48):
                        a_ = t_top + (kk * A.pp + half) * us_deg + mid
                        if a_ >= done:
                            if kk > 1:
                                stat["late"] += 1
                            break
                    push(a_, "find", (k, n_pr, t_top))
        while events and events[0][0] <= t:
            te, _, kind, data = heapq.heappop(events)
            if kind == "find":
                k, n_pr, t_top = data
                on_find(te, k, n_pr)
                m_mark(k, t_top + rnd.gauss(0, 0.0002))
        # агент моторов: раз в 20 мс
        if t >= next_ph:
            next_ph += 0.02
            e = None
            if not A.no_lock and d12 is not None and t - d12_t <= PH_STALE:
                e = d12 - lag
                e -= 360.0 * math.floor((e + 180.0) / 360.0)
                if abs(e) < PH_I_ZONE:
                    ph_i = max(-PH_I_MAX, min(PH_I_MAX, ph_i + PH_KI * e * 0.02))
                ph_trim = max(-PH_TRIM_MAX, min(PH_TRIM_MAX, PH_KP * e + ph_i))
            elif not A.no_lock:
                ph_trim = ph_i
            wheels[0].goal = wheels[0].base
            wheels[1].goal = min(PH_DUTY_MAX, max(0.0, wheels[1].base + (0 if A.no_lock else ph_trim)))
            if d12 is not None:
                ee = d12 - lag
                ee -= 360.0 * math.floor((ee + 180.0) / 360.0)
                log.append((t, ee, ph_trim, wheels[0].rpm, wheels[1].rpm))
        # сервер: раз в секунду (обороты — из отчёта ведущего, по меткам)
        if t >= next_srv:
            next_srv += 1.0
            m = [60.0 / p["T"] if p["T"] > 0 else None for p in ph]
            ff = target / RPM_FULL * 1000.0
            if m[0]:
                err = target - m[0]
                if abs(err) <= 0.15 * target:
                    srv_i[0] = max(-SRV_IMAX, min(SRV_IMAX, srv_i[0] + SRV_KI * err))
                wheels[0].base = min(790.0, ff + SRV_KP * err + srv_i[0])
            if A.no_lock:                                 # как сейчас: колесо 2 своим ПИ к той же цели
                if m[1]:
                    err = target - m[1]
                    if abs(err) <= 0.15 * target:
                        srv_i[1] = max(-SRV_IMAX, min(SRV_IMAX, srv_i[1] + SRV_KI * err))
                    wheels[1].base = min(790.0, ff + SRV_KP * err + srv_i[1])
            else:                                         # фаза держится: колесо 2 — только прямая подача, поправку даёт
                wheels[1].base = wheels[0].base           # агент моторов (накопление сервера с ней боролось — 10.12):
                                                          # тот же ШИМ, что колесу 1, — агенту остаётся разница моторов
        t += DT
    check_air()
    report()


def report():
    t_st = A.sec / 2                                    # установившийся режим — вторая половина прогона
    n = len(finds)
    print(f"модель {A.sec:g} с, {A.rpm:g} об/мин, окно ±{half:g}°, шаг {A.pp:g}°, mg={A.mg}, мотор 2 сильнее на {A.mismatch:g} %,"
          f" поправка фазы {'выкл' if A.no_lock else 'вкл'}")
    us_deg = 60.0 / A.rpm / 360.0
    gap = (A.pp - A.win) * us_deg * 1000
    print(f"щель между окнами {gap:.1f} мс; окон {len(windows)}, кадров находки {n}")
    if not n:
        return
    burst = sorted((f[4] - f[0]) * 1000 for f in finds)
    print(f"пачка (находка + таблицы): медиана {burst[len(burst) // 2]:.2f} мс, 99 % {burst[int(len(burst) * 0.99)]:.2f} мс,"
          f" наибольшая {burst[-1]:.2f} мс")
    print(f"излучили таблицу: {stat['emits']} из {stat['emit_need']} поводов ({100 * stat['emits'] / stat['emit_need']:.2f} %),"
          f" пропустили из-за своего окна {stat['skips']}")
    allx = sum(1 for f in finds if f[2] == 12)
    print(f"находок, на которые излучили все 12: {allx} из {n} ({100 * allx / n:.1f} %)")
    print(f"кадров в эфире во время чьего-то окна: {stat['viol']} (из них кадров находки {stat['viol_find']});"
          f" находок не в своей щели: {stat['late']}")
    fs = [f for f in finds if f[0] >= t_st]
    if fs:
        all2 = sum(1 for f in fs if f[2] == 12)
        print(f"вторая половина ({t_st:g}–{A.sec:g} с): находок {len(fs)}, излучили все 12 — {all2} ({100 * all2 / len(fs):.1f} %),"
              f" кадров в чужом окне {stat['viol2']}")
    after = [x for x in log if x[0] > t_st]
    if after:
        es = [abs(x[1]) for x in after]
        es.sort()
        print(f"фаза во второй половине: ошибка медиана {es[len(es) // 2]:.2f}°, 95 % {es[int(len(es) * 0.95)]:.2f}°,"
              f" наибольшая {es[-1]:.2f}°; поправка {min(x[2] for x in after):+.0f}…{max(x[2] for x in after):+.0f} ‰")
    conv = next((x[0] for i, x in enumerate(log) if all(abs(y[1]) < 2.0 for y in log[i:i + 150])), None)
    print("ошибка фазы меньше 2° (и держится 3 с) — с " + (f"{conv:.1f} с" if conv is not None else "— не дошла"))
    if A.svg:
        svg(A.svg)


def svg(path):
    """График: ошибка фазы (сплошная) и поправка ШИМ (штрих), цвета Okabe–Ito, подписи словами."""
    W, H, L, R, T, B = 760, 370, 60, 60, 44, 50
    tmax = A.sec
    xs = lambda t: L + (W - L - R) * t / tmax
    e_max = 20.0                                       # градусы: начало (до замка) обрезано по краю — виден установившийся режим
    tr_max = max(10.0, max(abs(x[2]) for x in log))
    ye = lambda e: T + (H - T - B) * (0.5 - max(-e_max, min(e_max, e)) / (2 * e_max))
    yt = lambda v: T + (H - T - B) * (0.5 - v / (2 * tr_max))
    pe = " ".join(f"{xs(x[0]):.1f},{ye(x[1]):.1f}" for x in log[::5])
    pt = " ".join(f"{xs(x[0]):.1f},{yt(x[2]):.1f}" for x in log[::5])
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="sans-serif" font-size="12">',
           f'<rect width="{W}" height="{H}" fill="#fff"/>',
           f'<line x1="{L}" y1="{ye(0):.1f}" x2="{W - R}" y2="{ye(0):.1f}" stroke="#999" stroke-width="0.5"/>',
           f'<polyline points="{pe}" fill="none" stroke="#0072B2" stroke-width="1.5"/>',
           f'<polyline points="{pt}" fill="none" stroke="#D55E00" stroke-width="1.2" stroke-dasharray="6 3"/>',
           f'<text x="{L}" y="18" fill="#0072B2">сплошная — ошибка фазы, ° (слева, ±{e_max:.0f}; больше — по краю)</text>',
           f'<text x="{L}" y="34" fill="#D55E00">штрих — поправка ШИМ колеса 2, ‰ (справа, ±{tr_max:.0f})</text>']
    for v in (-e_max, 0, e_max):
        out.append(f'<text x="{L - 6}" y="{ye(v) + 4:.1f}" text-anchor="end" fill="#333">{v:+.0f}</text>')
    for v in (-tr_max, tr_max):
        out.append(f'<text x="{W - R + 6}" y="{yt(v) + 4:.1f}" fill="#333">{v:+.0f}</text>')
    for s in range(0, int(tmax) + 1, max(5, int(tmax) // 6)):
        out.append(f'<text x="{xs(s):.1f}" y="{H - B + 18}" text-anchor="middle" fill="#333">{s} с</text>')
    out.append("</svg>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print("график:", path)


if __name__ == "__main__":
    main()
