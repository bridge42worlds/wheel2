import unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))

from rim_series_speed import SeriesSpeed


class TestSeriesSpeed(unittest.TestCase):
    ids = [22, 23, 25, 26, 27, 28]

    def setUp(self):
        self.guard = SeriesSpeed(self.ids)

    def observe(self, stamp, **changes):
        rates = {str(i): 75.0 for i in self.ids}
        rates.update(changes)
        return self.guard.check(dict(rpm=75., peak_rpm=max(rates.values()), board_rpm=rates,
                                     aligned=dict(state="matched", rates=rates, end_us=stamp)))

    def test_isolated_peak_and_replayed_packet(self):
        self.assertTrue(self.observe(1, **{"26": 80.0}))
        self.assertIsNone(self.observe(1, **{"26": 80.0}))
        self.assertIsNone(self.observe(1000001))

    def test_persistent_single_board(self):
        self.observe(1, **{"26": 80.0})
        with self.assertRaisesRegex(ValueError, "confirmed"):
            self.observe(1000001, **{"26": 81.0})

    def test_three_boards(self):
        with self.assertRaisesRegex(ValueError, "confirmed"):
            self.observe(1, **{"22": 81, "25": 80, "26": 80})

    def test_single_extreme(self):
        with self.assertRaisesRegex(ValueError, "30%"):
            self.observe(1, **{"22": 97.5})
