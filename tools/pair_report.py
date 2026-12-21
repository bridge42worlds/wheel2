# -*- coding: utf-8 -*-
"""Разбор пары колёс (docs/pair.md): моменты залпов, свидетель между колёсами, корреляция колёс, расстояние, залп.

    python tools/pair_report.py                     все программы «пара колёс» (данные data/)
    python tools/pair_report.py 31 32 33            только эти программы
    python tools/pair_report.py --unblind           какой вид залпа какой — только когда серия по плану прошла вся
    python tools/pair_report.py --data DIR          другая папка данных (имитаторы)

Что считает (план — data/pair/plan.json, правило вывода записано в нём до первого блока):
  1. Залпы. Ведущий (агент моторов) и плата в залпе на роутере шлют в пакете "vl" последние залпы: номер цикла,
     начало по своим часам, вид (настоящий — простые, контрольный — составные тех же окон). Без роутера (gw 1) плата
     сама не пишет — моменты берутся у ведущего. Часы переводятся во время сервера по телеметрии (наименьшая задержка
     за минуту вокруг). Залп — в шаге программы, если начался между t0 и t1 шага.
  2. Свидетель (статика между колёсами, телефон): |a| за 0,5 с после начала залпа минус |a| за 1,5 с до него, мкg.
     Залп без полных отсчётов или с толчком (отклонение больше 8 MAD) — не в счёт (число выпавших — по видам).
  3. Пара колёс: составляющая вдоль оси колеса (агенты с датчиком обода, 20 Гц) у колеса 1 и 2 за 1 с после
     начала залпа — коэффициент корреляции, через атангенс Фишера; за 1 с до залпа — то же, для сравнения. Без
     роутера отсчёты приходят в отчёте ведущего (пакет vp, ключ ax: секунда до и секунда после начала залпа по часам
     платы); на роутере — из пакетов imu.
  4. Сравнение: средний отклик у настоящих залпов минус у контрольных, z. Главное — шаги E (опыт); ещё по
     условиям, по расстояниям (отличие расстояний — χ²), по половинам серии.
  5. Залп как устройство: доля залпов со сошедшимися таблицами, такт излучения, что слышал ведущий, приход чужих
     кадров, пропуски, разница начала залпа у двух колёс по часам сервера (если платы на роутере).
До конца серии виды залпа скрыты: «А» и «Б» вместо «настоящий» и «контрольный».
"""
import argparse, glob, hashlib, json, math, os, sys, time
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

ap = argparse.ArgumentParser()
ap.add_argument("ids", nargs="*", type=int, help="номера программ (по умолчанию — все «пара колёс»)")
ap.add_argument("--data", default=os.path.join(ROOT, "data"))
ap.add_argument("--plan-file", default=None, help="план серии (по умолчанию <data>/pair/plan.json)")
ap.add_argument("--unblind", action="store_true", help="показать виды залпа (серия по плану прошла вся)")
ap.add_argument("--force-unblind", action="store_true", help="показать виды и без конца серии (черновик, имитаторы)")
ap.add_argument("--post", type=float, default=0.5, help="окно свидетеля после начала залпа, с")
ap.add_argument("--pre", type=float, default=1.5, help="окно свидетеля до начала залпа, с")
A = ap.parse_args()
DATA = os.path.abspath(A.data)
PLAN_FILE = A.plan_file or os.path.join(DATA, "pair", "plan.json")


def say(*a):
    print(*a, flush=True)


# ---------- программы ----------
progs = []
for fn in glob.glob(os.path.join(DATA, "programs", "*.json")):
    try:
        p = json.load(open(fn, encoding="utf-8"))
    except (OSError, ValueError):
        continue
    if not isinstance(p.get("id"), int):
        continue
    name = str((p.get("program") or {}).get("name") or "")
    if (A.ids and p["id"] in A.ids) or (not A.ids and name.startswith("пара колёс")):
        progs.append(p)
progs.sort(key=lambda p: p["id"])
if not progs:
    sys.exit("программ «пара колёс» нет" + (f" среди {A.ids}" if A.ids else "") + f" в {DATA}/programs")

