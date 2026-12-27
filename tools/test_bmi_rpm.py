"""No hardware. Test BMI calibration packets and the motor command sink."""
import math
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
import bmi_rpm
from bmi_cal import FRAME
from motors import Motors


def packet(rate, base=0, errors=0):
    data=bytearray()
    for j in range(18):
        angle=rate*j*math.pi/480
        for k in range(4):
            data.extend(FRAME.pack(round(j*62500/32),round(4096*math.cos(angle)+500),
                                   round(4096*math.sin(angle)),200*k))
    return dict(fw="bmi-cal2",bc=[15,errors,base,0,0,data.hex()])


class TestRim(unittest.TestCase):
    def setUp(self):
        self.rim=bmi_rpm.Rim()
        self.now=0
        self.lines=[]
        self.m=Motors(lambda:[("dummy","test",True)],lambda line,ip:self.lines.append(line),
                      lambda wheel:None,rim_fn=lambda:self.rim.read(self.now),log=lambda s:None)

    def feed(self,rpm):
        self.now+=1
        for i in bmi_rpm.WHEEL1:
            self.rim.take(i,packet(rpm,self.now*1000000),self.now)

    def spin(self):
        self.feed(0)
        self.m.set(dict(wheel="a",mode="rpm",rpm=14))
        self.m.tick()
        self.feed(13)
        self.m.tick()
        self.assertTrue(self.m.brief()["wheels"]["a"]["fb"])
        self.assertGreater(self.m.st["a"]["duty"],0)

    def stopped(self):
        self.assertIn("MOT a=0 b=0 ",self.lines[-1])
        self.assertEqual(self.m.st["a"]["mode"],"off")
        self.feed(13)
        self.m.tick()
        self.assertIn("MOT a=0 b=0 ",self.lines[-1])

    def test_speed(self):
        for rpm in (0,10,13,25,50,70,75):
            self.feed(rpm)
            self.assertAlmostEqual(self.rim.read(self.now)["rpm"],rpm,delta=.05)

    def test_one_unusable_chord_keeps_four_channels(self):
        q = [(j*62500,4096,0,0) for j in range(17)]
        damaged = q.copy()
        damaged[0] = (0,-4096,0,0)
        isolated = []
        rates = bmi_rpm.channel_rates([q,damaged,q,q],isolated)
        self.assertEqual(rates,[0.]*4)
        self.assertEqual(isolated,[dict(channel=2,first_us=0,last_us=187500)])
        with self.assertRaisesRegex(ValueError,"chord"):
            bmi_rpm.channel_rates([q,damaged,damaged,q])

    def test_common_clock(self):
        self.feed(0)
        self.assertEqual(self.rim.read(self.now)["aligned"]["state"],"need_sync")
        for n in (2,3,4):
            for j,i in enumerate(sorted(bmi_rpm.WHEEL1)):
                p=packet(13 if n<4 or j else 0, n*1000000+j*500000)
                p["bc"][3:5]=[91,-j*500000]
                self.rim.take(i,p,n+j*.1)
            report=self.rim.read(n+.6)
            self.assertEqual(report["aligned"]["state"],"matched")
            if n<4:
                self.assertLess(report["aligned"]["spread"],.05)
            else:
                self.assertGreater(report["aligned"]["spread"],10)
                self.assertEqual(report["reason"],"disagreement")
        p=packet(13,5000000)
        p["bc"][3]=92
        self.rim.take(22,p,5)
        self.assertEqual(self.rim.read(5)["aligned"]["state"],"need_sync")

    def test_skewed_start_and_clock_loss(self):
        # Different packet end times, identical physical motion. The first
        # samples of the new packet overlap two stationary samples.
        def send(i,epoch,motion):
            p=packet(0,epoch*1000000)
            p["bc"][3]=91
            data=bytearray()
            for j in range(18):
                angle=motion*max(0,j-1)*math.pi/480
                for k in range(4):
                    data.extend(FRAME.pack(round(j*62500/32),
                                           round(4096*math.cos(angle)+500),
                                           round(4096*math.sin(angle)),200*k))
            p["bc"][5]=data.hex()
            self.rim.take(i,p,epoch)
        self.now=1
        for i in bmi_rpm.WHEEL1:
            send(i,1,0)
        self.m.set(dict(wheel="a",mode="rpm",rpm=14))
        self.m.tick()
        self.now=2
        send(22,2,13)
        report=self.rim.read(self.now)
        self.assertGreater(report["raw_spread"],12)
        self.assertLess(report["spread"],.1)
        self.assertIsNone(report["reason"])
        self.m.tick()
        self.assertIsNotNone(self.m.rim_guard)
        self.rim.take(23,packet(0,2000000),2)
        self.m.tick()
        self.stopped()

    def test_peak_on_one_board(self):
        self.feed(0)
        self.m.set(dict(wheel="a",mode="rpm",rpm=14))
        self.m.tick()
        self.now+=1
        for i in bmi_rpm.WHEEL1:
            self.rim.take(i,packet(18 if i==22 else 16,2000000),self.now)
        self.m.tick()
        self.assertEqual(self.m.rim_stop,"overspeed")
        self.stopped()

    def test_rounded_overlap(self):
        for n in (1,2,3):
            for j,i in enumerate(sorted(bmi_rpm.WHEEL1)):
                p=packet(0, n*1000000 + j*125000 + 9*n)
                p["bc"][3]=91
                self.rim.take(i,p,n+j*.125)
        self.assertEqual(self.rim.read(3.9)["aligned"]["state"],"matched")
        self.assertEqual(len(self.rim.history[22]),50)

    def test_stale_and_duplicates(self):
        self.spin()
        self.rim.take(25,packet(13,2000000),self.now+2)
        self.now+=2.5
        self.m.tick()
        self.stopped()

    def test_missing_one(self):
        self.spin()
        self.rim.take(26,dict(fw="bmi-cal2"),self.now)
        self.m.tick()
        self.stopped()

    def test_overspeed(self):
        self.spin()
        self.feed(20)
        self.m.tick()
        self.stopped()

    def test_error_between_ticks(self):
        self.spin()
        self.rim.take(27,packet(13,3000000,1),3)
        self.m.tick()
        self.stopped()

    def test_wrong_source(self):
        self.spin()
        for i in bmi_rpm.WHEEL1:
            self.rim.take(i,dict(fw="other"),self.now)
        self.m.tick()
        self.stopped()

    def test_stall(self):
        self.spin()
        self.m.rim_guard=(0,-100)
        self.feed(0)
        self.m.tick()
        self.stopped()

    def test_other_mode(self):
        self.m.set(dict(wheel="b",mode="pwm",pwm=100))
        self.m.tick()
        self.assertIn("MOT a=0 b=100 ",self.lines[-1])

    def test_step_meter(self):
        meter = bmi_rpm.StepMeter()
        mot = {"ok":1, "a":[140,140,2]}
        for n in range(15):
            self.feed(11 if n<12 else 13)
            meter.observe(mot,False,self.rim,self.now)
            if n<14:
                self.assertFalse(meter.history)
        self.assertAlmostEqual(meter.history[0]["mean_rpm"],13,delta=.05)
        self.feed(13)
        meter.observe({"ok":1,"a":[160,140,1]},False,self.rim,self.now)
        self.assertEqual(meter.state,"ramping")
        self.feed(13)
        meter.observe({"ok":1,"b":[160,160,2]},True,self.rim,self.now)
        self.assertEqual(meter.state,"settling")
        self.assertFalse(meter.samples)
        self.assertEqual(meter.brief(self.now+3)["state"],"unavailable")
        self.assertEqual(self.lines,[])

    def test_step_meter_stale(self):
        meter = bmi_rpm.StepMeter()
        mot = {"ok":1, "a":[140,140,2]}
        for _ in range(13):
            self.feed(11)
            meter.observe(mot,False,self.rim,self.now)
        for dt in (1,2,3):
            meter.observe(mot,False,self.rim,self.now+dt)
        self.assertEqual(meter.state,"invalid")
        self.assertFalse(meter.history)


if __name__=="__main__":
    unittest.main()
