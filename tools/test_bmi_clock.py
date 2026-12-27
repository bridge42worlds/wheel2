import sys,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import bmi_clock as clock

class TestClock(unittest.TestCase):
    def setUp(self):
        clock.active.clear()
        self.boards={}
        self.ctrl=dict(next_cid=10,desired={})
        for i in (22,23,24,25):
            c=dict(cid=i,role=0,mode=0,run=0)
            self.ctrl['desired'][str(i)]=c
            self.boards[str(i)]=dict(id=i,registered=True,values=c.copy(),tel_t=time.time(),
                fw='mpu24-net19' if i==24 else 'bmi-cal1',ip='local',p3={'done':2})
    def begin(self):
        return clock.start(self.boards,self.ctrl,[22,23,25],30,False)

    def test_clock_bridge(self):
        sent=[]
        self.addCleanup(clock.stop)
        def send(line,ip):
            sent.append((line,ip))
        self.boards.pop("24")
        mot = dict(ok=1,a=[0,0,0],b=[0,0,0])
        mt = dict(role=3,rcap=1,bwr=0,bclk=[0,0,0],mot=mot)
        self.boards["10"]=dict(id=10,fw="bmi-bridge3",registered=True,ip="local",
                               last=time.time(),mtel=mt)
        ids=[22,23,25]
        for failure in ("running","missing"):
            mot["a"]=[1,1,2] if failure=="running" else [0,0,0]
            mt["rcap"]=int(failure!="missing")
            with self.assertRaises(ValueError):
                clock.start(self.boards,self.ctrl,ids,30,False,10,send)
        self.assertEqual(sent,[])
        mt["rcap"]=1
        result=clock.start(self.boards,self.ctrl,ids,30,False,10,send)
        self.assertEqual(result["leader"],10)
        self.assertEqual(set(clock.active),set(map(str,ids)))
        self.assertFalse(any(cfg["vm"] for _,cfg,_ in clock.active.values()))
        vid=clock.group_id(ids)
        self.assertEqual(sent,[(f"BCLOCK {vid} 3 30","local")])
        self.assertFalse(clock.status(self.boards,self.ctrl)[0]["live"])
        mt["bclk"]=[vid,12,0]
        self.assertTrue(clock.status(self.boards,self.ctrl)[0]["live"])
        clock.stop()
        self.assertEqual(sent[-1],("BCLOCK stop","local"))
        self.assertNotIn("10",self.ctrl["desired"])
        self.assertFalse(clock.active)

    def test_clock_fixed_motor(self):
        self.addCleanup(clock.stop)
        self.boards.pop("24")
        sent=[]
        mt=dict(role=3,cid=4,run=0,rcap=1,bwr=0,mot=dict(ok=1,a=[0,0,0],b=[0,0,0]))
        self.boards["10"]=dict(id=10,fw="bmi-bridge2",registered=True,ip="local",
                               last=time.time(),mtel=mt)
        old=dict(cid=4,role=3,run=0)
        self.ctrl["desired"]["10"]=old.copy()
        ids=[22,23,25]
        clock.start(self.boards,self.ctrl,ids,30,False,10,lambda *args:sent.append(args))
        cfg=clock.selected("10",old)
        self.assertEqual((cfg["role"],cfg["run"],cfg["p3"],cfg["vm"],cfg["vl"]),(3,1,0,1,2))
        self.assertEqual(cfg["grp"],ids)
        mt.update(cid=cfg["cid"],run=1)
        self.assertTrue(next(r["live"] for r in clock.status(self.boards,self.ctrl) if r["leader"]))
        clock.stop()
        self.assertEqual(clock.selected("10",old),old)
        self.assertEqual(self.ctrl["desired"]["10"],old)
        self.assertEqual(sent,[])
    def test_timeout(self):
        self.begin()
        with self.assertRaises(ValueError): self.begin()
        for m,c in self.ctrl['desired'].items():
            new=clock.selected(m,c)
            self.assertEqual((new['vm'],new['role'],new['pc'],new['grp']),(int(m=='24'),0,1,[22,23,25]))
            self.assertEqual(c['run'],0)
        with patch.object(clock.time,'monotonic',return_value=time.monotonic()+31):
            self.assertFalse(clock.status(self.boards,self.ctrl))
    def test_busy(self):
        self.boards['24']['p3']['done']=1
        with self.assertRaises(ValueError):self.begin()
        self.assertFalse(clock.active)
    def test_override(self):
        self.begin()
        changed=dict(self.ctrl['desired']['25'],cid=33)
        self.assertIs(clock.selected('25',changed),changed)
    def test_role(self):
        self.boards['23']['values']['role']=3
        with self.assertRaises(ValueError):self.begin()
    def test_disconnected_and_return(self):
        self.begin()
        b=self.boards.pop("22")
        self.assertFalse(next(x for x in clock.status(self.boards,self.ctrl) if x['id']==22)['live'])
        self.boards["22"]=b
        with patch.object(clock.time,'monotonic',return_value=time.monotonic()+60):
            for m,c in self.ctrl['desired'].items():
                self.assertEqual(clock.selected(m,c),c)
        self.assertFalse(clock.active)

    def test_restart(self):
        import json,importlib
        original=json.loads(json.dumps(self.ctrl['desired']))
        self.begin()
        disk=json.loads(json.dumps(self.ctrl))
        importlib.reload(clock)
        self.assertFalse(clock.status(self.boards,disk))
        self.assertEqual(disk['desired'],original)
        self.assertEqual(disk['next_cid'],11)
        for m,c in disk['desired'].items():
            self.assertEqual(clock.selected(m,c),original[m])

    def test_temperature(self):
        self.assertEqual(clock.mpu_temperature(0x70,0),21)
        self.assertEqual(clock.mpu_temperature(0x68,-340),35.53)
        self.assertIsNone(clock.mpu_temperature(0xff,0))
        b=self.boards['24']
        b.update(fw='mpu24-net20',p3=dict(t=time.time(),done=2,
            mt=[13,1,5,222,1999,112,0,112,1,104,-340,112,0]))
        self.begin()
        self.assertEqual(clock.temperatures({'24':b})[0]['imu'],[21,None,35.53,21])
        b['p3']['mt'][4]=6000
        self.assertEqual(clock.temperatures({'24':b})[0]['imu'],[None]*4)

    def test_fast_beacons(self):
        self.boards["24"]["fw"]="mpu24-net21"
        self.begin()
        for m,b in self.boards.items():
            b["p3"]["t"]=time.time()
            b["values"]=dict(cid=10,run=1)
            b["vl"]=dict(t=time.time(),on=1,m=int(m=="24"),ms=30,syn=28)
        stats={b["id"]:b for b in clock.status(self.boards,self.ctrl)}
        self.assertEqual(stats[24]["beacons"],30)
        self.assertEqual(stats[23]["beacons"],28)
        self.assertEqual(stats[23]["group"],0)

    def test_six(self):
        import copy
        ids=[25,22,23,26,27,28]
        for i in ids:
            self.boards[str(i)]=dict(copy.deepcopy(self.boards['22']),id=i,fw='bmi-cal2')
            self.ctrl['desired'][str(i)]=self.ctrl['desired']['22'].copy()
        clock.start(self.boards,self.ctrl,ids,300,False)
        self.assertEqual(len(clock.status(self.boards,self.ctrl)),7)
        self.assertEqual(clock.selected('24',self.ctrl['desired']['24'])['grp'],ids)

if __name__=='__main__':unittest.main()
