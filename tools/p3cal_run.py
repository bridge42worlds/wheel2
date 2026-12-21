"""Калибровка датчиков окон медленным вращением (фаза 3; расчёт — server/p3cal.py, прошивка — p3_windows.cpp, pc=1).

Колёса ровно крутятся на 2–3 скоростях; агенты с датчиками окон (ICM-42688 обода, ICM-20948, MPU-6050) копят
показания отрезками по 6 с и шлют окружность тяжести; сервер по центрам окружностей на разных скоростях находит
сдвиг нуля каждого датчика. С --apply сдвиг уходит агентам своими параметрами c0x…c1z (на ходу, номер прежний) —
прошивка вычитает его перед модулем ускорения: вход в окно и верх не уезжают на ±2–3°.

  python tools/p3cal_run.py                       # все агенты с датчиком, 30 · 45 · 60 об/мин, по 40 с
  python tools/p3cal_run.py --ids 6,14 --rpm 30,50 --sec 50 --apply
  python tools/p3cal_run.py --no-motors           # колёса крутят руками/панелью: только сбор и расчёт
  python tools/p3cal_run.py --show                # ничего не запускать: что уже собрано на сервере

Колёса в конце останавливаются (без --keep), сбор выключается (pc=0) — и при ошибке, и по Ctrl+C.
Обороты — не выше 90 об/мин (потолок ШИМ установки).
"""
import argparse, json, os, sys, time, urllib.error, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://127.0.0.1:8090")
ap.add_argument("--ids", default="", help="номера агентов через запятую; пусто — все на связи с датчиком окон")
ap.add_argument("--rpm", default="30,45,60", help="обороты ступеней, об/мин (2–3 разных, разброс ω² хотя бы в 1,5 раза)")
ap.add_argument("--sec", type=float, default=40, help="сбор на ступени, с (отрезок — 6 с)")
ap.add_argument("--settle", type=float, default=15, help="установление после смены оборотов, с")
ap.add_argument("--wheels", default="a,b", help="какими колёсами крутить: a — колесо 1, b — колесо 2")
ap.add_argument("--no-motors", action="store_true", help="моторы не трогать (крутят иначе)")
ap.add_argument("--keep", action="store_true", help="в конце колёса не останавливать")
ap.add_argument("--apply", action="store_true", help="записать найденные сдвиги агентам (c0x…c1z)")
ap.add_argument("--show", action="store_true", help="только показать собранное")
ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "p3cal"),
                help="куда записать итог (по умолчанию data/p3cal)")
A = ap.parse_args()
RPM_CAP = 90.0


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


def report(st):
    rows = st.get("sens") or []
    if not rows:
        say("отрезков нет: прошивка без калибровки (нет поля cal в пакете p3) или колёса не крутились")
        return
    for r in rows:
        f = r.get("fit")
        head = f"№{r['id']} датчик {r['i']}: отрезков {r['n']}, годных {r['good']}, скорости {r['rpm']} об/мин"
        if not f:
            last = r.get("last") or {}
            why = ("мало годных отрезков или скорости слишком близко (нужен разброс ω² ≥ 1,5)" if r["good"] else
                   f"годных нет — последний: R {last.get('R', 0):.3f} g, отклонение {last.get('rms', 0) * 1000:.0f} мg, "
                   f"обороты {last.get('turns', 0):.1f}, разброс угла {last.get('wsd', 0):.2f} рад")
            say(f"{head} — не сошлось: {why}")
            continue
        say(f"{head}\n    сдвиг нуля {f['bias_mg']} мg (|{f['bias_abs_mg']}|): по касательной {f['b_tan_mg']:+.1f}, "
            f"к оси {f['b_rad_mg']:+.1f}, вдоль оси {f['b_ax_mg']:+.1f} (с наклоном оси колеса)\n"
            f"    без поправки верх сдвинут на {f['top_shift_deg']:+.2f}°; радиус {f['r_mm']:.0f} мм; "
            f"окружность {f['R_g']:.3f} g (масштаб); разброс центров {f['rms_mg']:.1f} мg"
            + (f"\n    ключи: {' '.join(f'{k}={v}' for k, v in r['keys'].items())}" if r.get("keys") else ""))


if A.show:
    report(get("/api/p3cal"))
    sys.exit(0)

speeds = [float(x) for x in A.rpm.replace(";", ",").split(",") if x.strip()]
if len(speeds) < 2:
    sys.exit("--rpm: хотя бы две разные скорости")
if max(speeds) > RPM_CAP:
    sys.exit(f"--rpm: не выше {RPM_CAP:g} об/мин")
