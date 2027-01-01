"""Archive, protocol and UI plan regression tests. No network."""
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import bmi_capture as cap
import tablet


class Pulse(unittest.TestCase):
    def test_plan(self):
        p=tablet.plan(dict(seconds=60,pulse={}))
        self.assertEqual(p['pulse'],dict(span=1,passes=16,unique=False,step=24))
        self.assertIsNone(tablet.plan(dict(seconds=60))['pulse'])
        for cfg in (dict(passes=0),dict(passes=21),dict(step=32),dict(span=4),dict(span=60),
                    dict(unique=1),dict(step=True),dict(unknown=1)):
            with self.assertRaises(ValueError):tablet.plan(dict(seconds=30,pulse=cfg))

    def test_archive(self):
        for unique in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                self.check_archive(tmp,unique)

    def check_archive(self,tmp,unique):
        plan=tablet.plan(dict(seconds=60,pulse=dict(unique=unique)))
        layout=plan['layouts']['1']
        ids=[a for a,c,p in layout[::4]]
        info=dict(layout=layout,source='direct',revision=123,pulse=plan['pulse'],gate='phase15')
        registry={str(i):dict(id=i) for i in ids}
        for slot,i in enumerate(ids):
            p=dict(type='bxyz',fw='bmi-cal-air5',mac=str(i),id=i,run=123,mixed=0)
            args=dict(range_g=2,lsb=16384,lost=0,bad=0,sources=[10,0,0])
            # One unfinished passage stays in the scientific archive, outside the burst.
            rows=[[100*c,1 if c<=4 else 2,min(c,4),3,3,1,9,0] for c in range(1,6)]
            cap.receive(tmp,dict(p,**args,first=0,last=0,rows=rows,pulse=[1,16,int(unique),24,0]),registry)
            trace=dict(p,first=cap.TRACE,last=0,trace=[[1000+slot,1300+slot%2,1 if unique else 48,16,16,0]])
            for _ in range(2):
                ack=cap.receive(tmp,trace,registry)
                self.assertEqual(ack,f'BCACK {i} 123 {cap.TRACE+2} 0'.encode())
            cap.receive(tmp,dict(p,**args,first=5,last=1,rows=[],pulse=[1,16,int(unique),24,1],
                                unlocked=[0]*4,clipped=[0]*4),registry)
        folder=Path(tmp)/'threshold-experiments'/'123'
        records=[dict(type='series',agents=ids,turns=68)]
        out=cap.export_capture(folder,info,records,autonomous=True)
        self.assertEqual(out['analysis']['selected'],60)
        report=out['pulse_report']
        self.assertEqual(report['complete'],1)
        self.assertEqual(report['entries'],1 if unique else 48)
        self.assertEqual(report['queued'],96)
        self.assertEqual(report['max_skew_ms'],1)
        self.assertEqual(report['delay_ms'],[295,295])
        self.assertEqual(len((folder/'pulse.csv').read_text().splitlines()),7)
        records.append(dict(type='turn',turn=1,local=[[3]*(1 if unique else 8)]*6))
        self.assertEqual(cap.export_capture(folder,info,records)['state'],'complete')
        records[1]['local'][0]=[5]
        self.assertEqual(cap.export_capture(folder,info,records)['state'],'partial')

    def test_bad_trace(self):
        bad=dict(type='bxyz',fw='bmi-cal-air5',id=22,run=1,mixed=0,first=0,last=0,trace=[[1]*6])
        for values in ({},dict(first=cap.TRACE,trace=[]),dict(first=cap.TRACE,trace=[[1]*5])):
            with self.assertRaises(ValueError):cap.validate(dict(bad,**values))

    def test_partial_radio_does_not_change_xyz(self):
        with tempfile.TemporaryDirectory() as tmp:
            ids=list(range(6))
            expected={(1,i):[3] for i in ids}
            trace={(1,i):[900,1200,6,16,16,0] for i in ids[:-1]}
            report=cap.pulse_report(Path(tmp),ids,dict(passes=16,unique=False),1,
                                    dict.fromkeys(ids,1),trace,expected)
            self.assertEqual(report['complete'],0)
            self.assertEqual(report['queued'],80)
            self.assertIsNone(report['max_skew_ms'])

    def test_detailed_masks(self):
        ids=[22,25,23,26,27,28]
        cfg=dict(passes=16,unique=False)
        trace={}
        for i,a in enumerate(ids):
            # Each agent has ten full passes, but the gaps rotate.
            rx=[65535]*6
            rx[(i+1)%6]=sum(1<<k for k in range(16) if (k+3*i)%16>=6)
            row=[100,390,6,16,10,0,*rx,65535,*([0]*6),0,63,63,63,1,0,0,0,0]
            cap.validate(dict(type='bxyz',fw='bmi-cal-air5',id=a,run=1,mixed=0,
                              first=cap.TRACE,last=0,trace=[row]))
            row[27]=63 ^ (1<<i)  # regular second DATA after assembly
            trace[1,a]=row
            trace[2,a]=[999,0,0,0,0,12,*([0]*14),1<<i,1<<i,0,0,0,0,0,0]
        trace[1,22][12]=65534
        trace[1,22][14]=1 | (1<<21)
        expected={(k,i):[3] for i in ids for k in (1,2)}
        with tempfile.TemporaryDirectory() as tmp:
            def make():
                return cap.pulse_report(Path(tmp),ids,cfg,2,dict.fromkeys(ids,2),trace,expected)['radio']
            d=make()
            self.assertEqual((d['cycles'],d['started'],d['skipped']),(2,1,1))
            self.assertEqual((d['joint_queue'],d['joint_tx'],d['joint_rx'],d['joint_full']),(16,15,0,0))
            self.assertEqual(d['received'][0],[0,10,16,16,16,16])
            self.assertEqual(d['joint_witnessed'],16)
            self.assertEqual(d['boards'][0]['witnessed'],16)
            self.assertEqual(d['boards'][0]['to_all'],10)
            trace[1,25][12]=0
            trace[1,25][18]=65535
            self.assertEqual(make()['boards'][1]['unknown_received'],16)
            self.assertEqual(d['failures']['expired'],1)
            self.assertIn('START',d['events'][0][1])
            self.assertNotIn('расхождение',d['events'][0][1])
            self.assertIn('CLOSED',d['events'][1][1])
            self.assertEqual(len((Path(tmp)/'pulse-radio.csv').read_text().splitlines()),13)
            for a in ids:
                trace[1,a][6:12]=[65535]*6
                trace[1,a][4]=16
            self.assertEqual(make()['joint_rx'],16)
            del trace[1,22]
            self.assertEqual(make()['incomplete'],1)
            trace[1,22]=[0,0,0,0,0,32]+[0]*22
            self.assertEqual(make()['incomplete'],1)

    def test_bad_radio_mask(self):
        row=[0]*28
        row[6]=1<<20
        with self.assertRaises(ValueError):
            cap.validate(dict(type='bxyz',fw='bmi-cal-air5',id=22,run=1,mixed=0,
                              first=cap.TRACE,last=0,trace=[row]))
