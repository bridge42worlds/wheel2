# -*- coding: utf-8 -*-
"""Моторы колёс: агент роли M (прошивка prime_lab, motor.h) крутит два щёточных мотора 36GP-555 через DRV8871.

Сервер раз в секунду шлёт агенту моторов MOT a=… b=… r=… w=… — ШИМ колеса 1 (a) и 2 (b) в ‰ со знаком
направления. Эта же команда — сторож: перестанет приходить (сервер упал, сеть пропала) — агент сам плавно
остановит моторы через w секунд.

Как крутятся колёса (pair):
  free     — по отдельности: у каждого свой режим;
  same     — вместе, в одну сторону: оба по настройкам колеса 1;
  opposite — навстречу: колесо 2 — по настройкам колеса 1, направление обратное;
  only1 / only2 — крутится одно колесо (по настройкам колеса 1), другое стоит.
Режим колеса (mode):
  off   — стоит;
  pwm   — заданный ШИМ, ‰;
  rpm   — заданные обороты колеса;
  zerog — невесомость наверху: обороты, при которых k = ω²r/g = 1 — по радиусу, который меряет датчик на
          ободе (ICM-42688, обороты пакета imu); нет замера — радиус из настроек. zg — отступ от неё, % оборотов
          (−20…+20; k меняется вдвое сильнее: +3 % оборотов — k ≈ 1,06): вся система неточна, опыт ставит ступени
          около расчётной невесомости.
В rpm и zerog: ШИМ = прямая подача (об/мин / RPM_FULL) + поправка ПИ по оборотам с обода; нет оборотов с
обода — только прямая подача. Пропали обороты у колеса, что шло по ним к той же цели (опыт с молчанием
телеметрии: датчик обода тоже молчит), — держится последний ШИМ (hold), пока режим, цель и направление те же;
в zerog радиус обода за 15 с молчания устаревает — цель считается по последнему радиусу, а не по настройкам.
Смена направления каждые flip минут (0 — не менять); сам переход агент
делает через остановку и паузу 1 с. Состояние — только в памяти: после перезапуска сервера колёса стоят.

Колёса стоят друг напротив друга, моторы — зеркально (mirror_fn): одинаковое направление моторов — для наблюдателя
колёса крутятся в разные стороны. «Навстречу» и «вместе» — глазами наблюдателя: при зеркале «навстречу» — моторы
в одну сторону, «вместе» — в разные.
Мосты агента: колесо 1 — на мосту a (D0/D1), колесо 2 — на мосту b (D2/D3). Подключено наоборот — swap_fn
(«колесо 1 на мосту b» в настройках установки): меняются местами только выходы в команде MOT, всё остальное
(обороты с обода, программы, панель) — по номерам колёс.

Фаза колёс (phase, docs/phase3.md раздел 13): датчики двух колёс должны попадать в невесомость по очереди — колесо 2
отстаёт от колеса 1 на phase градусов (15 при 12 датчиках на колесе). Фазу меряет ведущий залпа по временам верха
датчиков (режим «по попаданиям», vl=2) и держит сам агент моторов: поправка ПИ к ШИМ колеса 2 раз в 20 мс (motor.cpp,
MOT ph=… pb=…). Сервер в это время ведёт колесо 1 как обычно, а колесу 2 даёт тот же ШИМ, что колесу 1, без своего
ПИ: два регулятора на одном колесе спорили бы (модель tools/pass_sim.py, 10.12). Только в same и opposite.
"""
import math
import threading
import time
from dataclasses import dataclass

from bmi_layout import WHEEL1_TACH

RPM_FULL = 112.0          # об/мин на выходе редуктора при 100 % ШИМ без нагрузки (36GP-555, 12 В); колесо на валу мотора
KP, KI = 4.0, 2.0         # ПИ: ‰ ШИМ на 1 об/мин ошибки; ‰ на (об/мин · с)
KP_REV, KI_REV = 6.0, 3.0  # 17.12: ПИ по оборотам за оборот — на показание (пакет imu): ‰ на об/мин; модель колеса τ 1,5 с —
                           # под залпом (пакет раз в 4,4 с) ±1,1 об/мин против ±2,0 у прежнего, раз в 1 с — ±0,7
