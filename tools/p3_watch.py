"""Присмотр за датчиками окон фазы 3 (проверка GY-521 / MPU-6050 и ICM-42688 на старой установке, docs/p3cal.md).

Каждые несколько секунд берёт с сервера свежие пакеты p3 выбранных агентов и пишет их в CSV; раз в минуту и в конце —
сводка по каждому датчику: что прибавилось за время присмотра.

  сбои шины       err — неудачных чтений; recov — сколько раз шину и датчик поднимали заново; ovf — переполнений
                  буфера MPU-6050 (окно длиннее 81 мс или задача опоздала); drop / trunc — окно пропало / обрезано
  вход            nohit — полтора оборота без входа (|a| не опустился ниже ea: не та скорость или большой сдвиг нуля)
  верх            ntop / wins — в скольких окнах нашёлся верх; pav — где он в окне, ‰ (≈500 — ea и wd подобраны)
  два датчика     tt — время последнего верха; у двух датчиков одного агента в одном обороте разница верхов,
                  переведённая в градусы (Δt·ω), — постоянная (как стоят на ободе) + разброс: точность метода на железе

  python tools/p3_watch.py --ids 6,14 --min 30
  python tools/p3_watch.py --ids 6 --min 600 --csv data/p3watch_6.csv     # выносливость шины за ночь
"""
import argparse, csv, json, math, os, statistics, sys, time, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://127.0.0.1:8090")
ap.add_argument("--ids", required=True, help="номера агентов через запятую")
ap.add_argument("--min", type=float, default=30, help="сколько минут смотреть")
ap.add_argument("--every", type=float, default=3, help="опрос сервера, с")
ap.add_argument("--csv", default="", help="куда писать пакеты (по умолчанию data/p3watch_<время>.csv)")
A = ap.parse_args()
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CNT = ("err", "ovf", "recov", "nohit", "wins", "ntop", "drop", "trunc")
COLS = ("chip", "src", *CNT, "pos", "pav", "tt", "w", "a", "pc")


def get(p):
    return json.load(urllib.request.urlopen(A.url + p, timeout=15))


def say(t):
    print(f"{time.strftime('%H:%M:%S')} {t}", flush=True)


ids = [int(x) for x in A.ids.split(",") if x.strip()]
dash = {a.get("id"): a for a in get("/api/dash")["agents"]}
macs = {i: dash[i]["mac"] for i in ids if i in dash and dash[i].get("mac")}
for i in ids:
    if i not in macs:
        say(f"№{i}: нет на сервере")
if not macs:
    sys.exit("смотреть некого")
path = A.csv or os.path.join(ROOT, "data", time.strftime("p3watch_%Y%m%d_%H%M%S.csv"))
os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
f = open(path, "w", newline="", encoding="utf-8")
wr = csv.writer(f)
wr.writerow(["rx", "id", "seq", "i", *COLS, "temp"])

first, last, seen = {}, {}, {}          # (id, датчик) → первый и последний пакет; id → номера пакетов
dtop = {}                                # id → [разница верхов датчика 1 и 0, °]
pos = {}                                 # (id, датчик) → [pos]
lastpair = {}                            # id → (tt0, tt1) уже учтённая пара


def summary(final=False):
    for key in sorted(last):
        i, k = key
        a, b = first[key], last[key]
        inc = {c: (b.get(c) or 0) - (a.get(c) or 0) for c in CNT}
        if any(v < 0 for v in inc.values()):
            inc = {c: b.get(c) or 0 for c in CNT}       # счётчики с нуля: перезапуск платы или новая настройка
            note = " (счётчики сбросились — перезапуск или новый номер)"
        else:
            note = ""
        kind = {0: "MPU-6050" if b.get("chip") == 1 else "ICM-20948", 1: "ICM-42688 обода", 2: "шум"}.get(b.get("src"), "?")
        ps = pos.get(key) or []
        hit = f"{inc['ntop']}/{inc['wins']}" + (f" ({100 * inc['ntop'] / inc['wins']:.0f} %)" if inc["wins"] else "")
        say(f"№{i} датчик {k} ({kind}): err +{inc['err']}, recov +{inc['recov']}, ovf +{inc['ovf']}, drop +{inc['drop']}, "
            f"trunc +{inc['trunc']}, nohit +{inc['nohit']}; верх {hit}, pav {b.get('pav')}"
            + (f", pos медиана {statistics.median(ps):.0f} ‰ ({min(ps)}…{max(ps)})" if ps else "") + note)
    for i, d in sorted(dtop.items()):
        if len(d) >= 3:
            m, sd = statistics.mean(d), statistics.stdev(d)
            say(f"№{i}: верх датчика 1 минус датчика 0 — {m:+.2f}° (постоянная: как стоят) ± {sd:.2f}° (разброс), "
                f"пар {len(d)}" + (f"; 95 % в ±{sorted(abs(x - m) for x in d)[int(0.95 * (len(d) - 1))]:.2f}°" if final else ""))


t_end = time.time() + A.min * 60
t_sum = time.time() + 60
say(f"смотрю {', '.join('№' + str(i) for i in macs)} {A.min:g} мин; пакеты — {os.path.normpath(path)}")
try:
    while time.time() < t_end:
        for i, mac in macs.items():
            try:
                rec = get(f"/api/recent?mac={mac}")
            except Exception as e:                       # noqa: BLE001
                say(f"№{i}: сервер не ответил ({e})")
                continue
            temp = next((p.get("temp") for p in reversed(rec) if p.get("type") == "tel"), None)
            for p in rec:
                if p.get("type") != "p3" or p.get("seq") in seen.setdefault(i, set()):
                    continue
                seen[i].add(p.get("seq"))
                ss = {int(s.get("i", 0)): s for s in p.get("s") or []}
                for k, s in ss.items():
                    s = {**s, "pc": p.get("pc")}
                    wr.writerow([p.get("rx"), i, p.get("seq"), k, *[s.get(c) for c in COLS], temp])
                    key = (i, k)
                    first.setdefault(key, s)
                    if key in last and s.get("ntop") != last[key].get("ntop") and (s.get("pos") if s.get("pos") is not None else -1) >= 0:
                        pos.setdefault(key, []).append(s["pos"])   # верх нашёлся с прошлого пакета: где лёг
                    last[key] = s
                s0, s1 = ss.get(0), ss.get(1)
                pair = (s0 or {}).get("tt"), (s1 or {}).get("tt")
                if s0 and s1 and all(pair) and pair != lastpair.get(i) and (s0.get("w") or 0) > 3:
                    lastpair[i] = pair
                    w = (s0["w"] + s1.get("w", s0["w"])) / 2 if s1.get("w") else s0["w"]
                    d = ((s1["tt"] - s0["tt"] + (1 << 31)) % (1 << 32)) - (1 << 31)   # мкс, младшие 32 бита
                    T = 2 * math.pi / w * 1e6
                    if abs(d) < T / 2:
                        dtop.setdefault(i, []).append(math.degrees(d * 1e-6 * w))
        f.flush()
        if time.time() >= t_sum:
            t_sum += 60
            summary()
        time.sleep(A.every)
except KeyboardInterrupt:
    pass
f.close()
say("итог:")
summary(final=True)
