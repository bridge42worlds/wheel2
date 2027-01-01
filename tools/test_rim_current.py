"""Current reference tests. No installation network or actuator commands."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import monitor
from safety import Guard


class RimCurrent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = 1000
        self.mode = 1
        self.actions = []
        self.rows = {}
        self.temps = {}
        self.guard = Guard(dict(
            currents=lambda: self.rows, temps=lambda: self.temps, static=lambda: [],
            mode_sig=lambda: self.mode,
            coil_off=lambda _: self.actions.append("field"),
            motor_stop=lambda _: self.actions.append("motor"),
            program_alarm=lambda _: False,
        ), lambda: str(Path(tmp.name) / "events.jsonl"), log=lambda _: None)

    def ticks(self, n, ma=460, missing=(), voltage=8, age=0, stamp=None):
        for _ in range(n):
            self.t += 1
            self.rows["№29"] = dict(i=ma, v=voltage, age=age, rim_agent=29,
                                    sample_at=stamp or self.t, missing=list(missing))
            self.guard.tick(self.t)

    def test_alone_then_full(self):
        self.rows["coil"] = dict(i=200, v=8, age=0)
        self.ticks(90, 85, [22, 23, 25, 26, 27, 28])
        self.ticks(40, 428, [22])
        self.assertEqual(self.guard.base, {"coil": 200})
        self.assertEqual(self.guard.brief()["rim_current"]["29"]["missing"], [22])
        self.ticks(20, 440)
        self.assertNotIn("№29", self.guard.acc)
        self.ticks(9, 460)
        self.assertNotIn("№29", self.guard.base)
        self.ticks(1, 470)
        self.assertEqual(self.guard.base["№29"], 461)
        self.assertEqual(self.guard.brief()["rim_current"]["29"]["phase"], "ready")
        self.assertFalse(self.actions)

    def test_interrupted_average(self):
        self.ticks(29, 380)
        self.ticks(1, 300, [27])
        self.ticks(29, 405)
        self.ticks(1, age=6)
        self.ticks(29, 450)
        self.ticks(1, stamp=self.t, age=1)
        self.assertNotIn("№29", self.guard.base)
        self.ticks(1, 450)
        self.assertEqual(self.guard.base["№29"], 450)

    def test_meter_goes_offline(self):
        self.ticks(29)
        self.rows.clear()
        self.guard.tick(self.t + .1)
        self.ticks(29, 480)
        self.assertNotIn("№29", self.guard.base)
        self.ticks(1, 480)
        self.assertEqual(self.guard.base["№29"], 480)

    def test_isolated_rim_does_not_disable_current_check(self):
        self.ticks(30)
        self.mode += 1
        quiet = sorted(monitor.bmi_layout.WHEEL1)
        self.ticks(45, 350, quiet)
        self.assertEqual(self.guard.base["№29"], 460)
        self.ticks(4, 720, quiet)
        self.assertFalse(self.actions)
        self.ticks(1, 720, quiet)
        self.assertEqual(self.actions, ["field", "motor"])
        self.ticks(31, 720)
        self.assertEqual(self.guard.base["№29"], 460)
        self.assertIn(("i", "№29"), self.guard.latched)
        self.ticks(1, 460)
        self.assertFalse(self.guard.latched)

    def test_voltage_and_temperature_while_waiting(self):
        self.temps["№22"] = 80
        self.ticks(1, 85, [23], 6.2)
        self.assertEqual(set(self.guard.latched), {("v", "№29"), ("t", "№22")})

    def test_only_registered_fresh_rim_members_and_fresh_ina(self):
        boards = {str(n): dict(id=n, registered=True, tel_t=999) for n in (22, 23, 25, 26, 27, 28, 8, 10)}
        boards["29"] = dict(id=29, registered=True, tach_packet=dict(
            battery_at=999.8, count=45, battery=dict(i=460)))
        meter = dict(mac="29", id=29, v=8, age=.1, i_now=460, kind="bus", alive=True, label="№29")
        with patch.dict(monitor.agents, boards, clear=True), patch("monitor.time.time", return_value=1000), \
                patch.dict(monitor._replay, on=False), patch.object(monitor.batteries, "state",
                return_value={"list": [meter, dict(meter, id=13, label="coil", kind="coil")]}):
            rows = monitor._safety_currents()
            self.assertEqual(rows["№29"]["missing"], [])
            self.assertNotIn("rim_agent", rows["coil"])
            boards["22"]["tel_t"] = 995
            boards["23"]["registered"] = False
            boards["29"]["tach_packet"]["battery_at"] = 990
            rows = monitor._safety_currents()
            self.assertEqual(rows["№29"]["missing"], [22, 23])
            self.assertEqual(rows["№29"]["age"], 10)
            monitor._replay["on"] = True
            self.assertEqual(len(monitor._safety_currents()["№29"]["missing"]), 6)


if __name__ == "__main__":
    unittest.main()
