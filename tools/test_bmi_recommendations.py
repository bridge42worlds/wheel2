"""Integration checks from virtual XYZ to saved per-wheel advice and station."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_bmi_cal import bc, wheel
import bmi_layout
import station


def second_map():
    return {"direction": "from supply", "SA0": {"-": "0x68", "+": "0x69"},
            "cells": [dict(position_from_supply=i, confirmed_agent=60+i,
                           physical_channels=["B68","A69","B69","A68"]) for i in range(1, 7)]}


def capture(number, radius, *, reverse=False, gap=False):
    direction = "to_supply" if reverse else "from_supply"
    layout = bmi_layout.wheel_layout(direction, number)
    ids = [a for a, _, _ in layout[::4]]
    angles = [0.]*24
    for i, (agent, ch, place) in enumerate(layout):
        shift = {1: 2, 24: -2}.get(place, 0) if gap else 0
        angles[4*ids.index(agent)+ch-1] = 15*i + (-shift if reverse else shift)
    rows = wheel(ids, offsets=angles, reverse=reverse, radii_mm=[radius]*24)
    s = bc.Session()
    s.start(ids, direction, number)
    for agent in ids:
        s.data[agent].extend(rows[agent])
        s.info[agent] = {"mac": str(agent)}
    s.snapshot(stop=True)
    return s


class Recommendations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/"marking-wheel2.json"
        self.path.write_text(json.dumps(second_map()))
        hook = patch.object(bmi_layout, "MAP_FILE_2", self.path)
        hook.start()
        self.addCleanup(hook.stop)

    def test_separate_targets_and_layout_changes(self):
        one = capture(1, 163)
        two = capture(2, 180, reverse=True)
        a, b = one.save(self.root), two.save(self.root)
        results = bc.windows(self.root, {})
        self.assertEqual(results["profile_wheels"], {a: 1, b: 2})
        overview = station.snapshot(self.root, {}, [], 0)
        self.assertEqual(overview["profiles"], {a:"from_supply"})
        self.assertEqual([x["agent"] for x in overview["agents2"]], list(range(61,67)))
        for name, num, radius in [(a,1,163), (b,2,180)]:
            report = results["advice"][name]
            self.assertTrue(report["ready"])
            self.assertEqual(len(report["edges"]), 24)
            self.assertAlmostEqual(report["rpm"], 30/math.pi*math.sqrt(9806.65/radius), delta=.4)
            self.assertEqual(overview["recommendations"][str(num)]["rpm"], report["rpm"])
            self.assertEqual(len(bc.load_windows(self.root, name, 42, wheel=num)), 6)
            with self.assertRaises(ValueError):
                bc.load_windows(self.root, name, 42, wheel=3-num)
        with self.assertRaises(ValueError):
            bc.Session().start(one.ids, "from_supply", 2)
        with self.assertRaises(ValueError):
            bc.Session().start(two.ids, "manual")
        with self.assertRaises(ValueError):
            station.validate([dict(kind="single", agent=61, names=["Центр"])])
        self.path.unlink()
        self.assertIn("error", bc.windows(self.root, {})["advice"][b])
        self.assertNotIn("2", station.snapshot(self.root, {}, [], 0)["recommendations"])
        with self.assertRaises(ValueError):
            bc.load_windows(self.root, b, 42)

    def test_bad_seam_saved_but_not_armed(self):
        old = capture(1, 163).save(self.root)
        s = capture(1, 165, reverse=True, gap=True)
        live = s.snapshot(fit=True)["advice"]
        self.assertFalse(live["ready"])
        self.assertEqual(live["edges"][-1]["status"], "gap")
        self.assertEqual([m["place"] for m in live["moves"]], [1,24])
        name = s.save(self.root)
        profile = self.root/"bmi-cal"/name
        data = json.loads(profile.read_text())
        data["advice"] = {"ready": True, "rpm": 123}
        profile.write_text(json.dumps(data))
        self.assertEqual(bc.windows(self.root, {})["advice"][name], live)
        overview = station.snapshot(self.root, {}, [], 0)
        self.assertEqual(overview["recommendations"]["1"]["gaps"], 1)
        self.assertEqual(overview["recommendations"]["1"]["profile"], name)
        self.assertEqual(list(overview["profiles"]), [old])
        sent = []
        with self.assertRaisesRegex(ValueError, "стык"):
            bc.dispatch(self.root, name, {}, lambda *x: sent.append(x))
        self.assertEqual(sent, [])
        self.assertEqual(len(bc.load_windows(self.root, name, 42, stop=True)), 6)

    def test_paired_and_alternating_cells_in_one_profile(self):
        doc = second_map()
        doc["cells"][2]["physical_channels"] = ["A68","A69","B68","B69"]
        self.path.write_text(json.dumps(doc))
        for reverse in (False,True):
            name = capture(2, 170, reverse=reverse).save(self.root)
            result = bc.windows(self.root, {})["advice"][name]
            self.assertTrue(result["ready"])
            codes={a:cmd.split()[3] for mac,a,cmd in bc.load_windows(self.root,name,42)}
            self.assertEqual(codes[63],"4231" if reverse else "1324")
            self.assertEqual(codes[62],"1432" if reverse else "2341")
        self.path.write_text(json.dumps(second_map()))
        with self.assertRaises(ValueError):bc.load_windows(self.root,name,42)


if __name__ == "__main__":
    unittest.main()
