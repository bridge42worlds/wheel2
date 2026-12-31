"""Two real calibration profiles, fake peer registry and a recording sender."""
import json
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from test_bmi_recommendations import bc, bmi_layout, capture, second_map
import bmi_clock
import station


def mpu_capture():
    """Replay a full reverse wheel through the wire decoder, not just the fitter."""
    source = capture(2, 170, reverse=True)
    s = bc.Session()
    s.start(source.ids, source.direction, 2)
    for agent in s.ids:
        samples = list(source.data[agent])
        for first in range(0, len(samples), 16):
            rows = samples[first:first+16]
            points, group, offset = rows[0]
            base = points[0][0]
            packed = b"".join(bc.FRAME.pack(round((t-base)/32), x, y, z)
                              for row, _, _ in rows for t, x, y, z in row)
            packet = dict(ms=base//1000, fw="mpu-cal1", bc=[15, 0, base, group, offset, packed.hex()])
            s.take(agent, str(agent), packet, first/16)
    s.snapshot(stop=True)
    return s


class DualDispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        path = cls.root / "marking-wheel2.json"
        cls.map_path = path
        path.write_text(json.dumps(second_map()), encoding="utf8")
        mapping = patch.object(bmi_layout, "MAP_FILE_2", path)
        mapping.start()
        cls.addClassCleanup(mapping.stop)
        cls.directions = ["from_supply", "to_supply"]
        cls.profiles = [capture(1, 163).save(cls.root),
                        capture(2, 170, reverse=True).save(cls.root)]
        cls.mixed = [cls.profiles[0], mpu_capture().save(cls.root)]
        cls.ids = [a for wheel, direction in enumerate(cls.directions, 1)
                   for a, _, _ in bmi_layout.wheel_layout(direction, wheel)[::4]]

    def setUp(self):
        now = time.time()
        self.registry = {
            str(a): dict(id=a, registered=True, fw="bmi-dual2",
                         ip=f"192.0.2.{a}", last=now,
                         p3=dict(t=now, bw=dict(rev=0, now_v=2, dual={})))
            for a in self.ids
        }
        self.sent = []

    def dispatch(self, **kwargs):
        profiles = kwargs.pop("profiles", self.profiles)
        registry = kwargs.pop("registry", self.registry)
        kwargs.setdefault("directions", self.directions)
        return bc.dispatch_dual(self.root, profiles, registry,
                                lambda cmd, ip: self.sent.append((cmd, ip)), **kwargs)

    def reject(self, **kwargs):
        self.sent.clear()
        with self.assertRaises(ValueError):
            self.dispatch(**kwargs)
        self.assertEqual(self.sent, [], "Invalid group must not arm even the first wheel")

    def set_mpu(self):
        for i in self.ids[6:]:
            self.registry[str(i)]["fw"] = "mpu-dual2"

    def test_mixed_wheels_for_1_and_10(self):
        self.set_mpu()
        for batch in (1, 10):
            self.sent.clear()
            result = self.dispatch(profiles=self.mixed, batch=batch)
            self.assertEqual(result["sent"], self.ids)
            unique = set(self.sent)
            self.assertEqual(len(unique), 12)
            self.assertEqual({int(c.split()[-3]) for c, _ in unique}, set(range(12)))
            self.assertTrue(all(c.startswith(f'BD2 {ip.split(".")[-1]} {result["revision"]} ')
                                and c.endswith(f" {batch} 240") for c, ip in unique))
        status = bc.windows(self.root, self.registry)
        self.assertEqual(status["profile_models"][self.mixed[1]], "MPU6500")
        self.assertEqual(status["profile_models"][self.profiles[1]], "BMI160")
        self.assertEqual(status["wheel_models"], {"1": "BMI160", "2": "MPU6500"})
        self.assertTrue(status["advice"][self.mixed[1]]["ready"])
        self.assertEqual([a["sensor_model"] for a in status["boards"]], ["BMI160"]*6+["MPU6500"]*6)
        view = station.snapshot(self.root, self.registry, [], time.time())
        self.assertEqual(view["wheel_models"], status["wheel_models"])
        self.assertTrue(all(i["bw"] for i in view["agents2"]))
        self.assertEqual(view["recommendations"]["2"]["sensor_model"], "MPU6500")

    def test_paired_mpu_works_on_tablet_but_not_overlapping_8khz_fifo(self):
        import tablet
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"paired.json"
            doc=second_map()
            doc["cells"][1]["physical_channels"]=["A69","A68","B69","B68"]
            path.write_text(json.dumps(doc),encoding="utf8")
            with patch.object(bmi_layout,"MAP_FILE_2",path):
                self.set_mpu()
                name=mpu_capture().save(self.root)
                with self.assertRaisesRegex(ValueError,"mpu-dual2"):
                    self.dispatch(profiles=[self.profiles[0],name])
                self.assertEqual(self.sent,[])
                doc["sensor_model"]="MPU6500"
                path.write_text(json.dumps(doc),encoding="utf8")
                p=tablet.plan(dict(wheels=[1,2],seconds=60,autonomous=True,tach={"1":29,"2":30}))
                self.assertEqual([ch for a,ch,_ in p["layouts"]["2"] if a==62],[3,1,4,2])

    def test_mismatch_never_arms_first_wheel(self):
        self.reject(profiles=self.mixed)
        self.set_mpu()
        self.reject()  # BMI profile on all MPU boards
        self.registry[str(self.ids[-1])]["fw"] = "bmi-dual2"
        self.reject(profiles=self.mixed)
        self.assertEqual(bc.windows(self.root, self.registry)["wheel_models"]["2"], "mixed")
        self.set_mpu()
        self.registry[str(self.ids[0])]["fw"] = "mpu-dual2"
        self.reject(profiles=self.mixed)
        for peer in self.registry.values():
            peer["fw"] = "bmi-win2"
        with self.assertRaisesRegex(ValueError, "MPU6500"):
            bc.dispatch(self.root, self.mixed[1], self.registry, self.fail)

    def test_model_lock_in_clock_session_and_telemetry(self):
        bm, mp = self.ids[6:8]
        boards, control = {}, dict(next_cid=1, desired={})
        for i in [bm, mp, 24]:
            cfg = dict(cid=1, role=0, run=0, mode=0)
            control["desired"][str(i)] = cfg
            boards[str(i)] = dict(id=i, registered=True, values=cfg.copy(), last=time.time(),
                                  tel_t=time.time(), ip="local", fw="mpu24-net21" if i==24 else "mpu-cal1",
                                  p3=dict(t=time.time(), done=2, bt=[123]*4, bc=[15, 0, 10, 0, 0, "00"*32]))
        with patch.object(bmi_clock, "active", {}):
            boards[str(bm)]["fw"] = "bmi-cal2"
            with self.assertRaises(ValueError):
                bmi_clock.start(boards, control, [bm, mp], 30, False)
            self.assertFalse(bmi_clock.active)
            boards[str(bm)]["fw"] = "mpu-cal1"
            bmi_clock.start(boards, control, [bm, mp], 30, False)
            self.assertEqual(len(bmi_clock.active), 3)
            self.assertTrue(all(a["imu"] == [None]*4 for a in bmi_clock.temperatures(boards)))
        view = station.snapshot(self.root, boards, [], time.time())
        self.assertEqual(sum(a["bc"] is not None for a in view["agents2"]), 2)
        s = bc.Session()
        s.start([mp, bm])
        pkt = dict(ms=50, fw="mpu-cal1", bc=boards[str(mp)]["p3"]["bc"])
        s.take(mp, str(mp), pkt, 10)
        self.assertEqual(s.snapshot()["sensor_model"], "MPU6500")
        with self.assertRaises(ValueError):
            s.take(bm, str(bm), dict(pkt, fw="bmi-cal2"), 10)
        self.assertFalse(s.snapshot()["active"])
        self.assertIn("model_error", s.snapshot())
        self.assertIn("model_error", s.snapshot(fit=True))
        with self.assertRaises(ValueError):
            s.save(self.root)
        s.start(self.ids[:6], "from_supply", 1)
        with self.assertRaises(ValueError):
            s.take(self.ids[0], "bad", pkt, 12)

    def test_pinned_map_and_legacy_metadata(self):
        doc = second_map()
        self.addCleanup(self.map_path.write_text, json.dumps(doc), encoding="utf8")
        self.set_mpu()
        self.assertTrue(bc.windows(self.root, self.registry)["advice"][self.mixed[1]]["ready"])
        doc["sensor_model"] = "BMI160"
        self.map_path.write_text(json.dumps(doc), encoding="utf8")
        self.assertIn("error", bc.windows(self.root, self.registry)["advice"][self.mixed[1]])
        self.reject(profiles=self.mixed)
        doc["cells"][3]["sensor_model"] = "MPU6500"
        self.map_path.write_text(json.dumps(doc), encoding="utf8")
        self.reject(profiles=self.mixed)
        # Stopping never depends on matching firmware, a map, or a profile.
        self.dispatch(profiles=[], stop=True)
        self.assertEqual(len(set(self.sent)), 12)
        self.assertEqual(bc.profile_model({}), "BMI160")
        for profile in (dict(sensor_model="MPU6050"),
                        dict(sensor_model="BMI160", info={"1": dict(fw="mpu-cal1")}),
                        dict(info={"1": dict(sensor_model="MPU6500")})):
            with self.assertRaises(ValueError):
                bc.profile_model(profile)

    def test_same_session_distinct_slots_and_unchanged_coefficients(self):
        for batch in (1, 10):
            with self.subTest(batch=batch):
                self.sent.clear()
                response = self.dispatch(turns=240, batch=batch)
                sessions = {int(cmd.split()[2]) for cmd, _ in self.sent}
                self.assertEqual(len(sessions), 1)
                session, = sessions
                self.assertTrue(0 < session < 2**31)
                self.assertEqual(response["revision"], session)
                self.assertEqual(response["sent"], self.ids)
                expected = set()
                for wheel, name in enumerate(self.profiles, 1):
                    commands = bc.load_windows(self.root, name, session, wheel=wheel,
                                               direction=self.directions[wheel-1])
                    for slot, (mac, agent, cmd) in enumerate(commands, (wheel-1)*6):
                        self.assertEqual(agent, self.ids[slot])
                        line = cmd.replace("BW2 ", "BD2 ", 1) + f" {slot} {batch} 240"
                        expected.add((line, self.registry[mac]["ip"]))
                self.assertEqual(len(expected), 12)
                # Repeated arming packets must be identical, including the session.
                self.assertEqual(set(self.sent), expected)

    def test_invalid_pair_or_batch_before_any_send(self):
        for settings in (
                dict(profiles=self.profiles[:1]), dict(profiles=self.profiles[::-1]),
                dict(profiles=self.profiles[:1]*2), dict(profiles=[self.profiles[0], "999.json"]),
                dict(directions=["from_supply"]*2), dict(directions=["from_supply"]),
                dict(batch=True), dict(batch=2), dict(batch="10"),
                dict(turns=0), dict(turns=True), dict(turns=2.5), dict(turns=3001),
                dict(turns=9, batch=10)):
            with self.subTest(settings=settings):
                self.reject(**settings)

    def test_invalid_last_peer_never_arms_eleven_others(self):
        last = str(self.ids[-1])
        peer = self.registry[last]
        first = self.registry[str(self.ids[0])]
        for change in (
                dict(id=first["id"]), dict(ip=first["ip"]), dict(ip=""),
                dict(registered=False), dict(fw="bmi-air4"), dict(fw="bmi-dual1"), dict(last=0),
                dict(p3={}), dict(p3={**peer["p3"], "t": 0}),
                dict(p3={**peer["p3"], "fw": "mpu-dual2"}),
                dict(p3=dict(t=time.time(), bw=dict(rev=0, now_v=1, dual={}))),
                dict(p3=dict(t=time.time(), bw=dict(rev=0, now_v=2))),
                dict(p3=dict(t=time.time(), bw=dict(rev=41, now_v=2, armed=241,
                                                    target=240, dual=dict(done=0))))):
            with self.subTest(change=change):
                registry = deepcopy(self.registry)
                registry[last].update(change)
                self.reject(registry=registry)
        del self.registry[last]
        self.reject()

    def test_stop_needs_neither_profile_nor_clock_lock(self):
        self.registry[str(self.ids[-1])]["ip"] = None
        self.registry[str(self.ids[0])].pop("p3")
        self.registry[str(self.ids[1])]["last"] = 0
        self.registry["motor"] = dict(id=10, ip="192.0.2.10", last=time.time(),
                                      registered=True, fw="motor")
        response = self.dispatch(profiles=[], directions=None, stop=True)
        self.assertEqual(response["offline"], self.ids[-1:])
        self.assertEqual(set(self.sent), {(f"BW1 {a} 0", f"192.0.2.{a}") for a in self.ids[:-1]})

    def test_capturing_through_last_barrier(self):
        now = time.time()
        for armed in (0, 240, 241):
            with self.subTest(armed=armed):
                bw = dict(rev=37, armed=armed, target=240, dual=dict(done=0))
                self.assertTrue(bc.capturing(dict(t=now, bw=bw), now))
                self.assertFalse(bc.capturing(dict(t=now-6, bw=bw), now))
                self.assertFalse(bc.capturing(dict(t=now, bw={**bw, "fault": 8}), now))
                bw["dual"]["done"] = 1
                self.assertFalse(bc.capturing(dict(t=now, bw=bw), now))


if __name__ == "__main__":
    unittest.main()