RUNS = []                                          # шаги: t0, t1, условие, расстояние, половина серии, проход
for p in progs:
    steps = (p.get("program") or {}).get("steps") or []
    for r in p.get("runs") or []:
        if r.get("spoiled") or not r.get("t0") or not r.get("t1"):
            continue
        st = steps[r["step"]] if isinstance(r.get("step"), int) and r["step"] < len(steps) else {}
        s = st.get("set") or {}
        code = s.get("pair") or str(r.get("name") or "").split(" · ")[0]
        RUNS.append({"prog": p["id"], "t0": float(r["t0"]), "t1": float(r["t1"]), "code": code,
                     "gap": s.get("gap"), "half": s.get("half") or "1", "pass": s.get("pass") or "1",
                     "groups": st.get("groups") or r.get("groups") or [], "cids": r.get("cids") or [r.get("cid")]})
if not RUNS:
    sys.exit("в программах нет целых шагов")
T_A, T_B = min(r["t0"] for r in RUNS) - 120, max(r["t1"] for r in RUNS) + 120

# кто в счёте: агенты групп шагов; колесо — по составу (control.json), датчик обода — по пакетам imu
MEMBERS = sorted({m for r in RUNS for g in r["groups"] for m in (g.get("targets") or [])})
try:
    comp = (json.load(open(os.path.join(DATA, "control.json"), encoding="utf-8")).get("compose") or {})
except (OSError, ValueError):
    comp = {}
WHEEL = {m: str(w) for m, w in (comp.get("wheels") or {}).items()}
try:
    FLEET = json.load(open(os.path.join(DATA, "fleet.json"), encoding="utf-8"))
except (OSError, ValueError):
    FLEET = {}
NO = lambda m: (FLEET.get(m) or {}).get("id") or m[-5:]
BY_ID = {v.get("id"): m for m, v in FLEET.items() if isinstance(v, dict) and v.get("id")}
VP_ST = ("id", "slot", "cid", "rseq", "rok", "temp", "mv", "heap", "pr", "cand", "wins", "drop", "serr", "vol", "bal",
         "rssi", "mrssi", "flags", "em")   # строка состояния участника в отчёте ведущего (server/monitor.py)

# ---------- сырой журнал: tel (часы), vl (залпы), imu (обод), vp (отчёт ведущего: состояния, ось колеса) ----------
days = sorted({time.strftime("%Y-%m-%d", time.localtime(t)) for t in [*np.arange(T_A, T_B, 3600), T_B]})
CLK = defaultdict(list)                             # mac → [(rx, ms)]
EV = defaultdict(list)                              # mac → [(rx пакета, cyc, t_ms, kind, own, bal)]
VLP = defaultdict(list)                             # mac → пакеты vl (сводка залпа)
IMU = defaultdict(list)                             # mac → [(rx, ms, s)]
AX = defaultdict(list)                              # (mac участника, цикл) → [(rx, 40 отсчётов вдоль оси)]
VPS = {}                                            # (номер участника, cid) → последняя строка состояния
VPH = {}                                            # цикл → (сколько слотов, что слышал ведущий в тактах 1, 2, 3)
NEED = tuple(b'\\"type\\":' + sp + b'\\"' + t + b'\\"' for t in (b"tel", b"vl", b"imu", b"vp") for sp in (b"", b" "))   # прошивка — без пробелов, имитатор — с ними
for day in days:
    path = os.path.join(DATA, "raw", day + ".jsonl")
    if not os.path.exists(path):
        say(f"◐ нет сырого журнала {path}")
        continue
    with open(path, "rb") as f:
        for ln in f:
            if not any(k in ln for k in NEED):
                continue
            try:
                rx = float(ln[ln.index(b":") + 1:ln.index(b",")])
            except ValueError:
                continue
            if not T_A <= rx <= T_B:
                continue
            try:
                q = json.loads(json.loads(ln)["raw"])
            except (ValueError, KeyError, TypeError):
                continue
            mac, typ = str(q.get("mac") or "").lower(), q.get("type")
            if typ == "tel" and isinstance(q.get("ms"), (int, float)):
                CLK[mac].append((rx, float(q["ms"])))
            elif typ == "vl":
                VLP[mac].append({"rx": rx, **{k: q.get(k) for k in ("lbal", "h", "late", "miss", "skip", "m", "slot")}})
                for e in q.get("ev") or []:
                    if isinstance(e, list) and len(e) >= 5:
                        EV[mac].append((rx, int(e[0]), float(e[1]), int(e[2]), int(e[3]), int(e[4])))
            elif typ == "imu" and isinstance(q.get("s"), list) and q.get("frame"):
                IMU[mac].append((rx, float(q.get("ms") or 0), q["s"]))
            elif typ == "vp":
                for row in q.get("ax") or []:
                    if isinstance(row, list) and len(row) >= 3 and isinstance(row[2], list) and BY_ID.get(row[0]):
                        AX[(BY_ID[row[0]], int(row[1]))].append((rx, row[2]))
                for row in q.get("st") or []:
                    if isinstance(row, list) and len(row) >= len(VP_ST):
                        d = dict(zip(VP_ST, row))
                        VPS[(d["id"], d["cid"])] = d
                if "st" in q and isinstance(q.get("h"), list) and len(q["h"]) == 3:
                    VPH[int(q.get("cyc") or 0)] = (int(q.get("ns") or 0), q["h"])