I_MAX = 300.0             # предел накопленной поправки, ‰
DUTY_MAX = 790.0          # потолок ШИМ с обратной связью, ‰: ниже сторожа 820 (73 об/мин — около 705 ‰)
G = 9.80665
WHEELS = {"a": "1", "b": "2"}
PAIRS = ("free", "same", "opposite", "only1", "only2")
MODES = ("off", "pwm", "rpm", "zerog")


@dataclass
class _StartupTach:
    agent: int
    at: float
    gyro: float = None
    extended: bool = False

    def allow_ramp(self, rows, wheel, elapsed, requested):
        """A fresh sample may bridge rim latency. Never substitute it for rim feedback."""
        matches = [r for r in rows if r["id"] == self.agent and r.get("ready") and not r.get("coil")]
        if len(matches) != 1:
            return False
        row = matches[0]
        at, gyro = row.get("at", 0), row.get("gyro")
        if not (at > self.at and 0 <= time.time() - at < 1.5
                and gyro is not None and math.isfinite(gyro)):
            return False
        previous, dt = self.gyro, at - self.at
        self.at, self.gyro = at, gyro
        if not 0 <= gyro < min(77.5, requested + max(3., requested * .15)):
            return False
        if gyro >= 2:
            return True
        if wheel != "a" or self.agent != WHEEL1_TACH or row.get("errors", 0):
            return False
        # The first wheel can still be taking up load at the 4 s tick.
        # At 5 s allow one more tick only on a new rise from near rest.
        if elapsed < 5:
            return True
        if (elapsed < 6 and not self.extended and dt < 1.5
                and previous is not None and 0 <= previous <= .5 and gyro >= 1):
            self.extended = True
            return True
        return False


def zero_g_rpm(r_mm):
    """Обороты, при которых наверху невесомость: ω²r = g."""
    return 60.0 / (2 * math.pi) * math.sqrt(G / (r_mm / 1000.0))


