"""Offline handover. No physical devices, sockets or server requests."""
import unittest
from unittest.mock import patch
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from motors import Motors
import tablet_run as runner
from test_tablet import IDS, frames


class Island(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id=i,coil=False,ready=True,gyro=68.1,period=68.) for i in (40,41)]
        self.report = dict(rpm=68.,peak_rpm=68.2,aligned=dict(group=91),fault=0)
        self.lines = []
        self.m = Motors(lambda:[("dummy","fake",True)],lambda line,ip:self.lines.append(line),
                        lambda w:None,rim_fn=lambda:self.report,rim2_fn=lambda:self.report,log=lambda s:None)
        self.m.tach_fn = lambda:self.rows
        for wheel in ('a','b'):
            self.m.set(dict(wheel=wheel,mode='rpm',rpm=68,dir=1))
        for _ in range(5):
            self.m.tick()

    def isolate(self):
        self.m.freeze(dict(a=40,b=41),315)
        self.report = dict(rpm=None,fault=999,reason="lost")

    def test_silent_rims(self):
        self.isolate()
        initial=self.lines[-1]
        for _ in range(300):
            self.m.tick()
            self.assertEqual(initial,self.lines[-1])
        self.assertIn('tach',self.m.rim_report)
        self.assertEqual(self.m.rim2_report['tach'],41)
        self.m.set(dict(stop=True))
        self.m.tick()
        self.assertIn('a=0 b=0',self.lines[-1])

    def test_lost_tach(self):
        self.isolate()
        self.rows.pop()
        self.m.tick()
        self.assertIn('a=0 b=0',self.lines[-1])

    def test_opposing_drives_keep_signed_pwm(self):
        self.m.set(dict(stop=True))
        self.m.tick()
        for wheel,d in [('a',1),('b',-1)]:
            self.m.set(dict(wheel=wheel,mode='rpm',rpm=68,dir=d,flip=0))
        for _ in range(5):self.m.tick()
        before=self.lines[-1]
        self.assertRegex(before,r'MOT a=[1-9]\d* b=-[1-9]\d* ')
        with self.assertRaises(ValueError):
            self.m.freeze(dict(a=40,b=41),75,dict(a=1,b=1))
        self.assertFalse(self.m.frozen)
        self.m.freeze(dict(a=40,b=41),75,dict(a=1,b=-1))
        self.report=dict(rpm=None,fault=999,reason='lost')
        for _ in range(10):
            self.m.tick()
            self.assertEqual(before,self.lines[-1])
        self.rows[1].update(gyro=80,period=80)
        self.m.tick()
        self.assertIn('a=0 b=0',self.lines[-1])

    def test_dont_freeze_during_direction_change(self):
        self.m.set(dict(wheel='b',dir=-1))
        with self.assertRaises(ValueError):self.isolate()
        self.assertFalse(self.m.frozen)
        self.m.set(dict(wheel='b',dir=1,flip=1))
        with self.assertRaises(ValueError):self.isolate()
        self.assertFalse(self.m.frozen)

    def test_timeout(self):
        self.isolate()
        self.m.freeze_until=0
        self.m.tick()
        self.assertIn('a=0 b=0',self.lines[-1])

    def test_overspeed(self):
        self.isolate()
        self.rows[0].update(gyro=80,period=80)
        self.m.tick()
        self.assertEqual(self.m.rim_stop,'overspeed')
        self.assertIn('a=0 b=0',self.lines[-1])

    def test_normal_link_loss(self):
        self.report = dict(rpm=None,fault=1,reason='lost')
        self.m.tick()
        self.assertIn('a=0 b=0',self.lines[-1])

    def test_missing_ack(self):
        with self.assertRaisesRegex(RuntimeError,"подтверждения"):
            self.simulate(skip=True)

    def test_lost_controller(self):
        with self.assertRaisesRegex(RuntimeError,"№10"):
            self.simulate(lose=True)

    def test_full_interval(self):
        self.simulate()

    def simulate(self,skip=False,lose=False):
        job=runner.Trial.__new__(runner.Trial)
        job.path=Path('offline.plan')
        job.notes=[]
        job.wheels=[1,2]
        job.allids=IDS
        job.ids={1:IDS[:6],2:IDS[6:]}
        job.config=dict(seconds=300,timing='independent',source='direct',tach={'1':40,'2':41})
        job.group=91
        job.isolated={}
        job.check_cancel=lambda:None
        job.progress=lambda *a,**k:None
        now=[1000.]
        def tick(seconds):
            now[0]+=seconds
            self.m.tick()
        job.autonomous=True
        job.field=False
        job.targets={1:68,2:68}
        fleet=[dict(id=i,values={},ip=str(i),age=0,p3=dict(frames(i,10),t=1000)) for i in IDS]
        def send(ip,line):
            self.assertTrue(line.startswith('BCISO '))
            if skip and ip==str(IDS[0]):return
            next(v for v in fleet if v['ip']==ip)['values']['iso']=int(line.split()[2])
        job.send=send
        def api(name,body=None):
            if name=='tablet-freeze':
                self.isolate()
                self.m.tick()
                return {}
            if name=="motors":
                ten=dict(id=10,alive=not lose or now[0]<1020,age=0,temp=45,
                         bridge=dict(bwr=0,bwr2=0),mot=dict(ok=True,wdf=False))
                return dict(self.m.brief(),agents=[ten])
            self.assertEqual(name,'state')
            return {'agents':fleet if now[0]<1008 else []}
        with patch.object(runner,'api',api),patch.object(runner.time,'time',lambda:now[0]),patch.object(runner.time,'sleep',tick):
            job.island_run({1:68,2:68})
        self.assertEqual(len(job.isolated),12)
        self.assertGreater(now[0],1310)
