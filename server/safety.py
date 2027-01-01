# -*- coding: utf-8 -*-
"""Сторож безопасности (docs/safety.md, § 4): раз в секунду, в программе и при ручном управлении.

Смотрит:
  * ток каждого контура (INA219 шины колеса и катушки): вырос больше чем на pct % И больше чем на ma мА против
    начала ступени — hold_s секунд подряд. Начало ступени — эталон тока: средний ток контура за avg_s секунд,
    начиная через settle_s секунд после любой смены режима (поле, обороты, состав, новая настройка агентам).
    Ток упал — не тревога;
  * температуру плат (телеметрия каждой платы): выше tmax °C;
  * напряжение пары (INA219): ниже low_v В;
  * статику (сторож статики): отклонение держится два окна подряд (статус «dev»; одиночный всплеск — не тревога).

Сторож видит ток только у агента, который шлёт телеметрию: за посредником (gw) и в молчании (tl 2) замер стареет —
контур в GET /api/safety «слепой» (blind). Поэтому лестница идёт без молчания и с платами на роутере.

При тревоге: поле катушек выкл, моторы стоп, программа встаёт (идущий опыт обрывается), запись в журнал
data/safety.jsonl. Заземление считает дальше: если встала программа, агенты места G снова считают (hook keep_ground).
Тревога одна на событие: следующая по тому же признаку — после того как он вернулся в норму.

Сторож ничего не знает о сервере: всё через hooks (как Runner программы):
  currents() -> {контур: {"i": мА, "v": В, "age": с}}     последний замер каждого живого INA219
  temps() -> {плата: °C}                                  живые платы
  static() -> [(датчик, статус, текст)]                   статические акселерометры (static_watch.status)
  mode_sig() -> что угодно сравнимое                      подпись режима: сменилась — новый эталон тока
  coil_off(src), motor_stop(src)                          выключить поле, остановить колёса
  program_alarm(why) -> bool                              оборвать идущую программу (True — она шла)
  keep_ground()                                           после остановки программы — заземление снова считает
  log(text)
"""
import json
import math
import os
import threading
import time

DEFAULTS = {"on": True, "pct": 25, "ma": 150, "tmax": 75, "low_v": 6.5, "static": True,
            "hold_s": 5, "settle_s": 20, "avg_s": 10}
LIMITS = {"pct": (5, 200), "ma": (20, 5000), "tmax": (40, 90), "low_v": (5.0, 8.0),
          "hold_s": (2, 60), "settle_s": (5, 120), "avg_s": (3, 60)}
STALE_S = 5          # замер тока старше — не сравнивать (агент молчит)
V_HYST, T_HYST = 0.2, 3.0
KEEP = 50            # последних тревог в памяти


