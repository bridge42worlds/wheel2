"""Pure Python tests. No sockets, recordings or simulator required."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from prime_overlap import Tracker


def tables(*sizes):
    return [[2] * n for n in sizes]


class PrimeOverlap(unittest.TestCase):
    def test_sixway_matched_turns_and_break(self):
        t = Tracker()
        for i in range(1,6):
            self.assertIsNone(t.take(i,[[2]]*6)["six"])
        for i, prime in enumerate((3,5,7,11,13,17),7):
            r=t.take(i,[[prime,prime]]*6)
            if i<12:
                self.assertIsNone(r["six"])
        self.assertEqual(r["six"],dict(aligned=[1]*6, shifted=[0]*6))
        for i in range(13,19):
            r=t.take(i,[[11]]*6)
        self.assertEqual(r["six"],dict(aligned=[1]*6, shifted=[1]*6))

    def test_distinct_slots_and_pooled_pairs(self):
        rows = [[2, 3, 7], [2, 3, 5], [2, 3], [2, 11, 11], [2], [2, 5]]
        r = Tracker().take(1, rows)
        self.assertEqual((r["total"], r["unique"]), (14, 5))
        self.assertEqual((r["shared2"], r["shared3"], r["shared6"]), (3, 2, 1))
        self.assertEqual(r["peak_agents"], 6)
        # The sets have 13 entries, each used in 5 pairs. Shared 2 occurs
        # in 15 intersections, 3 in 3 intersections and 5 in one.
        self.assertAlmostEqual(r["overlap_pct"], 200 * 19 / 65)
        self.assertIsNone(r["lag_pct"])
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)

    def test_zeros_are_observations(self):
        t = Tracker()
        for turn in [1, 2]:
            r = t.take(turn, [[] for _ in range(6)])
            self.assertEqual(r["zero"], list(range(6)))
            self.assertEqual((r["total"], r["unique"], r["peak_agents"]), (0, 0, 0))
            self.assertIsNone(r["overlap_pct"])
            self.assertIsNone(r["lag_pct"])
        r = t.take(3, tables(0, 0, 0, 0, 6, 0))
        self.assertEqual((r["peak_agents"], r["shared2"]), (1, 0))
        self.assertEqual(r["overlap_pct"], 0)
        self.assertEqual(r["lag_pct"], 0)

    def test_lag_both_directions_and_no_self(self):
        t = Tracker()
        old = [[2, 3], [], [], [], [], [5]]
        t.take(10, old)
        old[0].clear()  # The caller may reuse its lists.
        r = t.take(11, [[2, 5], [2, 3, 5], [], [], [], [5]])
        self.assertAlmostEqual(r["lag_pct"], 200 * 4 / (5 * (3 + 6)))
        self.assertIsNone(t.take(13, tables(*([1] * 6)))["lag_pct"])
        r = t.take(14, tables(*([2] * 6)))
        self.assertEqual((r["lag_pct"], r["overlap_pct"]), (100, 100))

    def test_missing_or_repeated_input_does_not_advance(self):
        t = Tracker()
        t.take(8, tables(1, 0, 0, 0, 0, 0))
        for turn, rows in [(8, [[]] * 6), (7, [[]] * 6), (9, [[]] * 5),
                           (9, [[]] * 5 + [None]), (9, [[]] * 5 + [[None]])]:
            with self.assertRaises(ValueError):
                t.take(turn, rows)
        self.assertGreater(t.take(9, tables(0, 1, 0, 0, 0, 0))["lag_pct"], 0)

    def test_flags_use_previous_complete_turns_per_slot(self):
        t = Tracker()
        for i in range(16):
            r = t.take(2 * i, tables(100, 50, 20, 20, 0, 4))
            self.assertIsNone(r["low"])
            self.assertIsNone(r["high"])
        r = t.take(32, tables(89, 56, 18, 22, 1, 0))
        self.assertEqual(r["low"], [0, 5])
        self.assertEqual(r["high"], [1])
        self.assertEqual(r["zero"], [5])
        self.assertIsNone(r["lag_pct"])

    def test_mad_and_rolling_history(self):
        t = Tracker()
        for i in range(32):
            t.take(i, tables(*([90 if i % 2 else 110] * 6)))
        # Median 100, MAD 10. Exactly 6 MAD is within the limits.
        r = t.take(32, tables(40, 39, 160, 161, 100, 100))
        self.assertEqual((r["low"], r["high"]), ([1], [3]))
        for i in range(33, 65):
            t.take(i, tables(*([25] * 6)))
        r = t.take(65, tables(*([30] * 6)))
        self.assertEqual(r["high"], list(range(6)))
        self.assertEqual(r["low"], [])


if __name__ == "__main__":
    unittest.main()
