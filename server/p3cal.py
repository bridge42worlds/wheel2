"""Калибровка датчиков окон медленным вращением (фаза 3; эталон для прошивки p3_windows.cpp).

Зачем. Верх колеса прошивка ищет по модулю ускорения |a| («галочка» у верха). У дешёвых датчиков (MPU-6050) ноль
акселерометра сдвинут до ±50 мg по оси: |a + b| достигает минимума не в верху, а на угол ≈ b_t/g в сторону —
до ±3°. Калибровка находит сдвиг b каждого датчика, прошивка вычитает его из показаний перед |a|.

Как. Колесо крутится ровно; в осях датчика показание f = b + (ω²r/g)·û + тяжесть, где û — к оси колеса
(центростремительное), а тяжесть — вектор 1 g, который за оборот делает ровно круг в плоскости колеса.
Значит, точки f за оборот лежат на окружности радиусом ≈ 1 g; её центр c = b + ω²·(r/g)·û. Ориентация датчика
не нужна — плоскость и центр окружности находятся по самим точкам, гироскоп не нужен (у MPU-6050 его ноль
плавает до ±20 °/с — на 30 об/мин это 10 % скорости).

  seg_fit   — прошивка, каждый отрезок cs секунд: плоскость (наименьшая ось разброса), окружность в ней
              (Kåsa — наименьшие квадраты), центр c, радиус R, скорость ω — по углу точки на окружности во времени;
  sens_fit  — сервер: центры на 2–3 скоростях → по каждой оси прямая c = b + ω²·v: отрезок — сдвиг нуля b,
              наклон v = (r/g)·û — радиус датчика и направление на ось колеса.

Одна скорость не годится: b и центростремительное лежат в одной точке. Нужен разброс ω² хотя бы в полтора раза
(например 30 и 45 об/мин, лучше ещё 60).
"""
import math

G = 9.80665


# ---------- прошивка: один отрезок ----------
def _jacobi3(a):
    """Собственные значения и векторы симметричной 3×3 (Якоби). Возвращает (λ[3], V) — V[:, i] — вектор λ[i]."""
    a = [row[:] for row in a]
    v = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(20):
        off = abs(a[0][1]) + abs(a[0][2]) + abs(a[1][2])
        if off < 1e-15:
            break
        for p, q in ((0, 1), (0, 2), (1, 2)):
            if abs(a[p][q]) < 1e-18:
                continue
            th = 0.5 * math.atan2(2 * a[p][q], a[q][q] - a[p][p])
            c, s = math.cos(th), math.sin(th)
            for k in range(3):                       # A ← Jᵀ A J
                akp, akq = a[k][p], a[k][q]
                a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
            for k in range(3):
                apk, aqk = a[p][k], a[q][k]
                a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
            for k in range(3):
                vkp, vkq = v[k][p], v[k][q]
                v[k][p], v[k][q] = c * vkp - s * vkq, s * vkp + c * vkq
    return [a[i][i] for i in range(3)], v


