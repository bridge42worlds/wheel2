"""The second harness is optional. Only temporary maps are used here."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
import bmi_layout as layout


class TwoLayouts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"wheel2.json"
        override = patch.object(layout, "MAP_FILE_2", self.path)
        override.start()
        self.addCleanup(override.stop)
        self.ids = [61, 62, 63, 64, 65, 66]
        self.doc = {
            "direction": "from supply",
            "SA0": {"-": "0x68", "+": "0x69"},
            "cells": [dict(position_from_supply=i, confirmed_agent=a,
                           physical_channels=["B69", "B68", "A68", "A69"])
                      for i, a in enumerate(self.ids, 1)],
        }

    def write(self):
        self.path.write_text(json.dumps(self.doc), encoding="utf-8-sig")

    def assert_unmapped(self):
        maps = layout.available_layouts()
        self.assertEqual(maps["2"], {})
        self.assertEqual(maps["1"]["from_supply"], layout.wheel_layout("from_supply"))
        self.assertEqual(layout.wheel_id(layout.WHEEL1), 1)
        self.assertIsNone(layout.wheel_id(self.ids))
        with self.assertRaises(ValueError):
            layout.wheel_layout("from_supply", 2)
        with self.assertRaises(ValueError):
            layout.passage(self.ids, "from_supply")

    def test_optional_and_live_replacement(self):
        self.assert_unmapped()
        self.assertEqual(layout.passage(self.ids, "manual")[0], [61, 1, None])
        self.write()
        self.assertEqual(layout.wheel_id(self.ids), 2)
        self.doc["cells"][0]["confirmed_agent"] = 90
        self.write()
        self.assertIsNone(layout.wheel_id(self.ids))
        self.assertEqual(layout.wheel_id([90, *self.ids[1:]]), 2)
        self.path.write_text("{", encoding="utf8")
        self.assert_unmapped()

    def test_reverse_preserves_places(self):
        self.write()
        rows = layout.passage(self.ids, "from_supply")
        self.assertEqual([r[2] for r in rows], list(range(1, 25)))
        self.assertEqual([r[1] for r in rows[:4]], [4, 2, 1, 3])
        self.assertEqual(layout.available_layouts()["2"]["to_supply"], rows[::-1])
        self.assertEqual(layout.wheel_id(self.ids[::-1]), 2)
        self.assertEqual(layout.passage(self.ids[::-1], "to_supply"), rows[::-1])
        with self.assertRaises(ValueError):
            layout.passage(self.ids, "to_supply")
        self.assertIsNone(layout.wheel_id(self.ids[:5]))
        self.assertIsNone(layout.wheel_id([*self.ids[:5], 22]))
        with self.assertRaises(ValueError):
            layout.wheel_layout("from_supply", 3)

    def test_corrupt_second_map(self):
        cell = self.doc["cells"][0]
        for key, value in (("confirmed_agent", 22), ("confirmed_agent", 62),
                           ("confirmed_agent", True), ("confirmed_agent", 256),
                           ("position_from_supply", 6), ("physical_channels", ["A68"]*4)):
            with self.subTest(key=key, value=value), patch.dict(cell, {key: value}):
                self.write()
                self.assert_unmapped()
        self.doc["SA0"]["+"] = "0x68"
        self.write()
        self.assert_unmapped()

    def test_corrupt_first_map_isolated(self):
        self.write()
        with patch.object(layout, "MAP_FILE", self.path.parent/"absent.json"):
            self.assertEqual(layout.available_layouts()["1"], {})
            self.assertIsNone(layout.wheel_id(layout.WHEEL1))
            self.assertEqual(layout.wheel_id(self.ids), 2)


if __name__ == "__main__":
    unittest.main()