CLKA = {m: np.array(sorted(v)) for m, v in CLK.items() if v}


def to_srv(mac, ms, near):
    """Часы платы (мс от запуска) → время сервера: смещение rx − ms/1000 с наименьшей задержкой в минуте вокруг."""
    c = CLKA.get(mac)
    if c is None:
        return None
    i, j = np.searchsorted(c[:, 0], [near - 60, near + 60])
    if j <= i:
        return None
    return ms / 1000.0 + float(np.min(c[i:j, 0] - c[i:j, 1] / 1000.0))


def run_at(t):
    for k, r in enumerate(RUNS):
        if r["t0"] <= t < r["t1"]:
            return k
    return None


# ---------- залпы ----------
raw_v = defaultdict(dict)                           # (шаг, цикл) → mac → (t, вид, своих, сошлись)
for mac, lst in EV.items():
    for rx, cyc, t_ms, kind, own, bal in lst:
        t = to_srv(mac, t_ms, rx)
        if t is None:
            continue
        k = run_at(t)
        if k is not None:
            raw_v[(k, cyc)][mac] = (t, kind, own, bal)
VOL, KIND_DIS = [], 0
for (k, cyc), d in sorted(raw_v.items(), key=lambda kv: min(x[0] for x in kv[1].values())):
    kinds = {x[1] for x in d.values()}
    if len(kinds) > 1:                              # платы разошлись в виде залпа — не в счёт
        KIND_DIS += 1
        continue
    ts = sorted(x[0] for x in d.values())
    VOL.append({"run": k, "cyc": cyc, "t": float(np.median(ts)), "kind": kinds.pop(), "n": len(d),
                "own": sum(x[2] for x in d.values()), "bal": all(x[3] for x in d.values()), "per": d})
if not VOL:
    sys.exit("в шагах нет залпов с журналом (пакеты vl с полем ev): прошивка с журналом залпов? залп был включён?")
EV_SRC = sorted({m for v in VOL for m in v["per"]}, key=lambda m: str(NO(m)))

# ---------- вид залпа: скрыт до конца серии ----------
plan, done_all = None, False
if os.path.exists(PLAN_FILE):
    text = open(PLAN_FILE, encoding="utf-8").read()
    plan, sha = json.loads(text), hashlib.sha256(text.encode()).hexdigest()
    gaps_done = defaultdict(int)
    for p in progs:
        if p.get("state") == "done" and sha in str((p.get("program") or {}).get("plan_sha") or ""):
            gaps_done[str((p.get("program") or {}).get("name"))] += 1
    done_all = sum(gaps_done.values()) >= len(plan["blocks"])
    salt = sha
else:
    salt = "черновик"
OPEN = A.force_unblind or (A.unblind and done_all)
if A.unblind and not OPEN:
    say("◐ серия по плану ещё не прошла вся — виды залпа остаются скрытыми (--force-unblind — только для черновика)")