class Motors:
    def __init__(self, agents_fn, send_fn, rpm_fn, radius_fn=None, rmm_fn=None, swap_fn=None, mirror_fn=None, log=print,
                 reboot_fn=None, phase_fn=None, rev_fn=None, rim_fn=None, rim2_fn=None):
        self.agents_fn = agents_fn            # () -> [(mac, ip, alive)] агентов роли M
        # 17.12: (колесо) -> (об/мин в среднем за целые обороты последнего пакета, ключ пакета, возраст, с) или None.
        # Регулятор берёт каждое такое показание ОДИН раз: под залпом пакет приходит раз в цикл (4,4 с), прежний ПИ
        # брал одно показание три такта подряд и между ними держал ШИМ — качание ±2,4 об/мин с периодом ~40 с
        # (опыт №69); при пакете раз в секунду было ±0,6.
        self.rev_fn = rev_fn
        self.rim_fn = rim_fn
        self.rim2_fn = rim2_fn
        self.rim2_guard = self.rim2_clock = self.rim2_report = None
        self.rim_guard = None
        self.rim_clock = None
        self.rim_report = None
        self.rim_stop = None
        self.on_trip = None
        self.start_tach = {}
        self.tach_fn = lambda: []
        self.frozen = {}
        self.freeze_until = 0
        self.send_fn = send_fn                # (line, ip)
        self.rpm_fn = rpm_fn                  # (колесо "1"/"2") -> обороты с обода или None
        self.radius_fn = radius_fn or (lambda w: (None, None))   # (колесо) -> (радиус мм, k последнего оборота[, откуда радиус])
        self.rmm_fn = rmm_fn or (lambda: 450.0)                  # радиус из настроек, мм
        self.swap_fn = swap_fn or (lambda: False)                # True — колесо 1 на мосту b, колесо 2 на мосту a
        self.mirror_fn = mirror_fn or (lambda: False)            # True — колёса друг напротив друга, моторы зеркально
        self.log = log
        self.lock = threading.Lock()
        self.ramp = 500                       # ‰ в секунду
        self.wd = 5                           # с
        self.pair = "free"
        self.st = {w: {"mode": "off", "dir": 1, "pwm": 0, "rpm": 44.6, "zg": 0.0, "ezg": 0.0, "flip": 0.0, "t_flip": 0.0,
                       "i": 0.0, "duty": 0, "meas": None, "fb": False, "target": None, "r": None, "k": None,
                       "r_src": None, "eff": "off", "edir": 1, "hold": False, "dprev": 1, "mprev": "off"} for w in WHEELS}
        self.sent = None
        self.reboot_fn = reboot_fn            # (ip) -> перезапустить плату моторов: мост «ведёт», а колесо стоит
        self.stuck = {w: 0 for w in WHEELS}   # секунд подряд: ШИМ > 300 ‰, обод свежий, оборотов нет
        self.t_reboot = 0.0
        # 08.11: качание оборотов — ШИМ режима pwm умножается на 1 + a·sin(2π(t − t0)/T), у обоих колёс в фазе (зеркало):
        # каждая плата на ободе дважды за период проходит свою невесомость (радиусы ±1 см — ±3 % по оборотам)
        self.mod = None                       # {"a": доля, "T": с, "t0": эпоха}
        self.phase = None                     # фаза колёс: отставание колеса 2 от колеса 1, градусы; None — не держать
        self.phase_fn = phase_fn or (lambda: None)   # () -> фаза по отчёту ведущего (d12, lock, err, trim) или None
        self.phase_on = False                 # держится сейчас (связка same/opposite, оба колеса едут)
        self.phase_meas = None                # последний отчёт о фазе (берётся в tick вне своего замка)

    # ---------- команды ----------
    def set(self, body):
        """POST /api/motors: {pair} и/или {wheel: a|b, mode, dir, pwm, rpm, flip}, {ramp, wd} или {stop: true}."""
        with self.lock:
            if self.frozen and body.get("mode")=="off":
                body={"stop":True}
            if self.frozen and not body.get("stop"):
                raise ValueError("Автономный опыт · доступна остановка")
            if body.get("stop"):
                self.start_tach.clear()
                self.frozen.clear()
                for s in self.st.values():
                    s["mode"], s["i"], s["flip"] = "off", 0.0, 0.0
                self.log("[mot] стоп")
                return self.brief_locked()
            if "mod" in body:                         # {"a": 0.05, "T": 20} — качание ШИМ синусом; пусто — выкл
                m = body["mod"]
                if m:
                    a, T = float(m.get("a", 0.05)), float(m.get("T", 20.0))
                    if not (0.0 < a <= 0.10 and 5.0 <= T <= 600.0):
                        raise ValueError("mod: a 0…0,10, T 5…600 с")
                    self.mod = {"a": a, "T": T, "t0": float(m.get("t0") or time.time())}
                    self.log(f"[mot] качание ШИМ ±{a * 100:.1f} %, период {T:g} с")
                else:
                    self.mod = None
                    self.log("[mot] качание выкл")
            if "phase" in body:                       # {"phase": 15} — колесо 2 отстаёт на 15°; null — не держать
                ph = body["phase"]
                if ph is None or ph is False or ph == "":
                    self.phase = None
                    self.log("[mot] фаза колёс: не держать")
                else:
                    ph = float(ph)
                    if not 0.0 <= ph < 360.0:
                        raise ValueError("phase: 0…359,9° (отставание колеса 2) или null")
                    self.phase = round(ph, 1)
                    self.st["b"]["i"] = 0.0
                    self.log(f"[mot] фаза колёс: колесо 2 отстаёт на {self.phase:g}°")
            if "ramp" in body:
                self.ramp = int(min(5000, max(50, float(body["ramp"]))))
            if "wd" in body:
                self.wd = int(min(60, max(2, float(body["wd"]))))
            if "pair" in body:
                if body["pair"] not in PAIRS:
                    raise ValueError("pair: free, same, opposite, only1 или only2")
                if body["pair"] != self.pair:
                    for s in self.st.values():
                        s["i"] = 0.0
                self.pair = body["pair"]
                self.log(f"[mot] колёса: {self.pair}")
            w = body.get("wheel")
            if w is not None:
                if w not in self.st:
                    raise ValueError("wheel: a (колесо 1) или b (колесо 2)")
                s = self.st[w]
                self.start_tach.pop(w,None)
                if s["mode"]=="off" and body.get("mode")=="rpm" and body.get("_trial_tach"):
                    self.start_tach[w]=_StartupTach(body["_trial_tach"],time.time())
                if "mode" in body:
                    if body["mode"] not in MODES:
                        raise ValueError("mode: off, pwm, rpm или zerog")
                    if body["mode"] != s["mode"]:
                        s["i"] = 0.0
                        if s["mode"] == "off":          # колесо трогается: смена направления — через flip минут ДВИЖЕНИЯ,
                            s["t_flip"] = time.time()   # а не от момента, когда таймер задали стоящему колесу
                    s["mode"] = body["mode"]
                if "dir" in body:
                    d = 1 if int(body["dir"]) >= 0 else -1
                    if d != s["dir"]:
                        s["i"] = 0.0
                    s["dir"] = d
                if "pwm" in body:
                    s["pwm"] = int(min(1000, max(0, float(body["pwm"]))))
                if "rpm" in body:
                    s["rpm"] = float(min(RPM_FULL, max(0.0, float(body["rpm"]))))
                if "zg" in body:                          # отступ от невесомости, % оборотов
                    s["zg"] = float(min(20.0, max(-20.0, float(body["zg"] or 0))))
                if "flip" in body:
                    s["flip"] = float(min(240, max(0, float(body["flip"]))))
                    s["t_flip"] = time.time()
                self.log(f"[mot] колесо {WHEELS[w]}: {s['mode']} {'вперёд' if s['dir'] > 0 else 'назад'} "
                         f"ШИМ {s['pwm']} ‰ / {s['rpm']} об/мин, смена направления {s['flip'] or 'нет'} мин")
            return self.brief_locked()

    def apply_spec(self, spec, src=""):
        """Шаг программы (серия с планшетки): {pair, mode, dir, rpm, pwm} — связка колёс и режим ведущего
        колеса 1 (в same / opposite / only1 / only2 второе колесо идёт по нему); смена направления по таймеру — нет."""
        self.set({"pair": spec["pair"], **({"phase": spec["phase"]} if "phase" in spec else {})})
        body = {"wheel": "a", "mode": spec["mode"], "dir": spec.get("dir", 1), "flip": 0, "zg": spec.get("zg") or 0}
        for k in ("rpm", "pwm"):
            if spec.get(k) is not None:
                body[k] = spec[k]
        self.set(body)
        b = spec.get("b")
        if spec["pair"] == "free" and isinstance(b, dict):     # 17.12: колесо 2 — своя цель (каждое у своей невесомости)
            bb = {"wheel": "b", "mode": b["mode"], "dir": b.get("dir", 1), "flip": 0, "zg": b.get("zg") or 0}
            for k in ("rpm", "pwm"):
                if b.get(k) is not None:
                    bb[k] = b[k]
            self.set(bb)
        if src:
            zg = f" {float(body['zg']):+g} %" if spec["mode"] == "zerog" and body["zg"] else ""
            self.log(f"[mot] {src}: {spec['pair']} {spec['mode']}{zg}")
        return self.brief()

    def _eff(self, w):
        """Что колесо w делает на самом деле с учётом связки колёс: (режим, направление, ШИМ ‰, об/мин, отступ от невесомости %)."""
        s, L = self.st[w], self.st["a"]
        if self.pair == "free":
            return s["mode"], s["dir"], s["pwm"], s["rpm"], s["zg"]
        if (self.pair == "only1" and w == "b") or (self.pair == "only2" and w == "a"):
            return "off", 1, 0, 0.0, 0.0
        # «навстречу» — глазами наблюдателя: колёса друг напротив друга (зеркало) — моторы в одну сторону
        d = -L["dir"] if w == "b" and (self.pair == "opposite") != bool(self.mirror_fn()) else L["dir"]
        return L["mode"], d, L["pwm"], L["rpm"], L["zg"]

    @staticmethod
    def tach_report(rows, agent):
        matches = [r for r in rows if r["id"] == agent and not r["coil"]]
        if len(matches) != 1:
            return {"rpm": None, "reason": "tach absent"}
        row = matches[0]
        gyro, period = row["gyro"], row["period"]
        if not row["ready"] or gyro is None or period is None or abs(gyro-period)>3:
            return {"rpm": None, "reason": "tach stale or disagreement"}
        return dict(rpm=period, peak_rpm=max(gyro,period), tach=agent)

    def freeze(self, mapping, seconds, directions=None):
        rows = self.tach_fn()
        with self.lock:
            running = {w for w,s in self.st.items() if s["mode"]!="off"}
            if self.frozen or not running or running != set(mapping) or self.wd != 5 or self.pair!="free":
                raise ValueError("Привод не готов к фиксации")
            pending = {}
            for wheel, agent in mapping.items():
                s = self.st[wheel]
                feedback = self.tach_report(rows,agent)
                rpm = feedback["rpm"]
                guard = self.rim_guard if wheel=="a" else self.rim2_guard
                if s["flip"] or (directions is not None and directions.get(wheel)!=s["dir"]):
                    raise ValueError("Направление привода не совпадает с планом")
                if (not guard or s["mode"]!="rpm" or not s["fb"] or s["duty"]*s["dir"]<=0 or rpm is None
                        or abs(s["rpm"]-rpm)>2 or feedback["peak_rpm"]>=80):
                    raise ValueError(f"Проверьте обороты агента №{agent}")
                # tick() applies the drive sign once, after limiting the magnitude.
                pending[wheel] = (agent,abs(s["duty"]))
            self.frozen = pending
            self.freeze_until = time.monotonic()+seconds

    def _check_rim(self, report, now, wheel="a", tach_rows=()):
        if wheel=="a":
            self.rim_report=report
            guard,group=self.rim_guard,self.rim_clock
        else:
            self.rim2_report=report
            guard,group=self.rim2_guard,self.rim2_clock
        mode, _, _, requested, _ = self._eff(wheel)
        clock=(report or {}).get("aligned",{}).get("group")
        if mode=="off":
            guard=group=None
        elif not guard and report:
            guard,group=(report["fault"],now),clock
            self.rim_stop=None
        if wheel=="a":
            self.rim_guard,self.rim_clock=guard,group
        else:
            self.rim2_guard,self.rim2_clock=guard,group
        if guard is None:
            return
        generation, started=guard
        rpm=report.get("rpm") if report else None
        reason=None
        allow_ramp=False
        if wheel in self.start_tach:
            if now-started>=10 or mode!="rpm" or wheel in self.frozen or (rpm is not None and rpm>=2):
                self.start_tach.pop(wheel,None)
            else:
                allow_ramp=self.start_tach[wheel].allow_ramp(tach_rows,wheel,now-started,requested)
        if rpm is None or not math.isfinite(rpm):
            reason=(report or {}).get("reason") or "lost"
        elif wheel not in self.frozen and group!=clock:
            reason="clock"
        elif wheel not in self.frozen and generation!=report["fault"]:
            reason="sensor"
        elif rpm>=80 or report.get("peak_rpm",rpm)>=80:
            reason="overspeed"
        elif mode=="rpm" and report.get("peak_rpm",rpm)>requested+max(3.,requested*.15):
            reason="overspeed"
        elif now-started>4 and rpm<2 and abs(self.st[wheel]["duty"])>=100 and not allow_ramp:
            reason="stall"
        if reason:
            duty=self.st[wheel]["duty"]
            self.start_tach.clear()
            self.frozen.clear()
            self.rim_stop=reason
            self.rim_guard=self.rim2_guard=None
            for st in self.st.values():
                st.update(mode="off",i=0.,flip=0.,duty=0,fb=False,hold=False,dh=[])
            self.log(f"[mot] {wheel} stop: {reason}, clock {group} -> {clock}")
            if self.on_trip:
                self.on_trip("drive",f"Колесо {WHEELS[wheel]} · остановка привода · {reason}",
                             code=reason,requested=requested,duty=duty,rpm=rpm,
                             peak=(report or {}).get("peak_rpm"),since_start=round(now-started,3),
                             missing=(report or {}).get('missing'),fault=(report or {}).get('fault'),
                             previous_fault=generation,clock=clock,previous_clock=group,
                             tachometers=tach_rows)

    # ---------- раз в секунду ----------
    def tick(self, dt=1.0):
        now = time.time()
        meas = {w: self.rpm_fn(WHEELS[w]) for w in self.st}
        revm = {w: (self.rev_fn(WHEELS[w]) if self.rev_fn else None) for w in self.st}
        rad = {w: self.radius_fn(WHEELS[w]) for w in self.st}
        rmm = float(self.rmm_fn() or 450.0)
        swap = bool(self.swap_fn())
        report = self.rim_fn() if self.rim_fn else None
        other=self.rim2_fn() if self.rim2_fn else None
        if other is not None:
            meas["b"]=other["rpm"]
            revm["b"]=None
        if report is not None:
            meas["a"] = report["rpm"]
            revm["a"] = None
        tach_rows = self.tach_fn()
        pm = self.phase_fn()                  # замок сервера — до своего (порядок замков)
        with self.lock:
            for wheel,(agent,_) in self.frozen.items():
                reading=self.tach_report(tach_rows,agent)
                if time.monotonic()>=self.freeze_until:
                    reading=dict(rpm=None,reason="autonomous timeout")
                meas[wheel]=reading["rpm"]
                if wheel=="a":
                    report=reading
                else:
                    other=reading
            self._check_rim(report, time.monotonic(),tach_rows=tach_rows)
            if self.rim2_fn:
                self._check_rim(other, time.monotonic(),"b",tach_rows)
            self.phase_meas = pm
            leaders = list(self.st) if self.pair == "free" else ["a"]
            for w in leaders:                                  # смена направления по таймеру
                s = self.st[w]
                if s["mode"] != "off" and s["flip"] and now - s["t_flip"] >= s["flip"] * 60:
                    s["dir"], s["t_flip"] = -s["dir"], now
                    for x in self.st.values():
                        x["i"] = 0.0
                    self.log(f"[mot] колесо {WHEELS[w]}{'' if self.pair == 'free' else ' (и связанное)'}: смена направления")
            out = {}
            for w, s in self.st.items():
                mode, d, pwm, rpm_set, zg = self._eff(w)
                # 06.11: обод под счётом теряет ось и шлёт «0 об/мин», хотя колесо под ШИМ > 300 ‰ шло к цели секунду
                # назад — за один такт колесо не останавливается: это «нет данных», держать ШИМ, а не сбрасывать на разгон
                if meas[w] is not None and meas[w] > 10:
                    s["t_spin"] = now                                     # когда колесо точно крутилось
                spun = now - s.get("t_spin", 0.0) < 60
                calibrated = w == "a" and report is not None
                if not calibrated and meas[w] is not None and meas[w] < 2 and spun and abs(s["duty"]) > 300:
                    meas[w] = None
                # и внезапное «вдвое медленнее» за один-два такта под ШИМ — тоже обод (среднее с нулём), не колесо
                if not calibrated and meas[w] is not None and abs(s["duty"]) > 300 and s.get("m_prev") and now - s.get("t_m", 0.0) < 60 \
                        and meas[w] < 0.8 * s["m_prev"]:
                    meas[w] = None
                if meas[w] is not None and meas[w] > 10:
                    s["m_prev"], s["t_m"] = meas[w], now
                s["meas"], s["eff"], s["edir"], s["ezg"] = meas[w], mode, d, zg if mode == "zerog" else 0.0
                r_meas, k, r_src = (tuple(rad[w]) + (None,))[:3]
                s["k"] = k
                held = s["target"] if (s["fb"] or s["hold"]) and s["dprev"] == d and s["mprev"] == mode else None   # цель, к которой шли по оборотам
                s["hold"] = False
                if mode == "off":
                    duty, s["fb"], s["target"] = 0.0, False, None
                elif w in self.frozen:
                    duty, s["fb"], s["hold"] = self.frozen[w][1], False, True
                elif mode == "pwm":
                    duty, s["fb"], s["target"] = float(pwm), False, None
                    if self.mod:                                       # качание: синус, у обоих колёс в фазе; не выше 790 ‰
                        duty = min(DUTY_MAX, duty * (1.0 + self.mod["a"] * math.sin(2 * math.pi * (now - self.mod["t0"]) / self.mod["T"])))
                else:
                    if mode == "zerog":
                        if r_meas and 100 <= r_meas <= 2000:
                            r_use, s["r_src"] = r_meas, r_src or "обод"
                        elif meas[w] is None and s["r"] and (held is not None or spun):   # обод молчит (молчание на опыте,
                            r_use = s["r"]                                     # последний, иначе цель ушла бы на настройки
                        else:
                            r_use, s["r_src"] = rmm, "настройки"
                        s["r"] = round(r_use, 1)
                        tgt = min(RPM_FULL, zero_g_rpm(r_use) * (1.0 + zg / 100.0))     # ступень около невесомости
                    else:
                        tgt = rpm_set
                    s["target"] = round(tgt, 2)
                    ff = tgt / RPM_FULL * 1000.0
                    # Обратная связь — только когда колесо и вправду едет к цели (обод ≥ 60 % цели): на разгоне и после
                    # смены направления (агент тормозит до нуля, пауза 1 с, разгон) интегратор иначе накапливал бы
                    # ошибку «стоящего» колеса и давал перерегулирование 10–20 % на четверть минуты
                    dh = [x for x in s.get("dh") or [] if now - x[0] < 20]            # ШИМ с обратной связью за 20 с
                    rv = revm[w]
                    if rv is not None and abs(s["duty"]) >= 50 and abs(rv[0]) >= 0.6 * tgt \
                            and s["dprev"] == d and s["mprev"] == mode:
                        # 17.12: обороты за целые обороты, каждый пакет — один шаг ПИ (KP и KI — на показание);
                        # между пакетами ШИМ держится. Интеграл — только у цели (±15 %), не копить у предела ШИМ
                        if rv[1] != s.get("rkey"):
                            s["rkey"] = rv[1]
                            err = tgt - rv[0]
                            s["perr"] = err
                            raw = ff + KP_REV * err + s["i"]
                            if abs(err) <= 0.15 * tgt and (0.0 < raw < 1000.0 or (raw >= 1000.0 and err < 0) or (raw <= 0.0 and err > 0)):
                                s["i"] = max(-I_MAX, min(I_MAX, s["i"] + KI_REV * err))
                        duty, s["fb"] = ff + KP_REV * s.get("perr", 0.0) + s["i"], True
                        s["rev_meas"] = round(rv[0], 2)
                        s["dh"] = dh + [(now, max(0.0, min(1000.0, duty)))]
                    elif meas[w] is None and (held is not None or (spun and dh)) and (held is None or abs(held - tgt) <= 0.005 * tgt):
                        # оборотов нет — держать ШИМ: медиану последних 20 с с обратной связью (06.11: последний такт
                        # перед молчанием обода бывал с выбросом — колесо держало 780 ‰ полминуты), иначе последний
                        duty, s["fb"], s["hold"] = (sorted(x[1] for x in dh)[len(dh) // 2] if dh else float(abs(s["duty"]))), False, True
                    elif meas[w] is None or abs(s["duty"]) < 50 or abs(meas[w]) < 0.6 * tgt:
                        duty, s["fb"] = ff, False
                        if meas[w] is not None and abs(meas[w]) < 0.3 * tgt:
                            s["i"] = 0.0                          # колесо стоит или крутится не туда: прошлый интеграл не нужен
                    else:
                        err = tgt - meas[w]
                        raw = ff + KP * err + s["i"]
                        # интеграл — только у цели (±15 %): на разгоне к 73 об/мин (невесомость датчика на 170 мм) он
                        # набирал 300 ‰ и давал 950 ‰ — сторож ШИМ (06.11, №46)
                        if abs(err) <= 0.15 * tgt and (0.0 < raw < 1000.0 or (raw >= 1000.0 and err < 0) or (raw <= 0.0 and err > 0)):
                            s["i"] = max(-I_MAX, min(I_MAX, s["i"] + KI * err * dt))   # не копить, упёршись в предел ШИМ
                        duty, s["fb"] = ff + KP * err + s["i"], True
                        s["dh"] = dh + [(now, max(0.0, min(1000.0, duty)))]
                if mode != "pwm" and abs(s["duty"]) > 300 and s["dprev"] == d and s["mprev"] == mode:
                    duty = max(abs(s["duty"]) - 40.0, min(abs(s["duty"]) + 40.0, duty))   # не быстрее 40 ‰ за такт: выброс обода
                if mode != "pwm":
                    duty = min(duty, DUTY_MAX)                                              # с обратной связью — ниже сторожа 820
                duty = max(0.0, min(1000.0, duty))                                          # не станет выбросом ШИМ
                s["duty"] = int(round(duty)) * d
                s["dprev"], s["mprev"] = d, mode
                out[w] = s["duty"]
            A, B = self.st["a"], self.st["b"]
            self.phase_on = (self.phase is not None and self.pair in ("same", "opposite")
                             and A["eff"] != "off" and B["eff"] == A["eff"] and A["duty"] != 0)
            if self.phase_on:                     # фаза колёс: колесу 2 — ШИМ колеса 1, поправку даёт агент моторов
                B["duty"] = abs(A["duty"]) * B["edir"]
                B["i"], B["fb"] = 0.0, False
                out["b"] = B["duty"]
            ma, mb = (out["b"], out["a"]) if swap else (out["a"], out["b"])
            line = f"MOT a={ma} b={mb} r={self.ramp} w={self.wd}"
            # фаза: десятые градуса и мост колеса 2 (−1 — не держать; прежняя прошивка ключей не знает и пропускает)
            line += f" ph={int(round(self.phase * 10))} pb={0 if swap else 1}" if self.phase_on else " ph=-1"
        for mac, ip, alive in self.agents_fn():
            if alive and ip:
                self.send_fn(line, ip)
        self.sent = (round(now, 1), line)
        # зависание платы моторов (06.11, дважды): ШИМ идёт, плата довольна, колесо стоит. Обод свежий (не молчание) и
        # оборотов нет 25 с подряд при ШИМ > 300 ‰ — перезапустить плату командой, не чаще раза в 2 мин
        for w in self.st:
            s = self.st[w]
            self.stuck[w] = self.stuck[w] + dt if (abs(s["duty"]) > 300 and meas[w] is not None and meas[w] < 2) else 0
        bad = [WHEELS[w] for w in self.st if self.stuck[w] >= 25]
        if bad and now - self.t_reboot > 120:
            self.t_reboot = now
            for w in self.st:
                self.stuck[w] = 0
            # 06.11 11:00: сработал ложно (обод давал нули при 78 об/мин), а REBOOT ушёл всем платам M — и катушкам;
            # без reboot_fn — только запись в журнал
            self.log(f"[mot] колесо {', '.join(bad)}: ШИМ есть, оборотов нет 25 с"
                     + (" — перезапуск платы моторов" if self.reboot_fn else " (перезапуск выключен)"))
            if self.reboot_fn:
                for mac, ip, alive in self.agents_fn():
                    if alive and ip:
                        self.reboot_fn(ip)

    def run(self, stop=None):
        while not (stop and stop.is_set()):
            t0 = time.time()
            try:
                self.tick()
            except Exception as e:                    # noqa: BLE001 — моторы важнее одной ошибки
                self.log(f"[mot] ошибка: {e!r}")
            time.sleep(max(0.2, 1.0 - (time.time() - t0)))

    # ---------- наружу ----------
    def brief_locked(self):
        now = time.time()
        out = {}
        for w, s in self.st.items():
            lead = self.st[w] if self.pair == "free" else self.st["a"]
            out[w] = {**{k: v for k, v in s.items() if k != "t_flip"}, "wheel": WHEELS[w],
                      "flip_left": round(max(0.0, lead["flip"] * 60 - (now - lead["t_flip"])), 0) if lead["flip"] else None}
        return {"frozen":dict(self.frozen),"rim_feedback2":self.rim2_report,"rim_feedback":self.rim_report, "rim_stop":self.rim_stop, "ramp": self.ramp, "wd": self.wd, "pair": self.pair, "rpm_full": RPM_FULL, "sent": self.sent, "mod": self.mod,
                "phase": self.phase, "phase_on": self.phase_on, "phase_meas": self.phase_meas,
                "swap": bool(self.swap_fn()), "mirror": bool(self.mirror_fn()),
                "zerog_set": round(zero_g_rpm(float(self.rmm_fn() or 450.0)), 2), "wheels": out}

    def brief(self):
        with self.lock:
            return self.brief_locked()
