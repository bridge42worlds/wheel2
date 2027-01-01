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

    def test_startup_tach(self):
        import time
        for case in ('moving','zero','expired','wrong','stale','lost','repeat','overspeed'):
            with self.subTest(case=case):
                self.setUp()
                self.feed(0)
                self.m.set(dict(wheel="a",mode="rpm",rpm=50,_trial_tach=29))
                self.m.tick()
                fault,start=self.m.rim_guard
                self.m.rim_guard=(fault,start-(11 if case=='expired' else 5))
                row=dict(id=30 if case=='wrong' else 29,ready=True,gyro=0.14 if case=='zero' else 7.412,
                         at=time.time()-(3 if case=='stale' else 0))
                self.m.tach_fn=lambda:[row]
                self.feed(81 if case=='overspeed' else 0)
                if case=='lost':self.now+=10
                self.m.tick()
                if case in ('moving','repeat'):
                    self.assertEqual(self.m.st['a']['mode'],'rpm')
                    self.feed(0 if case=='repeat' else 10)
                    self.m.tick()
                    if case=='moving':
                        self.assertFalse(self.m.start_tach)
                        self.assertEqual(self.m.st['a']['mode'],'rpm')
                        continue
                self.stopped()

    def start_trial(self, agent=29):
        self.setUp()
        self.tach_rows=[]
        self.m.tach_fn=lambda:self.tach_rows
        self.trial_step(0, .14, start_agent=agent)

    def trial_step(self, t, gyro, rpm=0, start_agent=None, **changes):
        from unittest.mock import patch
        now=1000+t
        row=dict(id=29,ready=True,coil=False,errors=0,gyro=gyro,at=now-.1)
        row.update(changes)
        self.tach_rows[:]=[row]
        self.feed(rpm)
        with patch('time.time',return_value=now), patch('time.monotonic',return_value=now):
            if start_agent:
                self.m.set(dict(wheel='a',mode='rpm',rpm=68,_trial_tach=start_agent))
            self.m.tick()
        return self.m.rim_stop

    def test_ramp_delayed_motion(self):
        # K1 on 1 January. Rim had not yet responded at the 4 s check.
        self.start_trial()
        self.trial_step(3.01,.143)
        self.assertIsNone(self.trial_step(4.01,1.404))
        self.assertIsNone(self.trial_step(5.01,9.749,8.882))
        self.assertFalse(self.m.start_tach)
        self.assertEqual(self.trial_step(6.01,1.41),'stall')
        self.stopped()

    def test_stop_records_last_motion_context(self):
        seen=[]
        self.start_trial()
        self.m.on_trip=lambda source,message,**data:seen.append((source,data))
        self.assertEqual(self.trial_step(4.01,1.404,81),'overspeed')
        self.stopped()
        self.assertEqual(len(seen),1)
        source,data=seen[0]
        self.assertEqual((source,data['code'],data['requested']),('drive','overspeed',68))
        self.assertGreaterEqual(data['peak'],80)
        self.assertEqual(data['tachometers'][0]['id'],29)

    def test_ramp_only_one_extra_sample(self):
        for gyro,rpm,expected in [(9.749,0,None),(1.6,0,'stall'),(.14,0,'stall'),(.14,9,None)]:
            with self.subTest(gyro=gyro,rpm=rpm):
                self.start_trial()
                self.assertIsNone(self.trial_step(4.01,.14))
                self.assertIsNone(self.trial_step(5.01,1.404))
                self.assertTrue(self.m.start_tach['a'].extended)
                self.assertEqual(self.trial_step(6.01,gyro,rpm),expected)
                if expected:self.stopped()

    def test_ramp_requires_real_rise(self):
        for previous,gyro in [(.14,.14),(.14,.6),(1.4,1.4),(1.8,1.4),(4.,1.4)]:
            with self.subTest(previous=previous,gyro=gyro):
                self.start_trial()
                self.assertIsNone(self.trial_step(4.01,previous))
                self.assertEqual(self.trial_step(5.01,gyro),'stall')
                self.stopped()

    def test_ramp_no_relief_for_bad_feedback(self):
        for change in [dict(ready=False),dict(coil=True),dict(id=31),dict(errors=1),
                       dict(at=1002.91),dict(at=1002.8),dict(at=1005.)]:
            with self.subTest(change=change):
                self.start_trial()
                self.trial_step(3.01,.14)
                self.assertEqual(self.trial_step(4.01,1.404,**change),'stall')
                self.stopped()
        self.start_trial(31)
        self.assertEqual(self.trial_step(4.01,1.404,id=31),'stall')
        self.start_trial()
        self.assertEqual(self.trial_step(4.01,1.404,81),'overspeed')
        self.stopped()

    def test_ramp_never_reuses_previous_command(self):
        self.start_trial()
        self.assertIsNone(self.trial_step(4.01,.14))
        self.assertIsNone(self.trial_step(5.01,1.404))
        self.assertEqual(self.trial_step(5.31,1.404,at=1004.91),'stall')
        self.assertFalse(self.m.start_tach)
        self.stopped()

    def test_ramp_residuals(self):
        from unittest.mock import patch
        values=[[10,11,12,13,14,18,19,20,21,22] for _ in range(4)]
        def agrees(rows):
            with patch.object(bmi_rpm,'chord_rate',side_effect=sum(rows,[])):
                return bmi_rpm.ramp_agreement([list(range(13))]*4,2)
        self.assertTrue(agrees(values))
        self.assertFalse(agrees(values[:3]+[[x+4 for x in values[3]]]))
        self.assertFalse(agrees(values[:3]+[[13]*10]))

    def test_isolate_single_disagreement(self):
        def frame(n,broken=False):
            p=packet(14,n*1000000)
            p['fw']='bmi-cal-air5'
            p['bc'][3]=91
            if broken:
                raw=bytearray.fromhex(p['bc'][5])
                high=bytes.fromhex(packet(82,n*1000000)['bc'][5])
                for k in range(0,len(raw),4*FRAME.size):
                    raw[k:k+FRAME.size]=high[k:k+FRAME.size]
                p['bc'][5]=raw.hex()
            return p
        for n in range(1,4):
            for i in bmi_rpm.WHEEL1:self.rim.take(i,frame(n,i==28 and n==3),n)
        r=self.rim.read(3)
        self.assertEqual(r['count'],5)
        self.assertEqual(r['disagreeing'],[28])
        self.assertAlmostEqual(r['rpm'],14,places=1)
        self.assertGreater(r['peak_rpm'],80)
        self.assertEqual(r['fault'],0)
        for n in range(4,10):
            for i in bmi_rpm.WHEEL1:self.rim.take(i,frame(n,i==28),n)
            r=self.rim.read(n)
            self.assertEqual((r["count"],r["fault"]),(5,0))
            self.assertAlmostEqual(r["rpm"],14,places=1)
            self.assertGreater(r["peak_rpm"],80)
        for i in bmi_rpm.WHEEL1:self.rim.take(i,frame(10),10)
        r=self.rim.read(10)
        self.assertEqual((r["count"],r["fault"]),(6,0))
        self.assertAlmostEqual(r["rpm"],14,places=1)
        self.rim.take(28,frame(11,True),11)
        self.rim.take(27,frame(11,True),11)
        self.assertIsNone(self.rim.read(11)["rpm"])
        self.assertGreater(self.rim.fault,0)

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