# сравнение считается «вид 0 (настоящий) минус вид 1 (контрольный)»; скрыто — «А − Б», где А — вид 0 или 1 по соли плана
flip = hashlib.sha256((salt + "pair").encode()).digest()[0] & 1
if OPEN:
    NAME0, NAME1, SIGN = "настоящие", "контрольные", 1
else:
    NAME0, NAME1, SIGN = "А", "Б", (-1 if flip else 1)


def contrast(vals0, vals1):
    a, b = np.asarray(vals0, float), np.asarray(vals1, float)
    if len(a) < 3 or len(b) < 3:
        return None
    d = a.mean() - b.mean()
    se = math.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    return {"d": d * SIGN, "se": se, "z": (d / se if se > 0 else 0.0) * SIGN, "n0": len(a), "n1": len(b)}


def chi2_sf(x, k):
    """P(χ²_k ≥ x): регуляризованная неполная гамма (ряд и цепная дробь)."""
    if x <= 0:
        return 1.0
    a, x2 = k / 2.0, x / 2.0
    if x2 < a + 1:
        s, t, n = 1.0 / a, 1.0 / a, 0
        while abs(t) > 1e-12 * abs(s) and n < 500:
            n += 1
            t *= x2 / (a + n)
            s += t
        return max(0.0, 1.0 - s * math.exp(-x2 + a * math.log(x2) - math.lgamma(a)))
    b, c, d = x2 + 1 - a, 1e300, 1.0 / (x2 + 1 - a)
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1.0 / d if abs(d) > 1e-300 else 1e300
        c = b + an / c if abs(c) > 1e-300 else 1e300
        h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return min(1.0, math.exp(-x2 + a * math.log(x2) - math.lgamma(a)) * h)


def verdict(c, halves):
    if not c:
        return "мало данных"
    same = all(h and h["z"] * c["z"] > 0 and abs(h["z"]) >= 2 for h in halves)
    if abs(c["z"]) >= 4 and same:
        return "✓ достоверно"
    if abs(c["z"]) >= 3:
        return "◐ намёк"
    return "ноль"


def fmt(c, unit, nd=1):
    if not c:
        return "мало данных"
    return (f"{NAME0} − {NAME1} = {c['d']:+.{nd}f} ± {c['se']:.{nd}f} {unit}, z = {c['z']:+.2f} "
            f"(залпов {c['n0']} / {c['n1']})").replace(".", ",")


def by(groups, key, metric):
    """Отклики metric по группам key(v): {группа: (вид 0, вид 1)}."""
    out = defaultdict(lambda: ([], []))
    for v in VOL:
        x = v.get(metric)
        if x is None:
            continue
        g = key(v)
        if g is not None and (groups is None or g in groups):
            out[g][v["kind"] & 1].append(x)
    return out


R = lambda v: RUNS[v["run"]]
CODES = sorted({str(r["code"]) for r in RUNS})
MAIN = tuple(c for c in CODES if c.startswith("E"))     # опыт: E (прежние блоки — E1 и E2)
MN = " + ".join(MAIN)
REPORT = {"programs": [p["id"] for p in progs], "open": OPEN, "labels": [NAME0, NAME1], "volleys": len(VOL)}

say(f"программы {', '.join('№' + str(p['id']) for p in progs)} · шагов {len(RUNS)} · залпов {len(VOL)}"
    + (f" · разошлись в виде {KIND_DIS}" if KIND_DIS else "")
    + f" · виды {'открыты' if OPEN else 'скрыты (А/Б)'}")
say("моменты залпов — по журналу " + ", ".join(f"№{NO(m)}" for m in EV_SRC))

# ---------- свидетели ----------
sys.path.insert(0, os.path.join(ROOT, "tools"))
from rawidx import RawTail  # noqa: E402

wit = []
for day in days:
    for fn in glob.glob(os.path.join(DATA, "accel", day, "*.bin")):
        mac = os.path.basename(fn)[:-4]
        macc = ":".join(mac[i:i + 2] for i in range(0, 12, 2))
        if macc in MEMBERS:
            continue
        wit.append((macc, RawTail(mac, base=fn[:-4])))
WIT = defaultdict(list)
for macc, rt in wit:
    WIT[macc].append(rt)

