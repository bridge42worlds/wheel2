"""Программа автоматического эксперимента: шаги режимов, контроль, аномалии.

Программа — список шагов. Шаг: общие параметры (cfg), свои у агентов (own),
длительность, метка «контроль», молчание телеметрии. Повторы, случайный порядок
внутри повтора, время на установление после смены режима. Можно начать с записи
эталона шума статических акселерометров (baseline_min): основные группы стоят.

Каждый шаг запускается с новым номером настройки — счётчики агентов считают
ровно этот шаг. После шага сохраняются итоги генерации и рассеяния, показатели
статических акселерометров за окно шага (без времени установления) и вывод
слежения за ними (static_watch): продолжать, повторить, проверить.

Повторить: в шаге был толчок, датчик сдвинули, сбой прибора — шаг испорчен, он
не идёт в сравнение и повторяется сразу (не больше redo раз).

Аномалия: показатель опытного шага отличается от контрольных шагов больше чем
на z их стандартных отклонений (нужно не меньше трёх контрольных). Показатели —
двух родов: статических акселерометров (полосы, разброс, форма шума) и самой
генерации по каждому агенту и всем вместе (простых и кандидатов в секунду, время
Миллера — Рабина, темп циклов группы, кадров рассеяния, температура кристалла).
Найдена — программа сама добавляет проверку: пары «тот же опыт — контроль» в
случайном порядке. Правило задаётся до запуска и не меняется по ходу (иначе
случайный выброс где-нибудь найдётся всегда).

Шаг, на котором кто-то из агентов не подтвердил настройку, испорчен так же, как
шаг с толчком: он не идёт в сравнение и повторяется.

Предсказанный ноль (nullmodel.py) — показатели, ожидание которых известно без контроля:
сырьё по источникам (q_…, s_… — доля единиц младшего бита и совпадений соседних, ‰ от
половины: прозрачный канал, сравнивается с контролем, как всё остальное), выход простых
и отсев делителями против теории (z_yield, z_td), биты простых журнала против
предсказания по сырью и способу смешивания (z_pq, z_ps), проверка счёта (det_… — ровно
0 при верном счёте). Сводка по всей программе — null_checks: z с поправкой Бонферрони
на все такие показатели, их среднее и разброс (у верного нуля около 0 и 1).

Модуль не знает внутренностей сервера: всё нужное передаётся в Runner (hooks).
"""
import json, math, os, random, threading, time
from nullmodel import yield_z, predict_bits, bits_z, det_check

TEST_S = 10         # проверка режима перед исполнением: столько секунд с телеметрией — счёт идёт, режим работает

# Ковариаты: пишутся в итоги шага, но аномалией не считаются — режимы заведомо греют по-разному,
# и «температура отличается от контроля» сказала бы только это. Сравнивать показатели нужно с
# поправкой на них (пока — глазами: они лежат рядом в записи шага).
COVARIATES = ("temp", "work", "rssi")
# Опорная поправка: колесо-пустышка работает тем же режимом в то же время, поэтому отношение «колёса на агента /
# пустышка на агента» сравнивается с тем же отношением в контроле — без дрейфа, общего у колёс и опоры.
REF = "все/опора"
# Предсказанный ноль: источники в порядке массива "e" телеметрии (бит маски источника — 1 << номер)
SRC_KEYS = ("rng", "csi", "adc", "jit", "bc", "acc", "mag", "rrg")
RAW_MIN = 1000          # отсчётов сырья источника за шаг — меньше доля единиц ничего не скажет
PRIME_MIN = 20          # простых журнала за шаг — меньше биты простых не сравнивать
DET_MAX_K = 8_000_000   # проверка счёта: дальше кандидатов сервер не пересчитывает (память, время)
NULL_Z = ("z_yield", "z_td", "z_pq", "z_ps")            # без аномалии — N(0, 1)
DET_ERR = ("det_dpr", "det_dtd", "det_miss", "det_extra")   # при верном счёте — ровно 0
INFO = ("det_n", "det_gap", "drop")                     # справка: в сравнение не идут (drop — секунд статики с толчком)
DUMMY_TMAX = 75         # потолок температуры плат колеса-пустышки, °C: радиаторов у них нет, частота та же, что у колёс


def metric_keys(m):
    """Показатели за шаг, которые сравниваются с контролем: статические (полосы, разброс, среднее,
    форма шума) и генерация; без служебного n и без ковариат."""
    return [k for k in m if k != "n" and k not in COVARIATES and k not in INFO]


