"""Sensitivity of wheel 1 to fixed radial and tangential mounting errors.

Build tools/test_bmi_windows.cpp with -DBMI_AIR_REPLAY as build/bw_geometry.exe.
Run this file directly to include the firmware replay, without any hardware.
"""
import math
import subprocess
import unittest
from pathlib import Path

from bmi_geometry import G, band_deg, coverage_deg, estimate
from test_bmi_cal import bc, wheel


EXE = Path(__file__).resolve().parents[1] / "build/bw_geometry.exe"
R_MM = 163
RPM = 74


def fixture(radial, along_mm, reverse, eccentric=False):
    # Alternate tangential offsets to put the largest gaps at cell boundaries,
    # including 24 -> 1. Keep each module fixed on reversal.
    sign = -1 if reverse else 1
    boards = [22, 25, 23, 26, 27, 28][::sign]
    codes = [("4321" if a == 25 else "3412")[::sign] for a in boards]
    seq = [4*j+int(h)-1 for j, code in enumerate(codes) for h in code]
    delta = math.degrees(along_mm/R_MM)
    marks = [15*i+(-1)**i*delta for i in range(24)]
    radii_by_place = [R_MM*(1+(-1)**i*radial) for i in range(24)]
    if eccentric:
        # Translate the entire circular rim by e = radial * R, leaving the axle fixed.
        angles = list(map(math.radians, marks))
        points = [(math.cos(a)+radial, math.sin(a)) for a in angles]
        radii_by_place = [R_MM*math.hypot(x, y) for x, y in points]
        marks = [math.degrees(math.atan2(y, x)) % 360 for x, y in points]
    offsets, radii = [0.]*24, [0.]*24
    for hw, place in zip(seq, list(range(24))[::sign]):
        offsets[hw] = sign*(marks[place]-marks[0 if sign == 1 else -1]) % 360
        radii[hw] = radii_by_place[place]
    samples = wheel(boards, offsets=offsets, reverse=reverse, radii_mm=radii)
    session = bc.Session()
    session.start(boards, "to_supply" if reverse else "from_supply")
    for agent in boards:
        session.data[agent].extend(samples[agent])
        session.info[agent] = {"mac": str(agent)}
    return session.snapshot(fit=True, stop=True), seq, offsets, radii


class Geometry(unittest.TestCase):
    def test_band(self):
        self.assertAlmostEqual(band_deg(1, .05), 5.73, delta=.01)
        self.assertEqual(band_deg(1.02, .01), 0)
        self.assertAlmostEqual(band_deg(1, 2*math.sin(math.radians(15/4))), 15)
        self.assertAlmostEqual(coverage_deg([0, 359], [18, 18]), 19)
        self.assertAlmostEqual(coverage_deg(range(0, 360, 15), [18]*24), 360)

    def test_report(self):
        profile, *_ = fixture(0, 0, False)
        for sensor in profile["sensors"]:
            sensor["model"]["r_mm"] = R_MM
        rpm = math.sqrt(G*1000/R_MM)*30/math.pi
        ideal = estimate(profile, rpm)
        self.assertAlmostEqual(ideal["coverage"][.05], 38.20, delta=.01)
        self.assertAlmostEqual(ideal["coverage"][.1], 76.43, delta=.01)
        self.assertAlmostEqual(max(ideal["minima"]), 0.)
        profile["edges"][-1].update(step_deg=17.7, spread_deg=.1)
        self.assertEqual(estimate(profile, rpm)["seam"], (24, 1))
        profile["group"] = 0
        with self.assertRaises(ValueError):
            estimate(profile, rpm)

    def test_tight_seam(self):
        for reverse in (False, True):
            profile, *_ = fixture(.02, 4, reverse)
            self.assertEqual(profile["fitted"], 24)
            self.assertGreater(max(e["step_deg"] for e in profile["edges"]), 17.8)
            with self.assertRaisesRegex(ValueError, "стык"):
                bc.window_commands(profile, 42)

    def replay(self, radial, along_mm, reverse, eccentric=False):
        profile, seq, offsets, radii = fixture(radial, along_mm, reverse, eccentric)
        self.assertEqual(profile["fitted"], 24)
        cmds = bc.window_commands(profile, 42)
        payload = [" ".join(map(str, row)) for row in (offsets, radii)]
        payload.append(str(RPM))
        payload.extend(f"{cmd} {j} 240" for j, cmd in enumerate(cmds.values()))
        run = subprocess.run([str(EXE), "geometry"] + (["reverse"] if reverse else []),
                             input="\n".join(payload)+"\n", text=True, capture_output=True, timeout=90)
        self.assertEqual(run.returncode, 0, run.stderr[-500:])
        rows = [list(map(int, s.split())) for s in run.stdout.splitlines() if not s.startswith("B ")]
        self.assertEqual(len(rows), 241*24)
        self.assertTrue(all(valid and peak < 1020 for _, _, _, _, valid, peak in rows))
        centers = [abs(math.remainder((t+w/2)*RPM*6e-6-offsets[i], 360)) for i, _, t, w, _, _ in rows]
        ordered = sorted((t, t+w, seq.index(i)) for i, _, t, w, _, _ in rows)
        overlaps = []
        for (_, stop, a), (start, _, b) in zip(ordered, ordered[1:]):
            self.assertEqual(b, (a+1)%24)
            overlaps.append(stop-start)
        kind = "eccentric" if eccentric else "radial"
        print(f"{kind} ±{radial:.0%}, tangent ±{along_mm} mm, reverse={reverse}: "
              f"peak error {max(centers):.3f} deg, min overlap {min(overlaps)} us, "
              f"gaps {sum(v < 0 for v in overlaps)}/{len(overlaps)}")
        return max(centers), min(overlaps)

    @unittest.skipUnless(EXE.exists(), "compile bw_geometry.exe for firmware replay")
    def test_tracker(self):
        for radial, along_mm in [(0, 0), (.01, 0), (.02, 0), (.02, 3)]:
            for reverse in (False, True):
                with self.subTest(radial=radial, along_mm=along_mm, reverse=reverse):
                    error, overlap = self.replay(radial, along_mm, reverse)
                    self.assertLess(error, 1)
                    self.assertGreater(overlap, 0)

    @unittest.skipUnless(EXE.exists(), "compile bw_geometry.exe for firmware replay")
    def test_eccentric_wheel(self):
        for reverse in (False, True):
            for along_mm in (0, 3):
                with self.subTest(along_mm=along_mm, reverse=reverse):
                    error, overlap = self.replay(.02, along_mm, reverse, eccentric=True)
                    self.assertLess(error, 1)
                    if along_mm == 0:
                        self.assertGreater(overlap, 0)

    @unittest.skipUnless(EXE.exists(), "compile bw_geometry.exe for firmware replay")
    def test_small_margin(self):
        # A valid static profile does not ensure that adjacent gates overlap.
        # Count gaps without requiring any specific noise realization to cause a gap.
        for along_mm in (3.5, 3.84):
            for reverse in (False, True):
                error, _ = self.replay(.02, along_mm, reverse)
                self.assertLess(error, 1)


if __name__ == "__main__":
    unittest.main()
