"""Проверка калибровки медленным вращением (server/p3cal.py) на синтетике: датчик повёрнут как попало, сдвиг нуля,
шум, вибрация, обороты чуть плавают. Отрезки — как в прошивке (200 опросов в секунду, cs секунд), потом сдвиг по
нескольким скоростям. Сравниваем со заданным.

  python tools/test_p3cal.py [--trials 20] [--rpm 30,45,60] [--seg 6] [--per 3]
"""
import argparse, math, os, random, sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
from p3cal import G, seg_fit, sens_fit, seg_to_tel, seg_from_tel   # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--trials", type=int, default=20)
ap.add_argument("--rpm", default="30,45,60")
ap.add_argument("--seg", type=float, default=6, help="секунд в отрезке")
ap.add_argument("--per", type=int, default=3, help="отрезков на скорость")
ap.add_argument("--noise", type=float, default=8, help="мg на отсчёт")
ap.add_argument("--hz", type=float, default=200)
A = ap.parse_args()
speeds = [float(x) for x in A.rpm.split(",")]


def rot():
    q = [random.gauss(0, 1) for _ in range(4)]
    s = math.sqrt(sum(x * x for x in q))
    w, x, y, z = (v / s for v in q)
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


worst_b, worst_r, worst_sh, worst_ax = 0, 0, 0, 0
for k in range(A.trials):
    random.seed(k)
    Rm = rot()
    b = [random.uniform(-0.05, 0.05) for _ in range(3)]
    r = random.uniform(0.15, 0.18)
    tilt = math.radians(random.uniform(-2, 2))                 # ось колеса чуть не горизонтальна
    segs, seq = [], 0
    phi = random.uniform(0, 6.28)
    for rpm in speeds:
        for _ in range(A.per):
            w0 = rpm * 2 * math.pi / 60
            ts, fs = [], []
            for i in range(int(A.seg * A.hz)):
                t = i / A.hz
                w = w0 * (1 + 0.004 * math.sin(2 * math.pi * t / 2.7))
                phi += w / A.hz
                th = phi                                         # от верха
                k_ = w * w * r / G
                # в осях колеса (от оси наружу, по касательной, вдоль оси): центростремительное стоит, тяжесть вращается
                up = math.cos(tilt)
                f = [-k_ + up * math.cos(th), -up * math.sin(th), math.sin(tilt)]
                fb = [sum(Rm[i2][j] * f[j] for j in range(3)) + b[i2] + random.gauss(0, A.noise / 1000)
                      + (0.02 * math.sin(2 * math.pi * 23 * t) if i2 == 2 else 0) for i2 in range(3)]
                fb = [round(x * 8192) / 8192 for x in fb]
                ts.append(t)
                fs.append(fb)
            s = seg_fit(ts, fs)
            if s:
                seq += 1
                segs.append(seg_from_tel(seg_to_tel(seq, s)))   # через телеметрию — с её округлением
    res = sens_fit(segs)
    if not res:
        print(f"{k}: калибровка не сошлась ({len(segs)} отрезков)")
        continue
    ax_t = [Rm[i][2] for i in range(3)]
    e = [res["bias_mg"][i] - b[i] * 1000 for i in range(3)]
    ea = sum(x * y for x, y in zip(e, ax_t))
    db = math.sqrt(max(0.0, sum(x * x for x in e) - ea * ea))     # в плоскости колеса: она сдвигает верх
    dax = abs(ea)                                                # вдоль оси: неотличимо от наклона оси колеса
    dr = res["r_mm"] - r * 1000
    # настоящий сдвиг верха по касательной
    u_true = [-Rm[i][0] for i in range(3)]                     # к оси: −«наружу»
    ax_true = [Rm[i][2] for i in range(3)]
    tg = [ax_true[1] * u_true[2] - ax_true[2] * u_true[1], ax_true[2] * u_true[0] - ax_true[0] * u_true[2],
          ax_true[0] * u_true[1] - ax_true[1] * u_true[0]]
    sh_true = math.degrees(sum(bi * ti for bi, ti in zip(b, tg)))
    dsh = abs(abs(res["top_shift_deg"]) - abs(sh_true))
    worst_b, worst_r, worst_sh = max(worst_b, db), max(worst_r, abs(dr)), max(worst_sh, dsh)
    worst_ax = max(worst_ax, dax)
    print(f"{k:2d}: сдвиг задан {[round(x * 1000, 1) for x in b]} мg, найден {res['bias_mg']} — ошибка в плоскости {db:.1f}, "
          f"вдоль оси {dax:.0f} мg; "
          f"r {r * 1000:.0f} → {res['r_mm']:.0f} мм; сдвиг верха {abs(sh_true):.2f}° → {abs(res['top_shift_deg']):.2f}°; "
          f"R {res['R_g']:.3f} g; отрезков {res['n']}")
print(f"наибольшие ошибки: сдвиг нуля в плоскости колеса {worst_b:.1f} мg (вдоль оси {worst_ax:.0f} мg — это наклон оси, "
      f"на верх не влияет), радиус {worst_r:.1f} мм, сдвиг верха {worst_sh:.2f}°")