if (max(speeds) / min(speeds)) ** 2 < 1.5:
    sys.exit("--rpm: скорости слишком близко — ω² должен различаться хотя бы в 1,5 раза (например 30 и 45)")
wheels = [w for w in A.wheels.split(",") if w in ("a", "b")]

dash = get("/api/dash")["agents"]
want = {int(x) for x in A.ids.split(",") if x.strip()}
targets = []
for a in dash:
    s = (a.get("p3") or {}).get("s") or []
    real = [x for x in s if int(x.get("src") or 0) in (0, 1)]          # 0 — свой чип, 1 — ICM-42688 обода; 2 — шум
    if a.get("status") not in ("online", "late", "quiet"):
        continue
    if (want and a.get("id") in want) or (not want and real):
        targets.append(a)
if want - {a.get("id") for a in targets}:
    say(f"не на связи: {', '.join('№' + str(i) for i in sorted(want - {a.get('id') for a in targets}))}")
if not targets:
    sys.exit("нет агентов с датчиком окон на связи")
for a in targets:
    s = (a.get("p3") or {}).get("s") or []
    if not s:
        say(f"№{a['id']}: пакета p3 нет — датчиков окон не нашлось при загрузке")
    elif "pc" not in (a.get("p3") or {}):
        say(f"№{a['id']}: прошивка без калибровки (нет поля pc) — нужна новая прошивка")
macs = [a["mac"] for a in targets]
say("агенты: " + ", ".join(f"№{a['id']}" for a in targets))

def set_keys(sets):
    """Только pc и сдвиги нуля — поверх того, что агент уже делает (на ходу, номер настройки прежний)."""
    r = post("/api/p3cal", {"set": sets})
    if not r.get("ok"):
        raise RuntimeError(f"настройка не ушла: {r.get('error')}")


def motors(rpm):
    if A.no_motors:
        return
    for w in wheels:
        r = post("/api/motors", {"wheel": w, "mode": "rpm", "rpm": rpm} if rpm else {"wheel": w, "mode": "off"})
        if r.get("ok") is False:
            raise RuntimeError(f"моторы: {r.get('error')}")


post("/api/p3cal", {"clear": True})
t_start = time.time()
try:
    set_keys({m: {"pc": 1} for m in macs})
    say("сбор включён (pc=1): окна выключены, датчики копят отрезки по 6 с")
    for rpm in speeds:
        if A.no_motors:
            say(f"ступень {rpm:g} об/мин: выставьте обороты сами — сбор {A.settle + A.sec:.0f} с")
        else:
            motors(rpm)
            say(f"ступень {rpm:g} об/мин: установление {A.settle:.0f} с, сбор {A.sec:.0f} с")
        time.sleep(A.settle)
        t0 = time.time()
        while time.time() - t0 < A.sec:
            time.sleep(min(10.0, A.sec - (time.time() - t0)) or 0.1)
            st = get("/api/p3cal")
            seen = [f"№{r['id']}/{r['i']}: {r['n']}" for r in st.get("sens") or []]
            if seen:
                say("   отрезков: " + " · ".join(seen))
finally:
    try:
        if not A.keep:
            motors(0)
        set_keys({m: {"pc": 0} for m in macs})
        say("сбор выключен (pc=0)" + ("" if A.keep or A.no_motors else ", колёса остановлены"))
    except Exception as e:                              # noqa: BLE001
        say(f"!!! не удалось вернуть как было: {e} — выключите сбор и моторы с панели")

st = get("/api/p3cal")
report(st)
os.makedirs(A.out, exist_ok=True)
path = os.path.join(A.out, time.strftime("p3cal_%Y%m%d_%H%M%S.json"))
with open(path, "w", encoding="utf-8") as f:
    json.dump({"t0": t_start, "rpm": speeds, "sec": A.sec, "settle": A.settle, "result": st}, f, ensure_ascii=False, indent=1)
say(f"записано: {os.path.normpath(path)}")

if A.apply:
    keys = {}
    for r in st.get("sens") or []:
        if r.get("keys"):
            keys.setdefault(r["mac"], {}).update(r["keys"])
    if not keys:
        say("записывать нечего — ни один датчик не сошёлся")
    else:
        set_keys(keys)
        say("сдвиги записаны агентам (на ходу): " + "; ".join(
            f"№{next((a['id'] for a in targets if a['mac'] == m), '?')} {' '.join(f'{k}={v}' for k, v in d.items())}"
            for m, d in keys.items()))