REPORT["witness"] = {}
for macc, rts in WIT.items():
    key = f"w_{macc}"
    resp = []
    for v in VOL:
        a, b = v["t"] - A.pre, v["t"] + A.post
        t, x = None, None
        for rt in rts:
            t1, x1 = rt.window(a, b)
            if t1 is not None and len(t1):
                t, x = (t1, x1) if t is None else (np.concatenate([t, t1]), np.concatenate([x, x1]))
                lsb = float(rt.lsb or 16000.0)
        if t is None:
            continue
        hz = len(t) / (A.pre + A.post)
        g = np.sqrt((x ** 2).sum(axis=1)) / lsb * 1e6               # мкg
        pre, post = g[t < v["t"]], g[t >= v["t"]]
        if len(pre) < 0.8 * A.pre * hz or len(post) < 0.8 * A.post * hz or hz < 50:
            continue
        v[key] = float(post.mean() - pre.mean())
        resp.append(v[key])
    if len(resp) < 10:
        continue
    r = np.asarray(resp)
    med, mad = np.median(r), np.median(np.abs(r - np.median(r))) * 1.4826
    drop = [0, 0]
    for v in VOL:
        if key in v and mad > 0 and abs(v[key] - med) > 8 * mad:
            drop[v["kind"] & 1] += 1
            del v[key]
    main = by(MAIN, lambda v: R(v)["code"], key)
    pooled = contrast(sum((main[c][0] for c in MAIN), []), sum((main[c][1] for c in MAIN), []))
    halves = [contrast(*(sum((by(MAIN, lambda v, h=h: R(v)["code"] if R(v)["half"] == h else None, key)[c][i]
                              for c in MAIN), []) for i in (0, 1))) for h in ("1", "2")]
    say(f"\nсвидетель №{NO(macc)} — |a| за {A.post:g} с после начала залпа минус {A.pre:g} с до него".replace(".", ","))
    say(f"  главное ({MN}): {fmt(pooled, 'мкg')} → {verdict(pooled, halves)}")
    say("  половины серии: " + " · ".join(f"{i + 1}: {fmt(h, 'мкg')}" for i, h in enumerate(halves)))
    cond = by(None, lambda v: R(v)["code"], key)
    for c in CODES:
        if c in cond:
            say(f"  {c}: {fmt(contrast(*cond[c]), 'мкg')}")
    gp = by(None, lambda v: R(v)["gap"] if R(v)["code"] in MAIN else None, key)
    cs = {g: contrast(*gp[g]) for g in sorted(gp, key=lambda s: float(s or 0))}
    for g, c in cs.items():
        say(f"  {g} см ({MN}): {fmt(c, 'мкg')}")
    ok = [c for c in cs.values() if c and c["se"] > 0]
    het = None
    if len(ok) >= 2:
        w = np.array([1 / c["se"] ** 2 for c in ok])
        d = np.array([c["d"] for c in ok])
        q = float((w * (d - (w * d).sum() / w.sum()) ** 2).sum())
        het = {"chi2": q, "df": len(ok) - 1, "p": chi2_sf(q, len(ok) - 1)}
        say(f"  расстояния различаются? χ² = {q:.2f} при {len(ok) - 1} ст. св., p = {het['p']:.3g}".replace(".", ","))
    if any(drop):
        say(f"  не в счёт (толчок, > 8 MAD): {NAME0 if SIGN == 1 else NAME1} {drop[0]}, {NAME1 if SIGN == 1 else NAME0} {drop[1]}")
    REPORT["witness"][str(NO(macc))] = {"main": pooled, "halves": halves, "verdict": verdict(pooled, halves),
                                        "by_gap": cs, "gaps_differ": het, "dropped": drop}

# ---------- пара колёс: корреляция вдоль оси ----------
AXM = {m for m, _c in AX}
rim = [m for m in MEMBERS if IMU.get(m) or m in AXM]
w1 = [m for m in rim if WHEEL.get(m) == "1"]
w2 = [m for m in rim if WHEEL.get(m) == "2"]
if not (w1 and w2) and len(rim) >= 2:               # состав не знаем — по порядку
    w1, w2 = rim[:1], rim[1:2]
