"""Offline checks of the 24 sensor speed and mounting recommendation."""
import json
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
from bmi_advice import recommend
from bmi_layout import CHANNELS, wheel_layout


def profile(steps=None, spread=None, radii=None, reverse=False):
    steps = steps or [15.]*24
    spread = spread or [0.]*24
    radii = radii or [163.]*24
    direction = "to_supply" if reverse else "from_supply"
    layout = wheel_layout(direction)
    sensors, edges = [], []
    for i, (a, ch, place) in enumerate(layout):
        sensors.append(dict(agent=a, sensor=ch, channel=CHANNELS[ch-1], place=place,
                            state="fit", model=dict(r_mm=radii[place-1])))
        j = (place-2 if reverse else place-1) % 24
        s, u = steps[j], spread[j]
        state = "gap" if s >= 18 else "uncertain" if s+u >= 18 else "covered"
        edges.append({"from": [a, ch], "to": layout[(i+1) % 24][:2], "state": state,
                      "step_deg": s, "spread_deg": u})
    return dict(version=2, wheel=1, direction=direction, layout=layout, group=1, active=False,
                width_deg=18, fitted=24, positions=24, sensors=sensors, edges=edges)


class Advice(unittest.TestCase):
    def assert_plan(self, p, r):
        self.assertTrue(r["feasible"])
        sensors = {s["place"]: s for s in p["sensors"]}
        rotation = [0.]*24
        for move in r["moves"]:
            i, mm = move["place"], move["mm"]
            self.assertEqual(round(mm, 1), mm)
            self.assertNotEqual(mm, 0)
            self.assertEqual(rotation[i-1], 0.)
            self.assertEqual(move["channel"], sensors[i]["channel"])
            self.assertEqual(move["agent"], sensors[i]["agent"])
            rotation[i-1] = math.degrees(mm/sensors[i]["model"]["r_mm"])
        self.assertEqual(len(r["edges"]), 24)
        for i, e in enumerate(r["edges"]):
            j = (i+1) % 24
            self.assertEqual((e["a"], e["b"]), (i+1, j+1))
            step = e["step_deg"] + rotation[j] - rotation[i]
            self.assertAlmostEqual(e["after_deg"], step, delta=.000001)
            self.assertGreaterEqual(step, 12-1e-9)
            self.assertLessEqual(step+e["spread_deg"], 17+1e-9)

    def test_speed(self):
        ideal = recommend(profile())
        self.assertAlmostEqual(ideal["rpm"], 74.06924, places=4)
        self.assertEqual(ideal["moves"], [])
        self.assertAlmostEqual(ideal["worst_g"], 0.)
        self.assertTrue(ideal["ready"] and ideal["within_speed"])
        self.assertFalse(recommend(profile(radii=[450]*24))["within_speed"])
        radii = [150., 165., 174.] * 8
        r = recommend(profile(radii=radii))
        def errors(rpm):
            return [abs((rpm*math.pi/30)**2*mm/9806.65 - 1) for mm in radii]
        def rms(rpm):
            return math.sqrt(sum(x*x for x in errors(rpm))/24)
        self.assertAlmostEqual(r["rms_g"], rms(r["rpm"]))
        self.assertAlmostEqual(r["worst_g"], max(errors(r["rpm"])))
        for delta in (-.01, .01):
            self.assertLess(r["rms_g"], rms(r["rpm"]+delta))

    def test_seam_gap_both_directions(self):
        steps = [13, 13] + [15]*21 + [19]
        p = profile(steps)
        r = recommend(p)
        self.assertEqual(r, recommend(profile(steps, reverse=True)))
        self.assertEqual(r["edges"][-1]["status"], "gap")
        self.assertFalse(r["ready"])
        self.assertEqual([m["place"] for m in r["moves"]], [1, 24])
        self.assertLess(r["moves"][0]["mm"], 0)
        self.assertGreater(r["moves"][1]["mm"], 0)
        self.assertAlmostEqual(sum(abs(m["mm"]) for m in r["moves"]), 5.7)
        self.assert_plan(p, r)

    def test_boundary_and_poor_reserve(self):
        for step, spread, status, ready in (
                (12., 0., "ok", True), (11.99, 0., "blocked", False),
                (16.9, .1, "ok", True), (16.95, .1, "tight", True),
                (17.8, 0., "tight", True), (17.81, 0., "blocked", False),
                (17.7, .3, "blocked", False), (18., 0., "gap", False)):
            with self.subTest(step=step, spread=spread):
                p = profile([step]+[(360-step)/23]*23, [spread]+[0.]*23)
                r = recommend(p)
                self.assertEqual(r["edges"][0]["status"], status)
                self.assertEqual(r["ready"], ready)
                self.assertEqual(bool(r["moves"]), status != "ok")
                self.assert_plan(p, r)

    def test_impossible_reserve(self):
        for spread in ([2.1]*24, [5.1]+[0.]*23):
            r = recommend(profile(spread=spread))
            self.assertFalse(r["feasible"])
            self.assertEqual(r["moves"], [])
            self.assertTrue(all(e["after_deg"] is None for e in r["edges"]))

    def test_incomplete(self):
        for field, v in (("active", True), ("group", 0), ("positions", 23),
                         ("direction", "manual"), ("sensors", []), ("edges", [])):
            with self.assertRaises(ValueError):
                recommend(dict(profile(), **{field: v}))
        for p in (profile(steps=[16]*24), profile(radii=[math.nan]*24),
                  profile(spread=[-1]*24), profile(steps=[math.inf]*24)):
            with self.assertRaises(ValueError):
                recommend(p)
        p = profile()
        p["edges"][-1] = p["edges"][0]
        with self.assertRaises(ValueError):
            recommend(p)

    def test_joint_rounding(self):
        rng = random.Random(27)
        for _ in range(50):
            radii = [rng.uniform(159, 167) for _ in range(24)]
            shift = [rng.uniform(-3, 3) for _ in range(24)]
            steps = [15+shift[(i+1) % 24]-shift[i] for i in range(24)]
            spread = [rng.uniform(0, .35) for _ in range(24)]
            p = profile(steps, spread, radii)
            r = recommend(p)
            self.assertEqual(r, recommend(profile(steps, spread, radii, reverse=True)))
            self.assert_plan(p, r)
            json.dumps(r, allow_nan=False)

    def test_recalibrate_after_moving(self):
        # Apply the reported millimetres to the true simulated locations,
        # then refit a fresh calibration from independent synthetic XYZ.
        from test_bmi_geometry import fixture
        from test_bmi_cal import bc, wheel
        for reverse in (False, True):
            for eccentric in (False, True):
                p, seq, angles, radii = fixture(.02, 5, reverse, eccentric)
                r = recommend(p)
                self.assertFalse(r["ready"])
                self.assert_plan(p, r)
                moves = {m["place"]: m["mm"] for m in r["moves"]}
                for i, hw in enumerate(seq):
                    place = 24-i if reverse else i+1
                    delta = math.degrees(moves.get(place, 0)/radii[hw])
                    angles[hw] += -delta if reverse else delta
                boards = p["agents"]
                samples = wheel(boards, offsets=angles, reverse=reverse, radii_mm=radii)
                session = bc.Session()
                session.start(boards, p["direction"])
                for a in boards:
                    session.data[a].extend(samples[a])
                    session.info[a] = {"mac": str(a)}
                corrected = session.snapshot(fit=True, stop=True)
                self.assertEqual(len(bc.window_commands(corrected, 42)), 6)
                self.assertTrue(recommend(corrected)["ready"])


if __name__ == "__main__":
    unittest.main()