def _solve3(m, y):
    """Решение 3×3 (Крамер); None — вырождена."""
    def det(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    d = det(m)
    if abs(d) < 1e-12:
        return None
    out = []
    for c in range(3):
        mc = [[y[r] if k == c else m[r][k] for k in range(3)] for r in range(3)]
        out.append(det(mc) / d)
    return out


MIN_PTS = 60


def seg_fit(t, f):
    """Отрезок показаний: t — секунды, f — [[x, y, z], …] в g (без вычета сдвига). Окружность тяжести:
    {c: центр [3] g, nrm: ось плоскости [3], R: радиус g, rms: отклонение от окружности g, w: |ω| рад/с,
     wsd: разброс угла около прямой (рад; большой — скорость менялась), turns: оборотов, n} или None."""
    n = len(f)
    if n < MIN_PTS:
        return None
    mu = [sum(p[i] for p in f) / n for i in range(3)]
    cov = [[sum((p[i] - mu[i]) * (p[j] - mu[j]) for p in f) / n for j in range(3)] for i in range(3)]
    lam, V = _jacobi3(cov)
    order = sorted(range(3), key=lambda i: lam[i])
    k0, k1, k2 = order                               # k0 — наименьший разброс: ось плоскости
    if lam[k1] < 0.02:                               # точки не обходят круг (колесо стоит или дуга мала)
        return None
    e1 = [V[i][k2] for i in range(3)]
    e2 = [V[i][k1] for i in range(3)]
    nrm = [V[i][k0] for i in range(3)]
    xs = [sum((p[i] - mu[i]) * e1[i] for i in range(3)) for p in f]
    ys = [sum((p[i] - mu[i]) * e2[i] for i in range(3)) for p in f]
    sxx = sum(x * x for x in xs); syy = sum(y * y for y in ys); sxy = sum(x * y for x, y in zip(xs, ys))
    sx = sum(xs); sy = sum(ys)
    zs = [x * x + y * y for x, y in zip(xs, ys)]
    sol = _solve3([[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]],
                  [sum(x * z for x, z in zip(xs, zs)), sum(y * z for y, z in zip(ys, zs)), sum(zs)])
    if sol is None:
        return None
    cx, cy = sol[0] / 2, sol[1] / 2
    r2 = sol[2] + cx * cx + cy * cy
    if r2 <= 0:
        return None
    R = math.sqrt(r2)
    rms = math.sqrt(sum((math.hypot(x - cx, y - cy) - R) ** 2 for x, y in zip(xs, ys)) / n)
    # угол точки на окружности во времени: наклон — скорость вращения
    th, prev, acc = [], None, 0.0
    for x, y in zip(xs, ys):
        a = math.atan2(y - cy, x - cx)
        if prev is not None:
            d = a - prev
            if d > math.pi:
                d -= 2 * math.pi
            elif d < -math.pi:
                d += 2 * math.pi
            acc += d
        prev = a
        th.append(acc)
    tm = sum(t) / n
    am = sum(th) / n
    vt = sum((x - tm) ** 2 for x in t)
    if vt <= 0:
        return None
    w = sum((x - tm) * (y - am) for x, y in zip(t, th)) / vt
    wsd = math.sqrt(sum((y - am - w * (x - tm)) ** 2 for x, y in zip(t, th)) / n)
    c = [mu[i] + cx * e1[i] + cy * e2[i] for i in range(3)]
    return {"c": c, "nrm": nrm, "R": R, "rms": rms, "w": abs(w), "wsd": wsd, "turns": abs(th[-1]) / (2 * math.pi),
            "n": n}


# ---------- телеметрия прошивки ↔ словарь ----------
def seg_from_tel(a):
    """"cal" из пакета p3: [seq, n, turns·100, ω·1000, cx, cy, cz (мкg), nx, ny, nz (·1000), R (мкg), rms (мкg),
    wsd (мрад)] → словарь как у seg_fit (+seq)."""
    if not isinstance(a, list) or len(a) < 13:
        return None
    return {"seq": a[0], "n": a[1], "turns": a[2] / 100, "w": a[3] / 1000, "c": [x / 1e6 for x in a[4:7]],
            "nrm": [x / 1000 for x in a[7:10]], "R": a[10] / 1e6, "rms": a[11] / 1e6, "wsd": a[12] / 1000}


def seg_to_tel(seq, s):
    return [seq, s["n"], round(s["turns"] * 100), round(s["w"] * 1000), *[round(x * 1e6) for x in s["c"]],
            *[round(x * 1000) for x in s["nrm"]], round(s["R"] * 1e6), round(s["rms"] * 1e6), round(s["wsd"] * 1000)]


# ---------- сервер: датчик по отрезкам ----------
SEG_RMS_MAX = 0.05      # g: точки дальше от окружности — тряска или не тот датчик
SEG_WSD_MAX = 0.15      # рад: угол заметно не по прямой — скорость менялась в отрезке
SEG_TURNS_MIN = 0.9


def good(s):
    return (s and s["turns"] >= SEG_TURNS_MIN and s["rms"] <= SEG_RMS_MAX and s["wsd"] <= SEG_WSD_MAX
            and 0.8 <= s["R"] <= 1.2 and s["w"] > 0.5)


def sens_fit(segs):
    """Сдвиг нуля, радиус и направление на ось колеса по отрезкам на разных скоростях. None — мало хороших отрезков
    или скорости почти одинаковые (ω² разбросан меньше чем в 1,5 раза)."""
    S = [s for s in segs if good(s)]
    if len(S) < 4:
        return None
    x = [s["w"] ** 2 for s in S]
    if max(x) < 1.5 * min(x):
        return None
    xm = sum(x) / len(x)
    vx = sum((v - xm) ** 2 for v in x) / len(x)
    b, v, res = [0.0] * 3, [0.0] * 3, 0.0
    for i in range(3):
        y = [s["c"][i] for s in S]
        ym = sum(y) / len(y)
        v[i] = sum((xv - xm) * (yv - ym) for xv, yv in zip(x, y)) / len(x) / vx
        b[i] = ym - v[i] * xm
        res += sum((yv - (v[i] * xv + b[i])) ** 2 for xv, yv in zip(x, y)) / len(x)
    vn = math.sqrt(sum(q * q for q in v))
    if vn <= 0:
        return None
    u = [q / vn for q in v]                                   # к оси колеса, в осях датчика
    ref = S[0]["nrm"]                                         # ось колеса: знак нормали у отрезков может прыгать —
                                                              # приводим к первому
    nr = [0.0] * 3
    for s in S:
        sg = 1.0 if sum(a * c for a, c in zip(s["nrm"], ref)) >= 0 else -1.0
        nr = [a + sg * c for a, c in zip(nr, s["nrm"])]
    nn = math.sqrt(sum(q * q for q in nr)) or 1.0
    ax = [q / nn for q in nr]
    tg = [ax[1] * u[2] - ax[2] * u[1], ax[2] * u[0] - ax[0] * u[2], ax[0] * u[1] - ax[1] * u[0]]   # по касательной
    bt = sum(a * c for a, c in zip(b, tg))
    rpm = sorted({round(math.sqrt(q) * 60 / (2 * math.pi)) for q in x})
    return {"bias_mg": [round(q * 1000, 1) for q in b], "bias_abs_mg": round(math.sqrt(sum(q * q for q in b)) * 1000, 1),
            "b_tan_mg": round(bt * 1000, 1),                  # по касательной — она и сдвигает верх
            "b_rad_mg": round(sum(a * c for a, c in zip(b, u)) * 1000, 1),
            "b_ax_mg": round(sum(a * c for a, c in zip(b, ax)) * 1000, 1),
            "top_shift_deg": round(math.degrees(bt), 2),      # на столько сдвинут верх без поправки
            "r_mm": round(vn * G * 1000, 1), "to_axis": [round(q, 4) for q in u], "axis": [round(q, 4) for q in ax],
            "R_g": round(sum(s["R"] for s in S) / len(S), 4), "rms_mg": round(math.sqrt(res) * 1000, 2),
            "n": len(S), "rpm": rpm}