REPORT["pair"] = None
if w1 and w2:
    def series(mac):
        ts, xs = [], []
        for rx, ms, s in IMU[mac]:
            t_end = to_srv(mac, ms, rx)
            if t_end is None:
                continue
            n = len(s)
            for j, row in enumerate(s):
                if isinstance(row, list) and len(row) >= 3:
                    ts.append(t_end - (n - 1 - j) * 0.05)
                    xs.append(row[2])
        o = np.argsort(ts)
        return np.asarray(ts)[o], np.asarray(xs, float)[o]

    def ax_of(mac, v):
        """Ось колеса вокруг залпа v из отчёта ведущего: 40 отсчётов (секунда до начала и секунда после) или None."""
        for rx, xs in AX.get((mac, v["cyc"])) or []:
            if v["t"] - 5 <= rx <= v["t"] + 60 and len(xs) == 40:
                return xs
        return None

    def corr_ax(a, b):
        if a is None or b is None or any(x is None for x in a) or any(x is None for x in b):
            return None
        a, b = np.asarray(a, float), np.asarray(b, float)
        if a.std() <= 0 or b.std() <= 0:
            return None
        return math.atanh(max(-0.999, min(0.999, float(np.corrcoef(a, b)[0, 1]))))

    N_AX = sum(1 for v in VOL if ax_of(w1[0], v) is not None and ax_of(w2[0], v) is not None)
    S1, S2 = (series(w1[0]), series(w2[0])) if not N_AX else (None, None)

    def corr(a, b):
        grid = np.arange(a, b, 0.05)
        out = []
        for t, x in (S1, S2):
            i, j = np.searchsorted(t, [a - 0.1, b + 0.1])
            if j - i < 0.8 * len(grid):
                return None
            out.append(np.interp(grid, t[i:j], x[i:j]))
        if out[0].std() <= 0 or out[1].std() <= 0:
            return None
        r = float(np.corrcoef(out[0], out[1])[0, 1])
        return math.atanh(max(-0.999, min(0.999, r)))

    for v in VOL:
        if N_AX:                                    # без роутера: отсчёты из отчёта ведущего, по часам самих плат
            a1, a2 = ax_of(w1[0], v), ax_of(w2[0], v)
            v["r_post"] = corr_ax(a1 and a1[20:], a2 and a2[20:])
            v["r_pre"] = corr_ax(a1 and a1[:20], a2 and a2[:20])
        else:                                       # на роутере: пакеты imu, часы — по телеметрии
            v["r_post"] = corr(v["t"], v["t"] + 1.0)
            v["r_pre"] = corr(v["t"] - 1.5, v["t"] - 0.5)
    main = by(MAIN, lambda v: R(v)["code"], "r_post")
    pooled = contrast(sum((main[c][0] for c in MAIN), []), sum((main[c][1] for c in MAIN), []))
    halves = [contrast(*(sum((by(MAIN, lambda v, h=h: R(v)["code"] if R(v)["half"] == h else None, "r_post")[c][i]
                              for c in MAIN), []) for i in (0, 1))) for h in ("1", "2")]
    pre_all = [v["r_pre"] for v in VOL if v.get("r_pre") is not None]
    say(f"\nпара колёс №{NO(w1[0])} и №{NO(w2[0])} — корреляция вдоль оси за 1 с после начала залпа (атангенс Фишера)")
    say(f"  отсчёты — через ведущего: у {N_AX} залпов из {len(VOL)} есть у обоих колёс" if N_AX
        else "  отсчёты — из пакетов imu (платы на роутере)")
    say(f"  главное ({MN}): {fmt(pooled, '', 3)} → {verdict(pooled, halves)}")
    say("  половины серии: " + " · ".join(f"{i + 1}: {fmt(h, '', 3)}" for i, h in enumerate(halves)))
    if pre_all:
        say(f"  до залпа (все): средняя z Фишера {np.mean(pre_all):+.3f} — связь колёс через раму и без залпа".replace(".", ","))
    cond = by(None, lambda v: R(v)["code"], "r_post")
    for c in CODES:
        if c in cond:
            say(f"  {c}: {fmt(contrast(*cond[c]), '', 3)}")
    gp = by(None, lambda v: R(v)["gap"] if R(v)["code"] in MAIN else None, "r_post")
    cs = {g: contrast(*gp[g]) for g in sorted(gp, key=lambda s: float(s or 0))}
    for g, c in cs.items():
        say(f"  {g} см ({MN}): {fmt(c, '', 3)}")
    REPORT["pair"] = {"agents": [NO(w1[0]), NO(w2[0])], "main": pooled, "halves": halves,
                      "verdict": verdict(pooled, halves), "by_gap": cs, "source": "ax" if N_AX else "imu", "n_ax": N_AX}