class Guard:
    def __init__(self, hooks, path_fn, cfg_path_fn=None, log=print):
        self.h = hooks
        self.path_fn = path_fn                # () -> путь журнала тревог (safety.jsonl в папке данных)
        self.cfg_path_fn = cfg_path_fn        # () -> путь настроек сторожа (safety.json) или None
        self.log = log
        self.lock = threading.Lock()
        self.cfg = dict(DEFAULTS)
        self.loaded = False
        self.sig = None
        self.t_change = time.time()
        self.base = {}                        # контур -> эталон тока, мА
        self.acc = {}                         # контур -> замеры для эталона
        self.rim = {}                         # питание обода: готовность к сбору эталона по контурам
        self.over = {}                        # контур -> секунд подряд выше порога
        self.latched = {}                     # ключ признака -> время тревоги (до возврата в норму)
        self.alarms = []
        self.now = {}                         # последние замеры — для GET /api/safety
        self.t_tick = None

    # ---------- настройки ----------
    def _load(self):
        self.loaded = True
        if not self.cfg_path_fn:
            return
        try:
            d = json.load(open(self.cfg_path_fn(), encoding="utf-8"))
            self.cfg.update(self._valid(d))
        except (OSError, ValueError):
            pass

    @staticmethod
    def _valid(body):
        out = {}
        for k in ("on", "static"):
            if k in body:
                out[k] = bool(body[k])
        for k, (lo, hi) in LIMITS.items():
            if body.get(k) is not None:
                v = float(body[k])
                if not lo <= v <= hi:
                    raise ValueError(f"сторож: {k} от {lo:g} до {hi:g}")
                out[k] = v if k == "low_v" else int(round(v))
        return out

    def set(self, body):
        """POST /api/safety: {"on": true, "pct": 25, "ma": 150, "tmax": 75, …}. Включение — с новым эталоном."""
        with self.lock:
            if not self.loaded:
                self._load()
            new = self._valid(body or {})
            was_on = self.cfg["on"]
            self.cfg.update(new)
            if self.cfg["on"] and not was_on:
                self._rebase(time.time())
            if self.cfg_path_fn:
                try:
                    with open(self.cfg_path_fn(), "w", encoding="utf-8") as f:
                        json.dump(self.cfg, f, ensure_ascii=False)
                except OSError as e:
                    self.log(f"[safety] настройки не записаны: {e}")
            cfg = dict(self.cfg)
        if "on" in new and new["on"] != was_on:
            self.log(f"[safety] сторож {'включён' if cfg['on'] else 'ВЫКЛЮЧЕН'}")
        return self.brief()

    def _rebase(self, now):
        self.t_change = now
        # Keep comparing against an established rim reference while the next
        # one settles. In isolation there may be no rim telemetry at all.
        self.base = {k: v for k, v in self.base.items() if k in self.rim}
        self.over = {k: v for k, v in self.over.items() if k in self.base}
        self.acc.clear()
        for state in self.rim.values():
            state.clear()

    def _rim_reference(self, k, row, now, valid):
        """Only learn the load of a complete rim. Never learn an overload."""
        state = self.rim.setdefault(k, {})
        state["agent"] = row["rim_agent"]
        if state.get("phase") == "ready":
            return
        stamp = row.get("sample_at")
        state["missing"] = row["missing"]
        if not valid or not stamp or not 0 <= row["age"] < 3:
            phase = "stale"
        elif row["missing"]:
            phase = "waiting"
        elif self.over.get(k) or ("i", k) in self.latched:
            phase = "high"
        else:
            elapsed = now - state.setdefault("since", now)
            if elapsed < self.cfg["settle_s"]:
                state["phase"] = "settling"
                state["last"] = stamp
                return
            state["phase"] = "sampling"
            if stamp <= state.get("last", 0):
                return
            state["last"] = stamp
            samples = self.acc.setdefault(k, [])
            samples.append(float(row["i"]))
            if len(samples) >= self.cfg["avg_s"]:
                self.base[k] = sum(samples) / len(samples)
                self.acc.pop(k)
                state["phase"] = "ready"
            return
        state.pop("since", None)
        state["phase"] = phase
        self.acc.pop(k, None)

    # ---------- раз в секунду ----------
    def tick(self, now=None):
        now = now or time.time()
        sig = self.h["mode_sig"]()                     # hooks — без своего замка (порядок замков: сервер — потом этот)
        cur = self.h["currents"]() or {}
        temps = self.h["temps"]() or {}
        stat = self.h["static"]() or []
        fired = []
        with self.lock:
            if not self.loaded:
                self._load()
            c = self.cfg
            self.t_tick = now
            self.now = {"i": {k: r.get("i") for k, r in cur.items()}, "v": {k: r.get("v") for k, r in cur.items()},
                        "temp": dict(temps),
                        # слепые контуры: замер старше STALE_S — агент за посредником или в молчании телеметрии
                        "blind": sorted(k for k, r in cur.items() if (r.get("age") or 0) > STALE_S)}
            if sig != self.sig:                        # смена режима: эталон тока — заново, через settle_s
                self.sig = sig
                self._rebase(now)
            if not c["on"]:
                return []
            el = now - self.t_change
            for k in self.rim.keys() - cur.keys():
                self.rim[k].clear()
                self.acc.pop(k, None)
                self.over.pop(k, None)
            for k, r in cur.items():
                i, v, age = r.get("i"), r.get("v"), r.get("age") or 0
                rim = "rim_agent" in r
                valid = age <= STALE_S and isinstance(i, (int, float)) and math.isfinite(i)
                if not valid:
                    self.over.pop(k, None)
                elif k not in self.base:
                    if not rim and el >= c["settle_s"]:
                        a = self.acc.setdefault(k, [])
                        a.append(float(i))
                        if len(a) >= c["avg_s"]:
                            self.base[k] = sum(a) / len(a)
                            self.acc.pop(k, None)
                else:
                    b = self.base[k]
                    if i > b * (1 + c["pct"] / 100.0) and i - b > c["ma"]:
                        self.over[k] = self.over.get(k, 0) + 1
                    else:
                        self.over[k] = 0
                        self.latched.pop(("i", k), None)
                    if self.over[k] >= c["hold_s"] and ("i", k) not in self.latched:
                        fired.append(("i", k, round(i), round(b),
                                      f"ток {k}: {i:.0f} мА против {b:.0f} мА в начале ступени ({self.over[k]} с подряд)"))
                if rim:
                    self._rim_reference(k, r, now, valid)
                if age <= STALE_S and isinstance(v, (int, float)) and v > 1:
                    if v < c["low_v"] and ("v", k) not in self.latched:
                        fired.append(("v", k, round(v, 2), c["low_v"], f"напряжение {k}: {v:.2f} В — ниже {c['low_v']:g} В"))
                    elif v > c["low_v"] + V_HYST:
                        self.latched.pop(("v", k), None)
            for k, t in temps.items():
                if not isinstance(t, (int, float)):
                    continue
                if t > c["tmax"] and ("t", k) not in self.latched:
                    fired.append(("t", k, round(t, 1), c["tmax"], f"температура {k}: {t:.1f} °C — выше {c['tmax']} °C"))
                elif t < c["tmax"] - T_HYST:
                    self.latched.pop(("t", k), None)
            for k, st, text in stat:
                if c["static"] and st == "dev" and ("s", k) not in self.latched:
                    fired.append(("s", k, None, None, f"статика {k}: {text}"))
                elif st != "dev":
                    self.latched.pop(("s", k), None)
            for kind, k, *_ in fired:
                self.latched[(kind, k)] = now
        for f in fired:
            self._alarm(now, *f)
        return fired

    def _alarm(self, now, kind, what, value, ref, text):
        src = f"сторож: {text}"
        acts = []
        for name, fn in (("поле выкл", "coil_off"), ("моторы стоп", "motor_stop")):
            try:
                self.h[fn](src)
                acts.append(name)
            except Exception as e:                      # noqa: BLE001 — одно не сработало, остальное всё равно
                self.log(f"[safety] {name}: {e!r}")
        try:
            if self.h["program_alarm"](text):
                acts.append("программа встала")
                if self.h.get("keep_ground"):
                    self.h["keep_ground"]()
                    acts.append("заземление считает")
        except Exception as e:                          # noqa: BLE001
            self.log(f"[safety] программа: {e!r}")
        rec = {"t": round(now, 1), "kind": {"i": "ток", "v": "напряжение", "t": "температура", "s": "статика"}[kind],
               "what": what, "value": value, "ref": ref, "text": text, "actions": acts}
        with self.lock:
            self.alarms = (self.alarms + [rec])[-KEEP:]
        try:
            os.makedirs(os.path.dirname(self.path_fn()) or ".", exist_ok=True)
            with open(self.path_fn(), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as e:
            self.log(f"[safety] журнал не записан: {e}")
        self.log(f"[safety] ТРЕВОГА — {text} → {', '.join(acts) or 'действий нет'}")

    def brief(self):
        """GET /api/safety: настройки, эталон тока ступени, последние замеры, тревоги."""
        with self.lock:
            if not self.loaded:
                self._load()
            now = time.time()
            el = now - self.t_change
            c = self.cfg
            return {"cfg": dict(c), "on": c["on"], "t_change": round(self.t_change, 1),
                    "base_in": None if el >= c["settle_s"] + c["avg_s"] else round(c["settle_s"] + c["avg_s"] - el),
                    "base": {k: round(v, 1) for k, v in self.base.items()},
                    "rim_current": {str(s["agent"]): {
                        "phase": s["phase"], "missing": list(s.get("missing", [])),
                        "samples": len(self.acc.get(k, [])), "required": c["avg_s"],
                        "settle_left": max(0, math.ceil(c["settle_s"] - (now - s.get("since", now)))),
                        "base": round(self.base[k], 1) if k in self.base else None}
                        for k, s in self.rim.items() if "phase" in s},
                    "over": {k: n for k, n in self.over.items() if n},
                    "now": self.now, "latched": [f"{a}:{b}" for a, b in self.latched],
                    "alarms": list(self.alarms[-20:]), "t_tick": self.t_tick}

    def run(self, stop=None):
        while not (stop and stop.is_set()):
            try:
                self.tick()
            except Exception as e:                      # noqa: BLE001
                self.log(f"[safety] {e!r}")
            time.sleep(1)
