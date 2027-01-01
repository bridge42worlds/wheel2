"""Speed plausibility checks for the 75 rpm calibration sweep."""
import math
from bmi_layout import WHEEL1, WHEEL1_TACH


class SeriesSpeed:
    def __init__(self, agent_ids, ceiling_rpm=75):
        self.ids = set(map(str, agent_ids))
        self.ceiling = ceiling_rpm
        self.high_since = {}
        self.last_interval = None

    def check(self, report):
        aligned = report.get("aligned") or {}
        rates = {str(i): v for i,v in aligned.get("rates", {}).items()}
        stamp = aligned.get("end_us")
        missing = set(map(str,report.get("missing",[])))
        backed=self.ids==set(map(str,WHEEL1)) and report.get('verified_tach')==WHEEL1_TACH
        if (aligned.get("state") != "matched" or len(missing)>(3 if backed else 1) or rates.keys() != self.ids-missing
                or not missing.issubset(self.ids)
                or type(stamp) != int or any(not math.isfinite(v) for v in rates.values())):
            raise ValueError("incomplete synchronized speed readings")
        if report["rpm"] >= self.ceiling + 2.5:
            raise ValueError("wheel speed above sweep limit")
        if report["peak_rpm"] >= self.ceiling * 1.30:
            raise ValueError("single-board speed at least 30% above sweep limit")
        if stamp == self.last_interval:
            return
        if self.last_interval is not None and stamp < self.last_interval:
            raise ValueError("clock moved backwards")
        high = {i for i,v in rates.items() if v >= self.ceiling + 4}
        self.high_since = {i:self.high_since.get(i,stamp) for i in high}
        if len(high) >= 3 or any(stamp-first >= 1_000_000 for first in self.high_since.values()):
            raise ValueError(f"confirmed speed excess on boards {sorted(high)}")
        self.last_interval = stamp
        peaks = {i:v for i,v in report.get("board_rpm",{}).items() if v >= self.ceiling+4}
        if high or peaks:
            return dict(end_us=stamp, aligned={i:rates[i] for i in high}, recent=peaks)