else:
    say("\nпара колёс: нет оси колеса (ни отчёта ведущего с ax, ни пакетов imu) у агентов с датчиком обода на обоих колёсах")

# ---------- залп как устройство ----------
bal = sum(1 for v in VOL if v["bal"])
dts = []
for v in VOL:
    t1 = [x[0] for m, x in v["per"].items() if m in w1]
    t2 = [x[0] for m, x in v["per"].items() if m in w2]
    if t1 and t2:
        dts.append(abs(t1[0] - t2[0]) * 1000)
late = [p["late"] for ps in VLP.values() for p in ps if isinstance(p.get("late"), list) and len(p["late"]) == 2 and not p.get("m")]
miss = {m: (max((p.get("miss") or 0) for p in ps) if ps else 0, max((p.get("skip") or 0) for p in ps) if ps else 0)
        for m, ps in VLP.items()}
say(f"\nзалп: таблицы сошлись в {bal} из {len(VOL)} ({100 * bal / len(VOL):.1f} %)".replace(".", ","))
if dts:
    say(f"  начало залпа у колёс 1 и 2 по часам сервера: разница — медиана {np.median(dts):.1f} мс, "
        f"95 % — до {np.percentile(dts, 95):.1f} мс (точность перевода часов — единицы мс)".replace(".", ","))
if late:
    la = np.asarray(late, float)
    say(f"  чужие кадры — опоздание от начала слота: среднее {la[:, 0].mean():.0f} мкс, наибольшее {la[:, 1].max():.0f} мкс")
if any(m in MEMBERS for m in miss):
    say("  пропущено циклов (без метки ведущего · метка поздно): "
        + ", ".join(f"№{NO(m)} {a}·{b}" for m, (a, b) in miss.items() if m in MEMBERS))
mem_ids = {NO(m) for m in MEMBERS}
CIDS = {c for r in RUNS for c in r["cids"] if c}
rows = [d for (i, c), d in VPS.items() if i in mem_ids and c in CIDS]   # отчёт ведущего: последнее состояние на настройке шага
em_share = None
if rows:
    off = {d["id"] for d in rows if d["flags"] & 1}
    vol, em = sum(d["vol"] for d in rows), sum(d["em"] for d in rows)
    em_share = em / vol if vol else None
    say(f"  без роутера: {len(off)} плат из {len({d['id'] for d in rows})}"
        + (f" · такт излучения сделан в {em} залпах плат из {vol} ({100 * em_share:.0f} %)" if vol else ""))
heard = None
hv = [VPH[v["cyc"]] for v in VOL if v["cyc"] in VPH]   # только залпы шагов
if hv:
    heard = [sum(1 for ns, h in hv if ns and h[i] >= ns) for i in range(3)]
    say(f"  ведущий слышал всех участников: такт 1 — в {heard[0]} залпах из {len(hv)}, последние такты 2 и 3 — "
        f"в {heard[1]} и {heard[2]}")
REPORT["volley"] = {"balanced": bal, "total": len(VOL), "dt_ms_median": float(np.median(dts)) if dts else None,
                    "kind_disagree": KIND_DIS, "emit_share": em_share, "leader_heard_all": heard,
                    "times_from": [NO(m) for m in EV_SRC]}

os.makedirs(os.path.join(DATA, "pair"), exist_ok=True)
out = os.path.join(DATA, "pair", f"report_{time.strftime('%Y%m%d-%H%M%S')}.json")
json.dump(REPORT, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
say(f"\nзапись: {out}")