# ---------- критерий аномалии ----------
# Контрольных шагов мало (3–10), и «z = отклонение / sd контролей» — это Стьюдент с n−1 степенями
# свободы, а не нормальное распределение: при трёх контролях |z| ≥ 4 случается в 7 % случаев, а не в
# 0,006 %. Показателей на шаг ~50–100 (полосы × оси × датчики + генерация по агентам), и случайный
# выброс где-нибудь находится почти на каждом шаге. Поэтому: интервал предсказания (множитель
# √(1 + 1/n)), p-вероятность по Стьюденту и поправка Бонферрони на число показателей шага; порог z
# задаёт вероятность ложной тревоги как у нормального распределения — на весь шаг.
def _betacf(a, b, x):
    maxit, eps, fpmin = 300, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = fpmin if abs(d) < fpmin else d
    d = 1 / d
    h = d
    for m in range(1, maxit + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = fpmin if abs(d) < fpmin else d
        c = 1 + aa / c
        c = fpmin if abs(c) < fpmin else c
        d = 1 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = fpmin if abs(d) < fpmin else d
        c = 1 + aa / c
        c = fpmin if abs(c) < fpmin else c
        d = 1 / d
        de = d * c
        h *= de
        if abs(de - 1) < eps:
            break
    return h


def _betai(a, b, x):
    """Регуляризованная неполная бета-функция I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a
    return 1 - bt * _betacf(b, a, 1 - x) / b


def t_p(t, df):
    """Двусторонняя вероятность |T| ≥ |t| для Стьюдента с df степенями свободы."""
    if df <= 0:
        return 1.0
    return _betai(df / 2, 0.5, df / (df + t * t))


def norm_p(z):
    """Двусторонняя вероятность |Z| ≥ |z| для нормального распределения."""
    return math.erfc(abs(z) / math.sqrt(2))


def counted(runs):
    """Шаги, которые идут в сравнение: не испорченные."""
    return [r for r in runs if not r.get("spoiled")]


def chans(r):
    """Каналы показателей шага: статические (по MAC) и генерация (gen:№…, gen:все)."""
    out = {m: v for m, v in (r.get("static") or {}).items() if v}
    out.update({"gen:" + k: v for k, v in (r.get("gen") or {}).items() if v})
    return out


def gen_name(a, mac):
    """Имя агента в показателях генерации шага: №id или хвост MAC."""
    return f"№{(a or {}).get('id') or mac[-5:]}"


def raw_stats(g, g0):
    """Сырьё за шаг по источникам: {ключ: (доля единиц младшего бита, доля совпадений соседних)} — разность счётчиков
    e (у того же номера настройки); у источника меньше RAW_MIN отсчётов — мимо."""
    e = g.get("e") or []
    e0 = (g0.get("e") or []) if g0.get("cid") == g.get("cid") else []
    out = {}
    for i, k in enumerate(SRC_KEYS[:len(e)]):
        x, x0 = e[i], e0[i] if i < len(e0) else [0] * 7
        tot, pairs = x[4] - x0[4], x[6] - x0[6]
        if tot >= RAW_MIN:
            out[k] = ((x[3] - x0[3]) / tot, (x[5] - x0[5]) / pairs if pairs > 0 else 0.5)
    return out


def null_metrics(g, g0, pr, cand, tdr, pll, st):
    """Показатели с известным ожиданием (nullmodel). Сырьё по источникам: q_… и s_… — ‰ от половины. «Каждый сам»
    у генератора: выход простых и отсев против теории (z_yield, z_td); биты простых журнала против предсказания по
    сырью и режиму (z_pq, z_ps); проверка счёта (det_…: простых и отсеянных у платы минус ожидание, пропуски и
    лишние в журнале; det_gap — журнал дошёл не весь, сверка его не делается). st — счётчики журнала или None."""
    m = {}
    rs = raw_stats(g, g0)
    for k, (q, s) in rs.items():
        m["q_" + k] = 1000 * (q - 0.5)
        m["s_" + k] = 1000 * (s - 0.5)
    bits = g.get("bits")
    if g.get("role") or not bits or cand <= 0:
        return m
    det, solo = g.get("det") or 0, not g.get("mode")
    # в эстафете и каскаде отсеянных, но не проверенных (ход кончился) считают в кандидатах; у проверки счёта числа
    # одни и те же — ей вместо z точная сверка
    if solo and not det:
        m.update(yield_z(cand, pr, tdr, bits, g.get("td") or 0))
    if det and solo:
        k1 = g.get("cand") or 0
        if k1 <= DET_MAX_K:
            logged, gap = None, 0
            if st is not None:
                gap = (g.get("pln") or 0) - (g.get("pll") or 0) - st["n"]
                if gap <= 0:
                    logged = st["det"].get(det, [])
            m.update(det_check(bits, det, g.get("td") or 0, g.get("nb") or 8, k1 - cand, k1, pr, tdr, logged, pll))
            if gap > 0:
                m["det_gap"] = gap
        return m
    if st and st["n"] >= PRIME_MIN and (solo or not g.get("raw")):   # в группе число из кусочков всех: только с хешем
        src, raw = g.get("src") or 0, g.get("raw") or 0
        words = raw <= 1 and (src == 1 or (raw == 1 and src == 128))     # слова генератора как есть
        q, s, r = predict_bits(raw, g.get("xf") or 4, [k for i, k in enumerate(SRC_KEYS) if src >> i & 1], rs, words)
        zq, zs = bits_z(st["free"], st["ones"], st["pairs"], st["same"], q, s, r)
        if zq is not None:
            m["z_pq"] = zq
        if zs is not None:
            m["z_ps"] = zs
    return m


def gen_metrics(snap, dur, snap0=None, dummy=(), null=False, plog=None):
    """Показатели генерации за шаг по каждому агенту и всем вместе. Счётчики агентов идут с момента
    применения настройки, а меряется шаг с t0 (после установления) — поэтому берётся разность со
    снимком на t0 (snap0), если он есть. Температура и доля работы — ковариаты (COVARIATES).
    dummy — агенты пустышки (неподвижная группа без мотора и поля): в «все» не входят, их сумма — «колесо-пустышка».
    Есть и колёса, и пустышка — ещё опорная поправка REF: колёса на агента к пустышке на агента в том же шаге.
    null — ещё показатели с известным ожиданием (null_metrics); plog(mac, cid) — счётчики бит журнала простых."""
    out, tot, dt = {}, {"pr_s": 0.0, "cand_s": 0.0}, {"pr_s": 0.0, "cand_s": 0.0}
    dur = max(dur, 1e-6)
    for mac, a in (snap or {}).items():
        g = a.get("gen") or {}
        if not g:
            continue
        a0 = (snap0 or {}).get(mac) or {}
        g0, gs0 = a0.get("gen") or {}, a0.get("gstat") or {}
        gs = a.get("gstat") or {}
        d = lambda x, x0, k: (x.get(k) or 0) - (x0.get(k) or 0) if (x0.get("cid") or x.get("cid")) == x.get("cid") else (x.get(k) or 0)
        # длительность — по часам агента: разность его «age» (с применения настройки) в тех же пакетах, что и счётчики.
        # Часы сервера (dur) с ними расходятся: снимок до молчания и первый пакет после него отстоят от t0 и t1 на
        # секунду-две, на коротком шаге это ±10 %. Нет age (старая прошивка) или он несуразный — часы сервера
        da = d(g, g0, "age") if isinstance(g.get("age"), (int, float)) else None
        du = da if da and 0.3 * dur <= da <= 3 * dur else dur
        m = {}
        pr = d(g, g0, "pr")
        if g.get("mode") == 1 and not g.get("role") and not g.get("gv"):   # все на одном числе: простые и циклы — у мастера
            pr = d(gs, gs0, "primes_m")
            m["cycles_s"] = d(gs, gs0, "cycles_m") / du
        elif g.get("mode") == 1 and not g.get("role"):
            m["cycles_s"] = d(gs, gs0, "cycles_m") / du
        m["pr_s"] = pr / du
        cand = d(g, g0, "cand")
        if cand > 0:
            m["cand_s"] = cand / du
            m["mr_us"] = d(g, g0, "mrus") / cand
        if g.get("role") == 1 or g.get("ss"):          # поглотитель или генератор, рассеивающий своё
            m["stx_s"] = d(g, g0, "stx") / du
        if null:
            st = plog(mac, g.get("cid")) if plog and g.get("pl") else None
            qb, q0 = g.get("qb"), (g0 or {}).get("qb") or [0, 0, 0, 0]
            if isinstance(qb, list) and qb[0] - q0[0] > 0:  # плата сама считает биты простых (таблица отрезков) —
                st = {"n": pr, "free": qb[0] - q0[0], "ones": qb[1] - q0[1], "pairs": qb[2] - q0[2],   # полнее журнала
                      "same": qb[3] - q0[3], "det": (st or {}).get("det") or {}}
            m.update(null_metrics(g, g0, pr, cand, d(g, g0, "tdr"), d(g, g0, "pll"), st))
        if a.get("temp") is not None:
            m["temp"] = a["temp"]
        if a.get("work") is not None:
            m["work"] = a["work"]
        out[gen_name(a, mac)] = m
        t = dt if mac in dummy else tot
        t["n"] = t.get("n", 0) + 1
        t["pr_s"] += m["pr_s"]
        t["cand_s"] += m.get("cand_s", 0.0)
    n, nd = tot.pop("n", 0), dt.pop("n", 0)
    if n:
        out["все"] = tot
    if nd:
        out["колесо-пустышка"] = dt
    if n and nd:            # общий дрейф (эфир, температура комнаты, время суток) у колёс и опоры сокращается
        ref = {k: (tot[k] / n) / (dt[k] / nd) for k in ("pr_s", "cand_s") if tot[k] > 0 and dt[k] > 0}
        if ref:
            out[REF] = ref
    return out


def _tests(r, ctrl, only=None):
    """Все сравнения опытного шага r с контролями ctrl: (канал, показатель, значение, среднее, sd, n, t).
    only — названные заранее показатели (program.metrics): точное имя или начало имени; пусто — все."""
    out = []
    for mac, m in chans(r).items():
        for key in metric_keys(m):
            if only and not any(key == o or key.startswith(o) for o in only):
                continue
            base = [chans(c)[mac][key] for c in ctrl if (chans(c).get(mac) or {}).get(key) is not None]
            if len(base) < 3:
                continue
            mu = sum(base) / len(base)
            sd = math.sqrt(sum((x - mu) ** 2 for x in base) / (len(base) - 1))
            if sd <= 0:
                continue
            n = len(base)
            t = (m[key] - mu) / (sd * math.sqrt(1 + 1 / n))     # интервал предсказания нового наблюдения
            out.append((mac, key, m[key], mu, sd, n, t))
    return out


def controls_for(runs, r):
    """Контрольные шаги для опытного r: названные в control_for (парный контроль) или все."""
    ctrl = [c for c in counted(runs) if c.get("control") and chans(c)]
    want = r.get("control_for")
    return [c for c in ctrl if c["name"] == want] if want else ctrl


def anomalies(runs, z_thr, only=None):
    """Опытные шаги против контрольных. Для каждого опытного шага (номер в runs) — список превышений:
    показатель, у которого вероятность по Стьюденту с поправкой на число показателей шага не больше
    вероятности |Z| ≥ z у нормального распределения. only — показатели, названные до запуска
    (program.metrics): меньше показателей — мягче поправка. Испорченные — мимо. Заодно в каждом
    опытном шаге пишется разведка (scan): три самых больших |t| с их вероятностями — чтобы было
    видно, что близко к порогу, без ложных «аномалий»."""
    found = {}
    p_thr = norm_p(z_thr)
    for idx, r in enumerate(runs):
        if r.get("control") or not chans(r) or r.get("spoiled"):
            continue
        ctrl = controls_for(runs, r)
        if len(ctrl) < 3:
            continue
        tests = _tests(r, ctrl, only)
        if not tests:
            continue
        m_tests = len(tests)
        rows = []
        fake = set(r.get("dummy_ch") or ())
        for mac, key, v, mu, sd, n, t in tests:
            p = t_p(t, n - 1)
            rows.append({"mac": mac, "metric": key, "z": round(t, 2), "value": round(v, 2), "ctrl": round(mu, 2),
                         "sd": round(sd, 3), "n": n, "p": p, "p_adj": min(1.0, p * m_tests), "tests": m_tests,
                         **({"dummy": True} if mac in fake else {})})
        rows.sort(key=lambda x: x["p"])
        r["scan"] = [{**x, "p": f"{x['p']:.2g}", "p_adj": f"{x['p_adj']:.2g}"} for x in rows[:3]]
        hits = [{**x, "p": f"{x['p']:.2g}", "p_adj": f"{x['p_adj']:.2g}"} for x in rows if x["p_adj"] <= p_thr]
        if hits:
            found[idx] = hits
    return found


def null_checks(runs, z_thr):
    """Предсказанный ноль за всю программу. z_… без аномалии — N(0, 1): поправка Бонферрони на все такие показатели
    всех шагов (ложная тревога на программу — как |Z| ≥ z у нормального); сводка по показателю — среднее и разброс
    (у верного нуля около 0 и 1). det_… при верном счёте ровно 0 — любое отличие записывается. Испорченные — мимо."""
    rows, det = [], []
    for idx, r in enumerate(runs):
        if r.get("spoiled"):
            continue
        for ch, m in chans(r).items():
            if not ch.startswith("gen:"):
                continue
            for k in NULL_Z:
                if m.get(k) is not None:
                    rows.append({"run": idx, "step": r.get("name"), "mac": ch, "metric": k, "z": m[k]})
            for k in DET_ERR:
                if m.get(k):
                    det.append({"run": idx, "step": r.get("name"), "mac": ch, "metric": k, "value": m[k]})
    n, p_thr = len(rows), norm_p(z_thr)
    for x in rows:
        x["p"] = norm_p(x["z"])
        x["p_adj"] = min(1.0, x["p"] * n)
    fmt = lambda x: {**x, "z": round(x["z"], 2), "p": f"{x['p']:.2g}", "p_adj": f"{x['p_adj']:.2g}"}
    summ = {}
    for k in NULL_Z:
        v = [x["z"] for x in rows if x["metric"] == k]
        if len(v) >= 2:
            mu = sum(v) / len(v)
            summ[k] = {"n": len(v), "mean": round(mu, 3), "sd": round(math.sqrt(sum((a - mu) ** 2 for a in v) / (len(v) - 1)), 3)}
    return {"tests": n, "hits": [fmt(x) for x in rows if x["p_adj"] <= p_thr],
            "worst": [fmt(x) for x in sorted(rows, key=lambda x: x["p"])[:3]], "det": det, "summary": summ}



# ---------- поле внутри опыта ----------
# Шаг с расписанием поля (fseq): плата молчит весь шаг, а счётчики на каждой границе k·seg снимает сама (настройка
# seg) и сдаёт таблицу после шага. Отрезок 0 — установление (настройка подтверждается, поле выкл, в разбор не идёт),
# дальше — состояния поля по расписанию. Статика по отрезку — без первых SEG_GUARD с: поле встаёт.
SEG_GUARD = 3.0


def _fseq(f, i):
    if f is None:
        return None
    if not isinstance(f, dict) or not isinstance(f.get("states"), list) or not f["states"]:
        raise ValueError(f"шаг {i + 1}: fseq — {{seg: с, states: [{{name, coil, set}}, …]}}")
    seg = int(f.get("seg") or 15)
    if not 5 <= seg <= 120:
        raise ValueError(f"шаг {i + 1}: fseq.seg от 5 до 120 с")
    if len(f["states"]) > 60:
        raise ValueError(f"шаг {i + 1}: fseq — не больше 60 состояний")
    # tab: False — «без фиксации»: плата не снимает счётчики по отрезкам (только итог шага); статика — по отрезкам
    def stage(x):                                    # 08.11: этапы внутри шага — ns (маска источника), tl, sx, stl
        out = {}
        if x.get("ns") is not None:
            ns = int(x["ns"])
            if not 1 <= ns <= 255 or ns & 2:
                raise ValueError(f"шаг {i + 1}: fseq.ns — маска источников 1…255 без CSI")
            out["ns"] = ns
        for k in ("tl", "stl"):
            if x.get(k) is not None:
                if int(x[k]) not in (0, 1, 2):
                    raise ValueError(f"шаг {i + 1}: fseq.{k} — 0, 1 или 2")
                out[k] = int(x[k])
        if x.get("sx") is not None:
            out["sx"] = 1 if x["sx"] else 0
        return out
    return {"seg": seg, "tab": f.get("tab", True) is not False, "states": [{"name": str(x.get("name") or "")[:40],
                                    "coil": x.get("coil") if isinstance(x.get("coil"), dict) else {"1": "выкл", "2": "выкл"},
                                    "set": {str(k)[:12]: str(v)[:40] for k, v in (x.get("set") or {}).items()}, **stage(x)}
                                   for x in f["states"] if isinstance(x, dict)]}


def _seg_rows(row, base):
    """Строка таблицы отрезков платы — как снимок телеметрии для gen_metrics (счётчики и сырьё e по источникам)."""
    e = [[0] * 7 for _ in SRC_KEYS]
    for x in row[4] if len(row) > 4 else []:
        if isinstance(x, list) and len(x) >= 5 and 0 <= x[0] < len(e):
            e[x[0]] = [0, 0, 0, x[1], x[2], x[3], x[4]]
    qb = row[5] if len(row) > 5 and isinstance(row[5], list) and len(row[5]) == 4 else None   # биты простых — платой
    return {**base, "cand": row[1], "tdr": row[2], "pr": row[3], "age": row[0] / 1000.0, "e": e, "pln": None, "pll": None,
            **({"qb": qb} if qb else {})}


def seg_gen(snap, tabs, plog, dummy, k):
    """Генерация отрезка k по таблицам плат (их счётчики на границах k и k + 1) и журналу (простые по времени агента):
    те же показатели, что у шага, — и отношение колёс к опоре. tabs — {mac: таблица}."""
    s1, s0, parts = {}, {}, {}
    for mac, a in snap.items():
        t = tabs.get(mac)
        if not t or len(t["rows"]) <= k + 1:
            continue
        base = {x: v for x, v in (a.get("gen") or {}).items() if x not in ("e", "cand", "tdr", "pr", "age", "mrus", "stx")}
        r0, r1 = t["rows"][k], t["rows"][k + 1]
        s0[mac] = {**a, "gen": _seg_rows(r0, base)}
        th = r1[6] if len(r1) > 6 and isinstance(r1[6], list) and len(r1[6]) >= 2 else None   # тепло на границе: 0,1 °C, 0,1 %
        s1[mac] = {**a, "gen": _seg_rows(r1, base), "temp": th[0] / 10.0 if th and th[0] > -32768 else None,
                   "work": th[1] / 10.0 if th else None}
        parts[mac] = (r0[0], r1[0])

    def plog_k(mac, cid):
        st = plog(mac, cid) if plog else None
        if not st or mac not in parts:
            return None
        lo, hi = parts[mac]
        ms, n, ones, pairs, same = st["pts"]
        sel = [i for i, v in enumerate(ms) if lo <= v < hi]
        return {"n": len(sel), "free": sum(n[i] for i in sel), "ones": sum(ones[i] for i in sel),
                "pairs": sum(pairs[i] for i in sel), "same": sum(same[i] for i in sel), "det": st["det"]}
    dur = [(hi - lo) / 1000.0 for lo, hi in parts.values()]
    return gen_metrics(s1, sum(dur) / len(dur) if dur else 1.0, s0, dummy, null=True, plog=plog_k) if s1 else {}

# ---------- колесо-пустышка ----------
# Неподвижная группа без мотора и поля, записанная в программу как колесо: в каждом шаге она работает тем же
# режимом, что и колёса (поглощение — между собой), и проверяется тем же критерием в той же семье сравнений.
# Вращения у неё нет, поэтому любая её «аномалия» — ложная тревога детектора (дрейф, эфир, температура),
# а аномалия колеса, которую в том же шаге показало и колесо-пустышка, — не от вращения.
def split_dummy(found):
    """Находки anomalies() — на колёса и на колесо-пустышку: ({шаг: [...]}, {шаг: [...]}), пустые шаги — мимо."""
    real, fake = {}, {}
    for idx, hits in found.items():
        for h in hits:
            (fake if h.get("dummy") else real).setdefault(idx, []).append(h)
    return real, fake


def placebo(runs, real, fake, fake_vd):
    """Итог колеса-пустышки: опытных шагов сравнено, из них с ложной тревогой, подтвердилось ложных (детектор
    врёт), шаги, где аномалия колёс совпала с тревогой колеса-пустышки (не от вращения)."""
    tested = sum(1 for r in counted(runs) if r.get("dummy_ch") and not r.get("control") and len(controls_for(runs, r)) >= 3)
    return {"tested": tested, "hits": len(fake), "confirmed": sum(1 for v in fake_vd.values() if v["confirmed"]),
            "shared": sorted(i for i in real if i in fake)}


def verdicts(runs, found, z_thr):
    """Вывод по каждой проверке. Шаг, на котором нашлась аномалия, повторён в паре
    с контролем несколько раз. Подтвердилось — если хотя бы в двух третях повторов
    тот же показатель того же агента отклонился в ту же сторону хотя бы на z/2
    (в тех же единицах — интервал предсказания по контролям). Иначе — случайный выброс."""
    out = {}
    for idx, hits in found.items():
        r = runs[idx]
        if r.get("confirm"):
            continue                    # аномалия внутри самой проверки — не повод для новой
        reps = [j for j, q in enumerate(runs) if q.get("confirm") and not q.get("control") and not q.get("spoiled")
                and q["step"] == r["step"]]
        if not reps:
            continue
        ctrl = controls_for(runs, r)
        best = None
        for h in hits:
            base = [chans(c)[h["mac"]][h["metric"]] for c in ctrl
                    if (chans(c).get(h["mac"]) or {}).get(h["metric"]) is not None]
            if len(base) < 3:
                continue
            n = len(base)
            mu = sum(base) / n
            sd = (math.sqrt(sum((x - mu) ** 2 for x in base) / (n - 1)) or 1e-9) * math.sqrt(1 + 1 / n)
            same = 0
            for j in reps:
                v = (chans(runs[j]).get(h["mac"]) or {}).get(h["metric"])
                if v is not None and (v - mu) / sd * math.copysign(1, h["z"]) >= z_thr / 2:
                    same += 1
            ok = same >= math.ceil(2 * len(reps) / 3)
            if best is None or same > best["same"]:
                best = {"metric": h["metric"], "mac": h["mac"], "z": h["z"], "same": same, "of": len(reps),
                        "confirmed": ok}
        if best:
            out[str(idx)] = best
    return out


MOT_PAIRS = ("free", "same", "opposite", "only1", "only2")   # как в motors.py
MOT_MODES = ("off", "pwm", "rpm", "zerog")


def _mot(m, i):
    """Вращение шага: {pair, mode, dir, rpm, pwm} — связка колёс и режим ведущего колеса 1; None — не трогать."""
    if m is None:
        return None
    if not isinstance(m, dict) or m.get("pair") not in MOT_PAIRS or m.get("mode") not in MOT_MODES:
        raise ValueError(f"шаг {i + 1}: mot — {{pair: {'/'.join(MOT_PAIRS)}, mode: {'/'.join(MOT_MODES)}}}")
    out = {"pair": m["pair"], "mode": m["mode"], "dir": 1 if int(m.get("dir", 1)) >= 0 else -1}
    if m.get("rpm") is not None:
        out["rpm"] = max(0.0, min(112.0, float(m["rpm"])))
    if m.get("pwm") is not None:
        out["pwm"] = int(max(0, min(1000, float(m["pwm"]))))
    if m.get("zg") is not None and m["mode"] == "zerog":      # ступень около невесомости, % оборотов
        out["zg"] = max(-20.0, min(20.0, float(m["zg"])))
    if "phase" in m:                                          # 17.12: фаза колёс — колесо 2 отстаёт на phase°; null — не держать
        ph = m["phase"]
        if ph is not None and not 0 <= float(ph) < 360:
            raise ValueError(f"шаг {i + 1}: mot.phase — 0…359,9° или null")
        out["phase"] = None if ph is None else round(float(ph), 1)
    if m.get("b") is not None:                                # 17.12: связка free — колесо 2 своей целью
        if out["pair"] != "free":
            raise ValueError(f"шаг {i + 1}: mot.b — только при pair: free")
        bm = _mot({**m["b"], "pair": "free"}, i)
        bm.pop("pair", None)
        out["b"] = bm
    return out


def _axes(a):
    """Словарь параметров эксперимента: {order, title, icon, values, names} — только строки, без лишнего."""
    if not isinstance(a, dict) or not isinstance(a.get("order"), list):
        return None
    order = [str(k)[:12] for k in a["order"]][:12]
    sub = lambda d: d if isinstance(d, dict) else {}
    return {"order": order,
            "title": {k: str(sub(a.get("title")).get(k, k))[:40] for k in order},
            "icon": {k: str(sub(a.get("icon")).get(k, ""))[:4] for k in order},
            "values": {k: [str(v)[:60] for v in (sub(a.get("values")).get(k) or [])][:64] for k in order},
            "names": {k: {str(v)[:60]: str(n)[:80] for v, n in list(sub(sub(a.get("names")).get(k)).items())[:64]} for k in order}}


def validate(prog):
    """Проверить программу; вернуть нормализованную. ValueError — что не так."""
    if not isinstance(prog, dict):
        raise ValueError("программа — объект JSON")
    steps = prog.get("steps") or []
    if not steps:
        raise ValueError("нет шагов")
    out = {"name": str(prog.get("name") or "программа")[:80], "steps": [],
           "repeat": max(1, min(100, int(prog.get("repeat", 1)))), "shuffle": bool(prog.get("shuffle", True)),
           "settle_s": max(0.0, float(prog.get("settle_s", 10))), "targets": prog.get("targets", "all"),
           "z": float(prog.get("z", 4.0)), "confirm": max(0, min(10, int(prog.get("confirm", 3)))),
           "baseline_min": max(0.0, min(120.0, float(prog.get("baseline_min", 0)))),
           "redo": max(0, min(5, int(prog.get("redo", 2)))),
           # пауза перед каждым повтором (кроме первого): всё стоит, ждём «продолжить» — замена аккумуляторов
           "pause_repeat": bool(prog.get("pause_repeat")),
           # пропала связь с агентами опыта и за 30 с не вернулась (сели аккумуляторы, выключили питание) — пауза
           # с причиной, а не пустые повторы; после «продолжить» испорченный опыт повторится
           "pause_lost": bool(prog.get("pause_lost", True)),
           # отклонение статики за шаг (вывод «⚠ проверить»: держится без известной причины) — повторить тот же шаг
           # сразу, до again раз подряд, чтобы не пропустить эффект; 0 — только тревога на планшетке
           "again": max(0, min(5, int(prog.get("again", 0)))),
           # отдых перед каждым шагом (docs/thermal.md, § 4.5): "stable" — пока температура не установится
           # (за rest_window_s упала не больше чем на rest_tol °C; не меньше rest_min_s и не дольше rest_max_s),
           # число — столько секунд; "below" — пока все генераторы не остынут до rest_below °C (не дольше rest_max_s);
           # 0 или нет — без отдыха
           "rest": prog.get("rest") if prog.get("rest") in ("stable", "below") else max(0.0, float(prog.get("rest") or 0)),
           "rest_below": float(prog["rest_below"]) if prog.get("rest_below") is not None else None,
           "rest_min_s": max(0.0, float(prog.get("rest_min_s", 60))),
           "rest_max_s": max(10.0, float(prog.get("rest_max_s", 360))),
           "rest_tol": max(0.1, float(prog.get("rest_tol", 0.5))),
           "rest_window_s": max(30.0, float(prog.get("rest_window_s", 90))),
           # зерно случайного порядка: с ним программу можно повторить в точности; нет — выбирается и записывается
           "seed": int(prog["seed"]) if prog.get("seed") is not None else random.randrange(1 << 30),
           # показатели, названные до запуска (точное имя или начало: "pr_s", "band"): только они проверяются
           # на аномалию, и поправка на их число мягче; пусто — все показатели (разведка)
           "metrics": [str(x)[:40] for x in (prog.get("metrics") or []) if str(x).strip()][:20],
           # эксперимент с планшетки: параметры опыта (вращение, скорость, поле, роли, совместная работа, шум) —
           # порядок вложенности, названия и значения словами; по ним отчёт считает «что влияет»
           "axes": _axes(prog.get("axes")),
           # колесо-пустышка: агенты неподвижной группы без мотора и поля — их генерация сравнивается с контролем отдельно
           # от колёс (ложная тревога детектора), в «все» не входит
           "dummy": sorted({str(m).lower() for m in (prog.get("dummy") or []) if m}),
           # потолок температуры плат колеса-пустышки в каждом шаге (свои у агентов поверх tmax шага); 0 — как у всех
           "dummy_tmax": int(prog.get("dummy_tmax", DUMMY_TMAX) or 0),
           # вывод статики «повторить» (толчок, сдвиг, сбой прибора) портит шаг; false — статика меряется и пишется,
           # но шаг в сравнение идёт (поиск отклонений генерации, когда рядом ходят люди)
           "static_spoil": bool(prog.get("static_spoil", True)),
           # эталон при вращении: колёса раскручиваются (поле выкл), потом пишется эталон — у программ, где колёса
           # крутятся всегда, отклонение «от неподвижного эталона» было бы в каждом опыте
           "baseline_mot": _mot(prog.get("baseline_mot"), -1),
           # план, записанный и запечатанный хешем до запуска (серия): только запомнить
           "plan_sha": str(prog.get("plan_sha") or "")[:64]}
    if out["dummy_tmax"] and not 40 <= out["dummy_tmax"] <= 75:
        raise ValueError("потолок колеса-пустышки: dummy_tmax от 40 до 75 °C (0 — как у всех)")
    if 0 < out["baseline_min"] < 1:
        raise ValueError("эталон — не меньше 1 минуты (или 0 — взять уже записанный)")
    if out["rest"] == "below" and not (out["rest_below"] and 20 <= out["rest_below"] <= 80):
        raise ValueError("отдых до температуры: rest_below от 20 до 80 °C")
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            raise ValueError(f"шаг {i + 1}: нужен объект")
        minutes = float(s.get("minutes", 1))
        if not 0.05 <= minutes <= 24 * 60:
            raise ValueError(f"шаг {i + 1}: длительность от 0,05 до 1440 минут")
        step = {"name": str(s.get("name") or f"шаг {i + 1}")[:100], "cfg": dict(s.get("cfg") or {}),
                "own": s.get("own"), "minutes": minutes, "control": bool(s.get("control")),
                "quiet": bool(s.get("quiet", True)),          # молчание на исполнении — обычный режим опыта
                # когда молчать: prep — после установления (обычно); start — сразу после подтверждения; never — сами
                # этапы внутри шага (fseq.tl) решают, но итоги — как у молчащего шага (агент сам вернёт телеметрию)
                "quiet_at": s.get("quiet_at") if s.get("quiet_at") in ("prep", "start", "never") else "prep",
                # шаг на агенте: длительность уходит в настройку (dur), агент сам останавливается и сдаёт итоги
                # (done = cid); сервер ждёт «сдали все». Радио выкл на шаге (ro в cfg группы) — только так
                "agent": bool(s.get("agent")),
                # парный контроль: сравнивать этот опытный шаг только с контролем такого имени
                "control_for": str(s["control_for"])[:100] if s.get("control_for") else None,
                # планшетка: несколько групп в одном шаге (колесо 1 генерирует, колесо 2 поглощает или тоже
                # генерирует своей группой) — каждая группа со своей настройкой и своим номером; агенты
                # программы вне групп на этом шаге стоят
                "groups": None,
                "coil": s.get("coil") if isinstance(s.get("coil"), dict) else None,       # поле катушек (пока запись)
                "layers": s.get("layers") if isinstance(s.get("layers"), dict) else None,  # слои словами — для ленты
                # серия с планшетки: вращение колёс на шаге (агент моторов), своё установление (смена вращения
                # дольше смены поля) и отдых только там, где меняется внешний уровень серии
                "mot": _mot(s.get("mot"), i),
                # поле по расписанию внутри опыта: шаг на агенте с отрезками (seg), плата молчит весь шаг
                "fseq": _fseq(s.get("fseq"), i),
                "settle_s": max(0.0, min(300.0, float(s["settle_s"]))) if s.get("settle_s") is not None else None,
                "rest": bool(s["rest"]) if s.get("rest") is not None else None,
                "keep_field": bool(s.get("keep_field")),   # 08.11: поле не выключать в конце шага (идёт в следующий)
                # параметры опыта ключами (эксперимент с планшетки): {"rot": "rl", "speed": "rpm:30", "field": "p0", …}
                "set": {str(k)[:12]: (None if v is None else str(v)[:60]) for k, v in list(s["set"].items())[:12]}
                       if isinstance(s.get("set"), dict) else None}
        if s.get("groups") is not None:
            gl = s.get("groups")
            if not isinstance(gl, list) or not gl:
                raise ValueError(f"шаг {i + 1}: groups — непустой список")
            step["groups"] = []
            for j, g in enumerate(gl):
                if not isinstance(g, dict):
                    raise ValueError(f"шаг {i + 1}, группа {j + 1}: нужен объект")
                tg = [str(m).lower() for m in (g.get("targets") or []) if m]
                if not tg:
                    raise ValueError(f"шаг {i + 1}, группа {j + 1}: нет агентов")
                step["groups"].append({"targets": tg, "cfg": dict(g.get("cfg") or {}), "own": dict(g.get("own") or {}),
                                       "label": str(g.get("label") or f"группа {j + 1}")[:60]})
        if not step["agent"] and (step["cfg"].get("ro") or any(g["cfg"].get("ro") for g in (step["groups"] or []))):
            raise ValueError(f"шаг {i + 1}: радио выключается только на шаге с длительностью на агенте (agent: true)")
        if step["agent"] and minutes * 60 + 60 > 7200:
            raise ValueError(f"шаг {i + 1}: шаг на агенте — не дольше 118 минут")
        out["steps"].append(step)
    if out["targets"] == "all" and any(s["groups"] for s in out["steps"]):
        out["targets"] = sorted({m for s in out["steps"] for g in (s["groups"] or []) for m in g["targets"]})
    if out["dummy"] and isinstance(out["targets"], list) and not set(out["dummy"]) <= set(out["targets"]):
        raise ValueError("колесо-пустышка: его агенты должны быть в опытах программы")
    names = {s["name"] for s in out["steps"] if s["control"]}
    for s in out["steps"]:
        if s["control_for"] and s["control_for"] not in names:
            raise ValueError(f"шаг «{s['name']}»: control_for «{s['control_for']}» — нет контрольного шага с таким именем")
        if s["control_for"] and s["control"]:
            raise ValueError(f"шаг «{s['name']}»: контрольному шагу control_for не нужен")
    if out["confirm"] and not any(s["control"] for s in out["steps"]):
        raise ValueError("для проверки аномалий нужен хотя бы один контрольный шаг (control: true)")
    return out


TEMPLATE = {
    "name": "рассеяние против пустышки и тишины",
    "baseline_min": 5, "repeat": 4, "shuffle": True, "settle_s": 10, "rest": "stable", "z": 4, "confirm": 3, "redo": 2,
    "targets": "all",
    "steps": [
        {"name": "рассеяние: каждый сам", "minutes": 3, "cfg": {"sm": 1, "sh": 0}, "control_for": "колесо-пустышка"},
        {"name": "колесо-пустышка", "minutes": 3, "cfg": {"sm": 1, "sh": 1}, "control": True},
        {"name": "тишина", "minutes": 3, "cfg": {"sm": 0}, "control": True},
    ],
}


class Runner:
    """Выполнение программы в своём потоке. hooks — функции сервера:
      apply(targets, cfg, own, force) -> cid       применить настройки
      confirmed(macs, cid, timeout) -> [не подтвердили]
      targets(spec) -> [mac]                        кому
      snapshot(macs) -> dict                        итоги агентов (счётчики шага)
      verdict(t0, t1) -> dict | None                слежение за статическими: продолжать / повторить / проверить
      metrics(t0, t1) -> {mac: {показатель: число}} показатели статических за отрезок
      static_macs() -> set                          кто из агентов статический
      baseline(minutes, stop) -> dict               записать эталон статических (ждёт конца)
      base_cfg() -> dict, base_own() -> dict        общие и свои с панели (основа шагов)
      log(text)                                     в журнал сервера
      rest(macs)                                    генераторам — стоять и остывать (80 МГц), общие не трогать
      temps(macs) -> {mac: °C}                      температура кристалла сейчас
    """

    def __init__(self, hooks, store_dir):
        self.h = hooks
        self.dir = store_dir
        self.active = None
        self.stop = threading.Event()
        self.resume = threading.Event()            # «продолжить» после паузы
        self.pause_req = None                      # просьба встать на паузу перед следующим шагом (села пара)
        self.alarm = None                          # тревога сторожа безопасности: опыт оборван, программа встала
        self.stop_after = False                    # «стоп после опыта»: доработать опыт и остановиться
        self.lock = threading.Lock()
        os.makedirs(store_dir, exist_ok=True)

    # ---------- хранение ----------
    def _path(self, pid):
        return os.path.join(self.dir, f"{pid}.json")

    def store(self, x):
        with open(self._path(x["id"]) + ".tmp", "w", encoding="utf-8") as f:
            json.dump(x, f, ensure_ascii=False, indent=1)
        # Windows не даёт заменить файл, пока его читает другой поток (запрос /api/programs) —
        # 06.10.2026 программа из-за этого падала на первом шаге. Повторить, а не падать.
        for k in range(20):
            try:
                os.replace(self._path(x["id"]) + ".tmp", self._path(x["id"]))
                return
            except PermissionError:
                if k == 19:
                    raise
                time.sleep(0.05)

    def list(self):
        out = []
        for fn in os.listdir(self.dir):
            if fn.endswith(".json"):
                try:
                    x = json.load(open(os.path.join(self.dir, fn), encoding="utf-8"))
                    out.append({k: x.get(k) for k in ("id", "state", "created", "t_start", "t_stop", "note")}
                               | {"name": (x.get("program") or {}).get("name"),
                                  "runs": len(x.get("runs", [])), "anomalies": len(x.get("anomalies", {})),
                                  "confirmed": sum(1 for v in (x.get("verdicts") or {}).values() if v["confirmed"]),
                                  "spoiled": sum(1 for r in x.get("runs", []) if r.get("spoiled")),
                                  "placebo": {k: v for k, v in (x.get("placebo") or {}).items()
                                              if k in ("tested", "hits", "confirmed")} or None,
                                  "left": len(x.get("plan") or []) - len(x.get("runs") or []),
                                  "continued": len(x.get("continued") or []),
                                  "checks": sum(1 for r in x.get("runs", [])
                                                if (r.get("watch") or {}).get("verdict") == "check")})
                except Exception:
                    pass
        return sorted(out, key=lambda r: r["id"], reverse=True)

    def get(self, pid):
        p = self._path(int(pid))
        if not os.path.exists(p):
            raise ValueError("нет такой программы")
        return json.load(open(p, encoding="utf-8"))

    # ---------- запуск ----------
    def start(self, prog, busy):
        if busy:
            raise ValueError(busy)
        with self.lock:
            if self.active:
                raise ValueError("программа уже идёт — сначала остановите её")
            prog = validate(prog)
            pid = max([r["id"] for r in self.list()] + [0]) + 1
            self.rng = random.Random(prog["seed"])        # случайный порядок воспроизводим по зерну
            plan = []
            for r in range(prog["repeat"]):
                order = list(range(len(prog["steps"])))
                if prog["shuffle"]:
                    self.rng.shuffle(order)
                plan += [{"step": i, "repeat": r + 1} for i in order]
            x = {"id": pid, "created": round(time.time(), 3), "state": "running", "program": prog, "plan": plan,
                 "runs": [], "anomalies": {}, "verdicts": {}, "confirming": [], "t_start": None, "t_stop": None,
                 "note": "", "now": None, "rig": self.h["rig"]() if self.h.get("rig") else None,
                 # основа шагов — настройки панели на момент старта; шаги их не портят, в конце — вернуть
                 "base": {"cfg": self.h["base_cfg"](), "own": self.h["base_own"]()}}
            self.active = x
            self.stop.clear()
            self.stop_after, self.pause_req, self.alarm = False, None, None
        self.store(x)
        threading.Thread(target=self._run, args=(x,), daemon=True).start()
        self.h["log"](f"[prog] №{pid} «{prog['name']}»: {len(plan)} шагов")
        return pid

    def continue_program(self, pid, busy):
        """Продолжить остановленную или прерванную программу с первого невыполненного опыта: те же опыты,
        план и зерно; итоги — в ту же запись (результаты считают все опыты вместе). Эталон заново не пишется."""
        if busy:
            raise ValueError(busy)
        with self.lock:
            if self.active:
                raise ValueError("программа уже идёт — сначала остановите её")
            x = self.get(pid)
            if x.get("state") == "running":
                raise ValueError("программа идёт")
            done = len(x.get("runs") or [])
            left = len(x.get("plan") or []) - done
            if left <= 0:
                raise ValueError("все опыты программы выполнены — продолжать нечего")
            x.setdefault("continued", []).append({"t": round(time.time(), 3), "at": done, "left": left,
                                                  "was": x.get("state"), "note": x.get("note") or ""})
            x.update(state="running", now=None, t_stop=None, note="")
            self.rng = random.Random(int(x["program"].get("seed") or 0) + done)
            self.pause_req, self.stop_after, self.alarm = None, False, None
            self.active = x
            self.stop.clear()
        self.store(x)
        threading.Thread(target=self._run, args=(x, done), daemon=True).start()
        self.h["log"](f"[prog] №{x['id']}: продолжение с опыта {done + 1}, осталось {left}")
        return x["id"]

    def mark_interrupted(self):
        """Запуск сервера: программа, оставшаяся «идёт» (сервер перезапустился посреди неё), — «прервана»;
        её можно продолжить с первого невыполненного опыта."""
        if not os.path.isdir(self.dir):
            return
        for fn in os.listdir(self.dir):
            if not fn.endswith(".json"):
                continue
            try:
                x = json.load(open(os.path.join(self.dir, fn), encoding="utf-8"))
            except Exception:
                continue
            if x.get("state") == "running":
                x.update(state="interrupted", now=None)
                x["note"] = x.get("note") or "прервана перезапуском сервера"
                self.store(x)
                self.h["log"](f"[prog] №{x['id']}: при запуске сервера была «идёт» — прервана, можно продолжить")

    def request_stop(self, now=True, cancel=False):
        """Стоп: now — сразу (идущий опыт обрывается, помечается «прерван» и при продолжении повторится);
        иначе — после текущего опыта (на паузе — сразу); cancel — снять просьбу «после опыта»."""
        x = self.active
        if not x:
            raise ValueError("программа не идёт")
        if cancel:
            self.stop_after = False
            return "cancel"
        if now or (x.get("now") or {}).get("pause") or (x.get("now") or {}).get("baseline"):
            self.stop.set()
            return "now"
        self.stop_after = True
        return "after"

    def request_pause(self, why):
        if self.active:
            self.pause_req = why

    def request_alarm(self, why):
        """Тревога сторожа безопасности (server/safety.py, docs/safety.md § 4): поле и моторы сторож уже выключил;
        идущий опыт обрывается сразу, программа встаёт с причиной. Продолжить может только человек — после разбора:
        «продолжить» (оборванный опыт повторится) или лестница ступенью ниже (tools/safety_ladder.py --from)."""
        if self.active:
            self.alarm = why
            self.stop.set()
            return True
        return False

    def request_resume(self):
        """«Продолжить»: на паузе — дальше; пауза только попрошена (опыт ещё идёт) — просьбу снять."""
        x = self.active
        if not x:
            raise ValueError("программа не идёт")
        if (x.get("now") or {}).get("pause"):
            self.resume.set()
            return "resume"
        if self.pause_req:
            self.pause_req = None
            return "cancel"
        raise ValueError("программа не на паузе")

    def request_again(self, body):
        """Тревога статики на планшетке: {n} — повторить шаг n (номер в плане, с 1) с теми же настройками сразу
        после текущего; {auto} — повторять шаг при отклонении сам, до auto раз (меняет идущую программу)."""
        with self.lock:
            x = self.active
            if not x:
                raise ValueError("программа не идёт")
            out = {}
            if body.get("auto") is not None:
                x["program"]["again"] = max(0, min(5, int(body["auto"])))
                out["again"] = x["program"]["again"]
            if body.get("n") is not None:
                n = int(body["n"])
                if not 1 <= n <= len(x["plan"]):
                    raise ValueError(f"шага {n} в плане нет")
                item = x["plan"][n - 1]
                x.setdefault("again_req", []).append({"step": item["step"], "repeat": item.get("repeat"),
                                                      "again": item.get("again", 0) + 1, "why": "оператор"})
                out["queued"] = x["program"]["steps"][item["step"]]["name"]
        # на диск запишет сама задача программы в конце шага: две записи одного файла из разных потоков сталкивались бы
        if out.get("queued"):
            self.h["log"](f"[prog] №{x['id']}: оператор просит повторить шаг «{out['queued']}»")
        return out

    def brief(self):
        x = self.active
        if not x:
            return None
        last = x["runs"][-1] if x["runs"] else None
        al = x.get("alerts") or []
        return {"id": x["id"], "name": x["program"]["name"], "state": x["state"], "now": x["now"], "alarm": self.alarm,
                "done": len(x["runs"]), "total": len(x["plan"]), "anomalies": len(x["anomalies"]),
                "placebo": {k: v for k, v in (x.get("placebo") or {}).items() if k in ("tested", "hits", "confirmed")} or None,
                "spoiled": sum(1 for r in x["runs"] if r.get("spoiled")),
                "alerts": len(al), "last_alert": al[-1] if al else None, "again": x["program"].get("again", 0),
                "pause_req": self.pause_req, "stop_req": self.stop_after, "left": len(x["plan"]) - len(x["runs"]),
                "again_wait": len(x.get("again_req") or []),
                "last": None if not last else {"name": last["name"], "watch": last.get("watch"),
                                               "spoiled": last.get("spoiled")}}

    def _run(self, x, start=0):
        prog = x["program"]
        macs = self.h["targets"](prog["targets"])
        x["targets"] = macs
        if not start:
            x["t_start"] = round(time.time(), 3)
        try:
            if not macs:
                raise RuntimeError("нет агентов")
            if prog["baseline_min"] and not start:         # эталон шума: основные группы стоят (продолжению — уже есть)
                x["now"] = {"n": 0, "of": len(x["plan"]), "name": f"эталон шума статических, {prog['baseline_min']:g} мин",
                            "control": False, "t0": round(time.time(), 3), "minutes": prog["baseline_min"],
                            "baseline": True}
                self.store(x)
                self.h["apply"](macs, {**x["base"]["cfg"], "run": 0}, x["base"]["own"], False)
                if prog.get("baseline_mot") and self.h.get("motor"):   # эталон при вращении: разгон, поле выкл
                    if self.h.get("coil_off"):
                        self.h["coil_off"]("эталон при вращении")
                    self.h["motor"](prog["baseline_mot"], "эталон при вращении")
                    self.stop.wait(30)
                self.stop.wait(3)
                x["baseline"] = self.h["baseline"](prog["baseline_min"], self.stop)
                self.store(x)
                self.h["log"](f"[prog] №{x['id']}: эталон записан")
            i = start
            rep = (x["plan"][start].get("repeat") or 1) if start < len(x["plan"]) else 1
            while i < len(x["plan"]) and not self.stop.is_set():
                if self.stop_after:                             # «стоп после опыта»: опыт доработан — всё
                    self.stop.set()
                    break
                item = x["plan"][i]
                st = prog["steps"][item["step"]]
                if prog.get("pause_repeat") and (item.get("repeat") or 0) > rep:   # начинается следующий повтор
                    rep = item["repeat"]
                    self.pause_req = None                       # одна пауза на замену — заодно и для севшей пары
                    self._pause(x, macs, rep)
                    if self.stop.is_set():
                        break
                if self.pause_req:                              # села пара: пауза перед этим шагом
                    why, self.pause_req = self.pause_req, None
                    self._pause(x, macs, None, why)
                    if self.stop.is_set():
                        break
                x["now"] = {"n": i + 1, "of": len(x["plan"]), "name": st["name"], "control": st["control"],
                            "agent": st.get("agent", False),
                            "ro": bool(st["cfg"].get("ro") or any(g["cfg"].get("ro") for g in (st.get("groups") or []))),
                            "t0": round(time.time(), 3), "minutes": st["minutes"], "confirm": item.get("confirm"),
                            "again": item.get("again", 0), "why": item.get("why")}
                self.store(x)
                rest = self._rest(x, macs) if prog["rest"] and st.get("rest") is not False else None
                if self.stop.is_set():
                    break
                run = self._one(macs, st, item, x["base"])
                if rest:
                    run["rest"] = rest
                x["runs"].append(run)
                # шаг испорчен: статические говорят «повторить» (толчок, сдвиг, сбой прибора) или кто-то
                # не подтвердил настройку (считал не то) — в сравнение не идёт, повторяется сразу
                why = ("прерван: стоп посреди опыта" if run.get("cut")
                       else "замолчали посреди опыта (питание?)" if run.get("silent")
                       else "статические: повторить" if (run.get("watch") or {}).get("verdict") == "repeat" and prog["static_spoil"]
                       else "не подтвердили настройку" if run.get("not_confirmed")
                       else "не сдали итоги" if run.get("not_done")
                       else "не вышли из молчания" if run.get("not_seen") else None)
                if why:
                    run["spoiled"], run["spoiled_why"] = True, why
                    # оборванный стопом опыт повторяется всегда — при продолжении программы он идёт первым
                    redo = run.get("cut") or (item.get("redo", 0) < prog["redo"] and not self.stop.is_set())
                    if redo:
                        x["plan"].insert(i + 1, {**item, "redo": item.get("redo", 0) + 1})
                        self.h["log"](f"[prog] №{x['id']}: шаг «{st['name']}» испорчен ({why}) — повторяю")
                    # пропала связь (сели аккумуляторы, выключили питание): кто за 30 с не вернулся — пауза с причиной,
                    # а не пустые повторы; после «продолжить» этот опыт повторится
                    lost = run.get("not_confirmed") or run.get("silent") or run.get("not_done") or run.get("not_seen") or []
                    if lost and prog.get("pause_lost", True) and self.h.get("seen") and not self.stop.is_set():
                        still = self.h["seen"](lost, time.time(), 30)
                        if still and not self.stop.is_set():
                            nm = self.h.get("name") or (lambda m: m[-5:])
                            more = f" и ещё {len(still) - 6}" if len(still) > 6 else ""
                            self.pause_req = self.pause_req or (f"нет связи с {', '.join(nm(m) for m in still[:6])}{more}: "
                                                                "проверьте питание (аккумуляторы) и продолжите")
                            if not redo:
                                x["plan"].insert(i + 1, {**item, "redo": item.get("redo", 0) + 1})
                            self.h["log"](f"[prog] №{x['id']}: {self.pause_req} — пауза перед следующим опытом")
                # тревога: статика за шаг «⚠ проверить» — отклонение от эталона держится без известной причины.
                # Записать (планшетка звенит и показывает окно) и, если велено, повторить тот же шаг сразу
                # Толчок в том же шаге делает вывод «повторить» (шаг испорчен и повторится по redo), но держащееся
                # отклонение (held — окон подряд ≥ PERSIST) всё равно отмечается тревогой: пропускать нельзя
                w = run.get("watch") or {}
                held = any((p.get("held") or 0) > 0 for p in (w.get("sensors") or {}).values())
                if w.get("verdict") == "check" and not run.get("spoiled") or held:
                    al = {"n": i + 1, "t": round(time.time(), 1), "name": st["name"], "step": item["step"],
                          "reasons": [r for p in (w.get("sensors") or {}).values() for r in (p.get("reasons") or [])
                                      if not r.startswith(("толчок", "выбросы", "сдвиг", "квантование", "пропуск", "зашкал"))][:4],
                          "auto": False, "spoiled": bool(run.get("spoiled"))}
                    run["alert"] = True
                    if not run.get("spoiled") and item.get("again", 0) < prog.get("again", 0) and not self.stop.is_set():
                        x["plan"].insert(i + 1, {"step": item["step"], "repeat": item.get("repeat"),
                                                 "again": item.get("again", 0) + 1, "why": "отклонение статики"})
                        al["auto"] = True
                        self.h["log"](f"[prog] №{x['id']}: отклонение статики на шаге «{st['name']}» — повторяю тот же шаг")
                    x.setdefault("alerts", []).append(al)
                # оператор нажал «повторить шаг ещё раз» (окно тревоги): тот же шаг — сразу после этого
                k = 1
                while x.get("again_req"):
                    x["plan"].insert(i + k, x["again_req"].pop(0))
                    k += 1
                found = anomalies(x["runs"], prog["z"], prog.get("metrics"))
                real, fake = split_dummy(found)          # тревога колеса-пустышки — не аномалия колёс, но проверяется так же
                x["anomalies"] = {str(k): v for k, v in real.items()}
                x["verdicts"] = verdicts(x["runs"], real, prog["z"])
                x["null"] = null_checks(x["runs"], prog["z"])
                if prog.get("dummy"):
                    fvd = verdicts(x["runs"], fake, prog["z"])
                    x["placebo"] = {**placebo(x["runs"], real, fake, fvd), "anomalies": {str(k): v for k, v in fake.items()},
                                    "verdicts": fvd}
                # новая аномалия у опытного шага, ещё не проверявшегося — добавить пары «опыт — контроль»
                last = len(x["runs"]) - 1
                if (last in found and prog["confirm"] and not item.get("confirm")
                        and item["step"] not in x["confirming"]):
                    x["confirming"].append(item["step"])
                    ctrls = [j for j, s in enumerate(prog["steps"]) if s["control"]]
                    pairs = []
                    want = st.get("control_for")             # парный контроль — только он
                    if want:
                        ctrls = [j for j in ctrls if prog["steps"][j]["name"] == want] or ctrls
                    for _ in range(prog["confirm"]):
                        pair = [{"step": item["step"], "repeat": 0, "confirm": True},
                                {"step": self.rng.choice(ctrls), "repeat": 0, "confirm": True}]
                        self.rng.shuffle(pair)
                        pairs += pair
                    x["plan"] = x["plan"][:i + 1] + pairs + x["plan"][i + 1:]
                    self.h["log"](f"[prog] №{x['id']}: аномалия на шаге «{st['name']}» — добавлена проверка")
                self.store(x)
                i += 1
            x["state"] = "stopped" if self.stop.is_set() else "done"
            if self.alarm:                                    # встала по тревоге сторожа — причина в записи
                x["note"], x["alarm"] = f"сторож безопасности: {self.alarm}", self.alarm
        except Exception as e:
            x["state"], x["note"] = "failed", str(e)
        finally:
            with self.lock:                                   # сначала освободить, потом всё остальное:
                self.active = None                            # иначе сбой записи оставлял «программа уже идёт» навсегда
            try:                                              # как было до программы, но стоять
                self.h["apply"](macs, {**x["base"]["cfg"], "run": 0}, x["base"]["own"], False)
            except Exception:
                pass
            if self.h.get("coil_off"):                        # программа кончилась — поле выкл
                self.h["coil_off"]("конец программы")
            if self.h.get("motor_off") and any(s.get("mot") for s in prog["steps"]):
                self.h["motor_off"]("конец программы")       # колёса крутила программа — она и останавливает
            x["t_stop"] = round(time.time(), 3)
            x["now"] = None
            try:
                self.store(x)
            except Exception as e:                            # noqa: BLE001
                self.h["log"](f"[prog] №{x['id']}: итог не записан: {e!r}")
            self.h["log"](f"[prog] №{x['id']} {x['state']}: шагов {len(x['runs'])}, аномалий {len(x['anomalies'])}")

    def _phase(self, name, dur=None):
        """Фаза идущего опыта — для планшетки: start старт (настройка агентам, поле, вращение) · prep подготовка
        (разгон, поле встаёт, агенты прогреваются) · test проверка (10 с с телеметрией: режим работает) · run
        исполнение (меряется) · upload итоги (телеметрия возвращается, итоги собираются) · rest отдых · pause пауза."""
        x = self.active
        if not x or x.get("now") is None:
            return
        t = round(time.time(), 3)
        x["now"].update(phase=name, ph_t=t, ph_dur=round(dur, 1) if dur is not None else None)
        x["now"].setdefault("phases", {})[name] = t
        self.store(x)

    def _one(self, macs, st, item, base):
        t_apply = time.time()
        mono0 = time.monotonic()                               # границы отрезков — по монотонным часам: подводка системных
        clock = lambda: t_apply + (time.monotonic() - mono0)   # часов (служба времени) не сдвинет расписание поля
        self._phase("start")
        fixed = self.h["static_macs"]()
        prog = (self.active or {}).get("program") or {}
        dummy = set(prog.get("dummy") or ())
        hot = {m: prog["dummy_tmax"] for m in dummy} if prog.get("dummy_tmax") else {}   # платы без радиаторов
        # колесо-пустышка — только в группе из одних его агентов; в группе колеса (мост, подслушивание) или в одной
        # настройке на всех агент — участник опыта, и его отклонение может быть настоящим
        dummy = {m for g in (st.get("groups") or []) if set(g["targets"]) <= dummy for m in g["targets"]}
        settle = st["settle_s"] if st.get("settle_s") is not None else self.h_settle()
        # План шага: одна настройка всем (как раньше) или несколько групп, каждая со своей настройкой и
        # своим номером (планшетка: колесо 1 — генерация, колесо 2 — поглощение или своя генерация).
        # шаг на агенте: срок — длительность плюс установление (измерение начинается после него)
        fs = st.get("fseq")
        if fs:                                                 # поле внутри опыта: отрезок 0 — установление
            settle = fs["seg"]
        dur = {"dur": min(7200, int(st["minutes"] * 60 + settle))} if st.get("agent") or fs else {}
        if fs:
            dur = {"dur": fs["seg"] * (1 + len(fs["states"])), **({"seg": fs["seg"]} if fs.get("tab", True) else {})}
        plan = []
        if st.get("groups"):
            for g in st["groups"]:
                tg = [m for m in g["targets"] if m in macs]
                if not tg:
                    continue
                own = {m: dict(o) for m, o in (base["own"] or {}).items()}
                for m, o in (g.get("own") or {}).items():
                    own[m] = {**own.get(m, {}), **o}
                # run 0 в настройке группы — контрольный шаг «все стоят»: агенты стоят, меряют только статические
                run1 = g["cfg"].get("run") != 0
                plan.append((tg, {**base["cfg"], **g["cfg"], "run": 1 if run1 else 0, **(dur if run1 else {})}, own, g["label"]))
            used = {m for tg, _, _, _ in plan for m in tg}
            idle = [m for m in macs if m not in used and m not in fixed]
        else:
            own = st["own"] if st["own"] is not None else base["own"]
            plan.append((list(macs), {**base["cfg"], **st["cfg"], "run": 1, **dur}, own, None))
            idle = []
        if ((st.get("coil") or {}).get("ac") or {}).get("sync") or any(((x["coil"].get("ac") or {}).get("sync"))
                                                                        for x in (fs or {}).get("states", [])):
            # поле с вращением: метка верха — и при молчании (это пакеты обода во время опыта)
            plan = [(tg, {**cfg, "rt": 1}, own, label) for tg, cfg, own, label in plan]
        if hot:                                                # потолок плат колеса-пустышки — в любой группе шага
            plan = [(tg, cfg, {**(own or {}), **{m: {**((own or {}).get(m) or {}), "tmax": hot[m]} for m in tg if m in hot}},
                     label) for tg, cfg, own, label in plan]
        applied = []
        if self.h.get("coil"):                                 # поле катушек шага: «+», «−», «выкл» (агенты катушек)
            self.h["coil"](st.get("coil") or {}, f"шаг «{st['name']}»")
        if st.get("mot") and self.h.get("motor"):              # вращение шага: колёса разгоняются за время установления
            self.h["motor"](st["mot"], f"шаг «{st['name']}»")
        # не заняты на этом шаге — стоят и остывают. Сначала они, потом группы: залп общий на весь состав, и агент,
        # вышедший из залпа после групп, сменил бы им список слотов (а с ним номер настройки) — шаг «не подтвердили»
        if idle:
            self.h["apply"](idle, {**base["cfg"], "run": 0, "cpu": 80, "led": 0,
                                   **({"rt": 1} if ((st.get("coil") or {}).get("ac") or {}).get("sync") else {})}, base["own"], False)
        for tg, cfg, own, label in plan:
            cid = self.h["apply"](tg, cfg, own, True)          # новый номер: счётчики — с нуля
            applied.append({"targets": tg, "cid": cid, "cfg": cfg, "own": own, "label": label})
        head = {"step": item["step"], "name": st["name"], "control": st["control"], "control_for": st.get("control_for"),
                "confirm": bool(item.get("confirm")), "repeat": item.get("repeat"), "redo": item.get("redo", 0), "quiet": st["quiet"],
                "again": item.get("again", 0), "again_why": item.get("why"),
                "cid": applied[0]["cid"] if applied else None, "cids": [a["cid"] for a in applied],
                "groups": [{"targets": a["targets"], "cid": a["cid"], "label": a["label"]} for a in applied] if st.get("groups") else None,
                "coil": st.get("coil"), "mot": st.get("mot"), "layers": st.get("layers"), "set": st.get("set"), "t_apply": round(t_apply, 3),
                # установка руками на момент шага (расстояние между колёсами) — в отчёт и сравнение
                "rig": self.h["rig"]() if self.h.get("rig") else None}
        bad = []
        for a in applied:
            bad += self.h["confirmed"](a["targets"], a["cid"], 20)
        if bad:                                                # кто-то считал не то: шаг испорчен — не ждать его целиком
            now = round(time.time(), 3)
            return {**head, "t0": now, "t1": now, "not_confirmed": bad, "agents": {}, "gen": {}, "static": {}, "watch": None}
        if st["quiet"] and st.get("quiet_at") == "start":     # 08.11: тишина сразу после подтверждения настройки — шаг
            for a in applied:                                  # продолжает тишину прошлого (этапы B → C), не ждёт отрезка 0
                own_q = {m: {**(a["own"] or {}).get(m, {}), "tl": (a["own"] or {}).get(m, {}).get("tl", 2)} for m in a["targets"]}
                (self.h.get("apply_once") or (lambda t, c, o: self.h["apply"](t, c, o, False)))(
                    a["targets"], {**a["cfg"], "tl": a["cfg"].get("tl", 2) if all(m in fixed for m in a["targets"]) else 2}, own_q)
        self._phase("prep", settle)                            # подготовка: колёса разгоняются, поле встаёт, агенты греются
        # поле внутри опыта: отрезок 0 кончается ровно через seg после настройки — границы плат по её часам
        self.stop.wait(max(0.0, t_apply + settle - time.time()) if fs else settle)
        f_rot = self.h["rot_hz"]() if fs and self.h.get("rot_hz") else None   # обод ещё говорит — частота вращения
        # проверка режима: TEST_S секунд с телеметрией — генераторы считают? (шаг на агенте и «все стоят» — без неё)
        gens = [m for a in applied if a["cfg"].get("run") for m in a["targets"] if m not in fixed]
        test, ta = None, None
        if gens and not dur and not self.stop.is_set():
            self._phase("test", TEST_S)
            s0, ta = self.h["snapshot"](macs), time.time()
            self.stop.wait(TEST_S)
            gm = gen_metrics(self.h["snapshot"](macs), time.time() - ta, s0, dummy)
            nm = self.h.get("name") or (lambda m: m)              # поглотители не считают — в «не считают» их не писать
            absn = {nm(m) for a in applied for m in a["targets"] if ((a["own"] or {}).get(m) or {}).get("role") == 1}
            idle = sorted(k for k, v in gm.items() if k not in ("все", "колесо-пустышка", REF) and k not in absn
                          and not (v.get("pr_s") or v.get("cand_s") or v.get("cycles_s")))
            test = {"s": round(time.time() - ta, 1), "pr_s": round((gm.get("все") or {}).get("pr_s") or 0, 2), "idle": idle,
                    "ok": bool((gm.get("все") or {}).get("pr_s") or (gm.get("все") or {}).get("cand_s"))}
        if st["quiet"] and st.get("quiet_at", "prep") == "prep":   # продуктовый режим: на исполнение молчат генераторы;
            for a in applied:                                  # статические меряют и шлют всё время
                # 07.11: у платы может быть своё tl в own (датчик на колесе — №6/№14 с акселерометром — не молчит, шлёт обычную
                # телеметрию, по нему смотрим как по статике на колесе); иначе статические — своё, остальные — молчание
                own_q = {m: {**(a["own"] or {}).get(m, {}),
                             "tl": (a["own"] or {}).get(m, {}).get("tl", 0 if m in fixed else 2) if (m in fixed or "tl" in ((a["own"] or {}).get(m) or {}))
                             else 2}
                         for m in a["targets"]}
                (self.h.get("apply_once") or (lambda t, c, o: self.h["apply"](t, c, o, False)))(a["targets"], {**a["cfg"], "tl": 2}, own_q)
        self._phase("run", (dur["dur"] - settle) if dur else st["minutes"] * 60)
        t0 = time.time()
        snap0 = self.h["snapshot"](macs)                       # счётчики на начало измерения: итог шага — разность
        if self.active and self.active.get("now"):
            self.active["now"]["t_meas"] = round(t0, 3)        # с этого момента шаг меряется
        not_done, segs = [], []
        if dur:                                                # шаг на агенте: ждать «сдали все», но не дольше срока + минута
            pairs = [(m, a["cid"]) for a in applied if a["cfg"].get("run") for m in a["targets"] if m not in fixed]
            deadline = t_apply + dur["dur"] + 60
            k = 0
            while not self.stop.is_set():
                if fs and k < len(fs["states"]):               # поле по расписанию: граница k + 1 по часам настройки
                    t_b = t_apply + (k + 1) * fs["seg"]
                    if clock() >= t_b:
                        sx = fs["states"][k]
                        coil = dict(sx["coil"])
                        if (coil.get("ac") or {}).get("f") == "rot":   # ∿ на частоте вращения (замерена до молчания)
                            coil["ac"] = {**coil["ac"], "f": round(f_rot or 1.2, 3)}
                        if self.h.get("coil"):
                            self.h["coil"](coil, f"шаг «{st['name']}» · отрезок {k + 1}")
                        # 08.11: этапы внутри шага — источник шума (NS), телеметрия генераторов (tl), статика (sx, stl)
                        if self.h.get("stage") and any(key in sx for key in ("ns", "tl", "sx", "stl")):
                            self.h["stage"](sx, applied, fixed, f"шаг «{st['name']}» · отрезок {k + 1}")
                        segs.append({"k": k + 1, "name": sx["name"], "set": sx["set"], "t0": round(t_b, 3),
                                     "t1": round(t_b + fs["seg"], 3), "t_cmd": round(time.time(), 3), "coil": coil})
                        k += 1
                        continue
                    self.stop.wait(min(2.0, max(0.05, t_b - clock())))
                    continue
                not_done = self.h["done"](pairs) if self.h.get("done") else []
                if not not_done or time.time() >= deadline:
                    break
                self.stop.wait(2)
            if fs and self.h.get("coil") and not st.get("keep_field"):   # keep_field: поле идёт и в следующий шаг (08.11)
                self.h["coil"]({"1": "выкл", "2": "выкл"}, f"шаг «{st['name']}» · конец")
        else:
            self.stop.wait(st["minutes"] * 60)
        t1 = time.time()
        self._phase("upload")                                  # итоги: телеметрия возвращается, счётчики и статика собираются
        cut = self.stop.is_set() and (t1 - t0 < (dur["dur"] - settle if dur else st["minutes"] * 60) - 1)
        silent = []
        gap = self.h["tel_gap"]() if self.h.get("tel_gap") else 6   # сколько секунд без пакета — «замолчал» (редкая телеметрия — дольше)
        if gap and not st["quiet"] and not cut and self.h.get("seen"):   # кто замолчал посреди опыта (питание?)
            gens = [m for a in applied if a["cfg"].get("run") for m in a["targets"] if m not in fixed]
            silent = self.h["seen"](gens, t1 - gap, 0) if gens else []
        not_seen = []
        if st["quiet"] and dur:                                # агент сам вернул телеметрию; повтор настройки запустил бы счёт заново
            pass
        elif st["quiet"]:                                      # вернуть телеметрию, чтобы забрать итоги
            for a in applied:
                self.h["apply"](a["targets"], {**a["cfg"], "tl": 0}, a["own"], False)
            if self.h.get("seen"):                             # дождаться живого пакета от каждого (повторяя настройку)
                not_seen = self.h["seen"](macs, t1, 15)
            else:
                self.stop.wait(3)
        if dur:                                                # шаг на агенте: окно — ровно срок агента, от применения до его
            t0, t1, snap0 = t_apply, t_apply + dur["dur"], None   # остановки; счётчики с нуля — снимок на t0 не нужен
        snap = self.h["snapshot"](macs)
        plog = self.h.get("plog")
        if plog and not cut:                                   # журнал простых идёт с опозданием: дождаться (до 15 с),
            until = time.time() + (60 if fs else 15)           # пока придёт всё, что плата записала к снимку (pln − pll);
            # после молчания всего опыта плата сдаёт тысячи простых, сервер проверяет каждое; пока журнал прибывает —
            # ждать дольше (долгий опыт — десятки тысяч на плату), но не больше 5 мин
            hard, got, moved = time.time() + 300, -1, time.time()
            while not self.stop.is_set() and time.time() < max(until, min(hard, moved + 20)):
                have = {m: ((plog(m, a["gen"].get("cid")) or {}).get("n") or 0) for m, a in snap.items()
                        if (a.get("gen") or {}).get("pl")}
                late = [m for m, a in snap.items() if m in have and have[m] < (a["gen"].get("pln") or 0) - (a["gen"].get("pll") or 0)]
                if not late:
                    break
                if sum(have.values()) != got:
                    got, moved = sum(have.values()), time.time()
                self.stop.wait(0.5)
        tabs = {}
        if fs and fs.get("tab", True) and self.h.get("segtab"):   # таблицы отрезков: плата шлёт их после шага, трижды
            gens = [(m, a["cid"]) for a in applied if a["cfg"].get("run") for m in a["targets"] if m not in fixed]
            until = time.time() + 20
            while not self.stop.is_set():
                tabs = {m: t for m, c in gens if (t := self.h["segtab"](m, c))}
                if len(tabs) == len(gens) or time.time() >= until:
                    break
                self.stop.wait(1)
        for x in segs:                                         # отрезки: статика без первых секунд, генерация по таблицам
            x["static"] = self.h["seg_metrics"](x["t0"] + SEG_GUARD, x["t1"]) if self.h.get("seg_metrics") else {}
            x["gen"] = seg_gen(snap, tabs, plog, dummy, x["k"]) if tabs else {}   # «без фиксации» — только статика
        stat = self.h["metrics"](t0, t1)
        for m, t in tabs.items():                              # итог шага — и биты простых, посчитанные платой
            qb = t["rows"][-1][5] if t["rows"] and len(t["rows"][-1]) > 5 else None
            if m in snap and isinstance(qb, list):
                snap[m] = {**snap[m], "gen": {**(snap[m].get("gen") or {}), "qb": qb}}
        gen = gen_metrics(snap, t1 - t0, snap0, dummy, null=True, plog=plog)
        fake = ["gen:" + gen_name(a, m) for m, a in snap.items() if m in dummy and gen_name(a, m) in gen]
        if "колесо-пустышка" in gen:
            fake.append("gen:колесо-пустышка")
        # обороты и поле по датчикам шины: на молчании их пакетов нет — берутся проверка (до молчания) и итоги (после)
        w0, w1 = (ta, time.time()) if st["quiet"] and not dur and ta else (t0, t1)
        return {**head, "t0": round(t0, 3), "t1": round(t1, 3), "not_confirmed": bad, "not_seen": not_seen, "not_done": not_done,
                "cut": cut, "silent": silent, "test": test,
                **({"segs": segs, "seg_tabs": len(tabs), "f_rot": f_rot} if fs else {}),
                "agents": snap, "gen": gen, **({"dummy_ch": fake} if fake else {}),
                "static": stat, "watch": self.h["verdict"](t0, t1),
                "snames": {m: self.h["name"](m) for m in (stat or {})} if self.h.get("name") else {},
                "field": self.h["field"](w0, w1) if self.h.get("field") else {},
                **({"sense_win": [round(w0, 3), round(w1, 3)]} if (w0, w1) != (t0, t1) else {}),
                **(self.h["extras"](w0, w1) if self.h.get("extras") else {})}   # аккумуляторы, обороты, поле катушек по датчику

    def _pause(self, x, macs, rep, why=None):
        """Пауза перед повтором rep: катушки выкл, колёса стоят, агенты на отдыхе (80 МГц) — можно менять аккумуляторы.
        Ждёт «продолжить» с планшетки (/api/program/resume) или «стоп»."""
        if self.h.get("coil_off"):
            self.h["coil_off"]("пауза")
        if self.h.get("motor_off") and any(s.get("mot") for s in x["program"]["steps"]):
            self.h["motor_off"]("пауза")
        gens = [m for m in macs if m not in self.h["static_macs"]()]
        if gens:
            self.h["rest"](gens)
        self.resume.clear()
        t0 = time.time()
        x["now"] = {**(x.get("now") or {}), "pause": True, "rest": False, "t_meas": None, "t_pause": round(t0, 3),
                    "pause_why": why or f"перед повтором {rep} из {x['program']['repeat']}: заменить аккумуляторы и продолжить"}
        self._phase("pause")
        self.h["log"](f"[prog] №{x['id']}: пауза — {x['now']['pause_why']} — ждём «продолжить»")
        while not self.stop.is_set() and not self.resume.is_set():
            self.stop.wait(1)
        x.setdefault("pauses", []).append({"repeat": rep, "why": x["now"]["pause_why"], "t0": round(t0, 3),
                                         "s": round(time.time() - t0, 1)})
        x["now"]["pause"] = False
        self.store(x)

    def _rest(self, x, macs):
        if self.h.get("coil_off"):                             # на отдыхе катушки выключены — не греются
            self.h["coil_off"]("отдых")
        """Отдых перед шагом: генераторы стоят на 80 МГц, пока температура не установится (или сколько велено).
        Каждый режим начинается из одинакового состояния; начальная температура — в итогах шага."""
        prog = x["program"]
        gens = [m for m in macs if m not in self.h["static_macs"]()]
        if not gens:
            return None
        x["now"] = {**(x.get("now") or {}), "rest": True, "t_rest": round(time.time(), 3)}
        self._phase("rest", prog["rest"] if isinstance(prog["rest"], (int, float)) and prog["rest"] else None)   # rest — секунды
        self.h["rest"](gens)
        t0 = time.time()
        hist, stable = {}, False
        while not self.stop.is_set():
            el = time.time() - t0
            cur = self.h["temps"](gens) or {}
            for m, v in cur.items():
                if v is not None:
                    hist.setdefault(m, []).append((el, v))
            if prog["rest"] == "below":                     # до температуры: все генераторы остыли ниже порога
                vals = [v for v in cur.values() if v is not None]
                if vals and max(vals) <= prog["rest_below"]:
                    stable = True
                    break
                if el >= prog["rest_max_s"]:
                    break
            elif prog["rest"] != "stable":
                if el >= prog["rest"]:
                    break
            elif el >= prog["rest_min_s"]:
                stable = True
                for m in gens:                                 # за окно упала не больше чем на rest_tol
                    pts = [v for tt, v in hist.get(m, []) if tt >= el - prog["rest_window_s"]]
                    k = max(1, len(pts) // 3)
                    if len(pts) < 6 or sum(pts[:k]) / k - sum(pts[-k:]) / k > prog["rest_tol"]:
                        stable = False
                        break
                if stable or el >= prog["rest_max_s"]:
                    break
            self.stop.wait(5)
        temps = self.h["temps"](gens) or {}
        out = {"s": round(time.time() - t0, 1), "stable": stable, "temps": temps}
        self.h["log"](f"[prog] №{x['id']}: отдых {out['s']:.0f} с" + ((" — остыли" if prog["rest"] == "below" else " — установилась") if stable else "") +
                      f"; температура {', '.join(f'{v:.1f}' for v in temps.values() if v is not None)}")
        if x.get("now"):
            x["now"]["rest"] = False
        return out

    def h_settle(self):
        return self.active["program"]["settle_s"] if self.active else 0
