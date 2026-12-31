import csv
import sys
import tempfile
import unittest
import json
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from bmi_capture import classify, receive, export_capture, validate, PRIMES
from bmi_layout import december_layout, wheel_layout


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root/'threshold-experiments'/'123'
        self.layout = wheel_layout('from_supply')
        self.ids = list(dict.fromkeys(a for a,c,pos in self.layout))
        self.place_22_a68 = next(pos for a,ch,pos in self.layout if (a,ch)==(22,1))
        self.packet = dict(type='bxyz',fw='bmi-cal-air2',id=22,mac='ab',range_g=2,
                           lsb=16384,run=123,first=0,last=1,lost=0,bad=0,mixed=0,
                           sources=[1,1,1],clipped=[0]*4,
                           rows=[[10,1,1,-487,65,-270,385],[42,1,1,0,-1,1,0]])

    def test_limit(self):
        self.assertEqual(classify([-2,0,1]),(5,[('X','direct',2),('X','plus',3)]))
        for n in range(-2457,2458):
            mask,values=classify([n,0,0])
            self.assertEqual([v for _,s,v in values if s=='direct'],[abs(n)] if abs(n) in PRIMES else [])
        for n in [2457,2458]:
            self.packet['rows']=[[0,1,1,n,0,0,classify([n,0,0])[0]]]
            if n==2457:validate(self.packet)
            else:self.assertRaises(ValueError,validate,self.packet)

    def compare(self,mixed,drop=False):
        for a in self.ids:
            p=dict(self.packet,id=a,mixed=int(mixed))
            if drop and a==27:p.update(first=1,lost=1)
            for _ in range(2):
                self.assertEqual(receive(self.root,p,{'ab':{'id':a}}),
                                 f"BCACK {a} 123 {p['first']+3} 1".encode())
        lists=[[487,269,271] if mixed else [487] for a in self.ids]
        if drop:lists[0]=None
        result=export_capture(self.folder,dict(source='mixed' if mixed else 'direct',
                              layout=self.layout,revision=123),
                              [dict(type='series',agents=self.ids,turns=1),
                               dict(type='turn',turn=1,local=lists)])
        self.assertEqual(result['state'],'partial' if drop else 'complete')
        self.assertEqual(result['totals'],dict(rows=12,direct=6,minus=6,plus=6))
        with (self.folder/'signed-xyz.csv').open(encoding='utf-8-sig') as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),12)
        self.assertEqual({int(r['place']) for r in rows if r['X']=='-487'},
                         {pos for _,ch,pos in self.layout if ch==1})
        with (self.folder/'prime-sources.csv').open(encoding='utf-8-sig') as f:
            self.assertEqual(sum(int(r['selected']) for r in csv.DictReader(f)),18 if mixed else 6)

    def test_direct(self):self.compare(False)

    def test_capture_uses_recorded_layout_after_rewiring(self):
        # Same signed readings, different physical slots before and after moving a pair.
        old = december_layout()
        new = [row.copy() for row in old]
        new[1][1], new[2][1] = new[2][1], new[1][1]
        for layout, expected in ((old, 3), (new, 2), (old, 3)):
            with self.subTest(place=expected):
                self.layout = layout
                self.compare(False)
                with (self.folder/'signed-xyz.csv').open(encoding='utf-8-sig') as f:
                    rows = list(csv.DictReader(f))
                self.assertEqual({int(r['place']) for r in rows
                                  if r['agent']=='22' and r['channel']=='1'}, {expected})

    def test_phase_sector_and_shadow(self):
        def sample(x,angle):
            return [99,1,1,x,0,0,classify((x,0,0))[0],angle]
        p=dict(self.packet,fw="bmi-cal-air4",unlocked=[0]*4,sources=[1,0,0],
               rows=[sample(-3001,-750),sample(13,750),sample(17,840)])
        validate(p)
        for value in (sample(-3001,750),sample(32768,1),sample(11,-18100)):
            with self.assertRaises(ValueError):validate(dict(p,rows=[value]))
        receive(self.root,p,{'ab':{'id':22}})
        info=dict(source='direct',gate='phase15',layout=self.layout,revision=123)
        result=export_capture(self.folder,info,[dict(type='series',agents=[22],turns=1),
                                 dict(type='turn',turn=1,local=[[3001]])])
        self.assertEqual(result['state'],'complete')
        self.assertEqual(result['places'][self.place_22_a68],dict(sector=1,both=0,above=1,outside=2,unknown=0))
        with (self.folder/'signed-xyz.csv').open(encoding='utf-8-sig') as f:
            rows=list(csv.DictReader(f))
        self.assertEqual([r['in_sector'] for r in rows],['1','0','0'])
        self.assertEqual([r['below_015g'] for r in rows],['0','1','1'])
        self.assertEqual(rows[0]['X'],'-3001')
        self.assertEqual(rows[0]['angle_deg'],'-7.5')

    def test_autonomous_archive(self):
        info=dict(source='direct',gate='phase15',layout=self.layout,revision=123)
        records=[dict(type='series',agents=self.ids,turns=2)]
        for i in self.ids:
            p=dict(self.packet,id=i,fw="bmi-cal-air5",unlocked=[0]*4,sources=[1,1,1],
                   rows=[[10,1,1,-487,65,-270,385,0]]+[[20,2,ch,0,0,0,0,0] for ch in (2,3,4)])
            for _ in range(2):receive(self.root,p,{'ab':{'id':i}})
        result=export_capture(self.folder,info,records,autonomous=True)
        a=result['analysis']
        self.assertTrue(a['complete'])
        self.assertEqual((a['selected'],a['distinct'],a['repeats']),(6,1,5))
        self.assertEqual(a['intervals'][0]['common'],[487])
        self.assertEqual(a['empty_intervals'],1)
        self.assertEqual(a['repeat_pct'],83.33)
        self.assertEqual(a['direct_pct'],8.33)
        wrong=dict(info,journal_hits={str(i):[1,1,1,2]})
        self.assertIn(f'{i} sector count differs from journal',
                      export_capture(self.folder,wrong,records,autonomous=True)['issues'])
        self.assertEqual(result['radio_check'],'unobserved')
        receive(self.root,dict(p,lost=1),{'ab':{'id':i}})
        partial=export_capture(self.folder,info,records,autonomous=True)['analysis']
        self.assertFalse(partial['complete'])
        self.assertIsNone(partial['shared_intervals'])

    def test_two_minute_island_report(self):
        import tablet_run
        trial=tablet_run.Trial.__new__(tablet_run.Trial)
        trial.wheels=[1]
        trial.ids={1:self.ids}
        trial.group=2
        trial.isolated={i:('test',123,'') for i in self.ids}
        trial.config=dict(layouts={'1':self.layout},source='direct',seconds=120)
        trial.path=self.root/'trial.json'
        trial.notes,trial.alerts=[],[]
        trial.island_logs={}
        turns=136
        rows=[[t*882353+j,t+1,j%4+1,-487,65,-270,385,0]
              for t in range(turns) for j in range(68)]
        for i in self.ids:
            trial.island_logs[i]=dict.fromkeys(('a68','b68','a69','b69'),17*turns)
            for first in range(0,len(rows),15):
                last=int(first+15>=len(rows))
                p=dict(self.packet,id=i,fw="bmi-cal-air5",unlocked=[0]*4,
                       first=first,last=last,sources=[len(rows)]*3,rows=rows[first:first+15])
                ack=receive(self.root,p,{'ab':{'id':i}})
                self.assertEqual(ack,f"BCACK {i} 123 {first+len(p['rows'])+1} {last}".encode())
        with patch.object(tablet_run,'ROOT',self.folder.parent):
            trial.analyze_archives()
        self.assertFalse(trial.alerts,trial.alerts)
        report=json.loads((self.folder/'sources.json').read_text(encoding='utf8'))
        self.assertEqual(report['analysis']['shared_intervals'],turns)
        self.assertEqual(report['analysis']['selected'],6*len(rows))
        self.assertIn(str(6*len(rows)), ' '.join(trial.notes))

    def test_unlocked_phase(self):
        p=dict(self.packet,fw="mpu-cal-air4",mixed=1,unlocked=[10,0,0,0],sources=[0,0,0],
               rows=[[10,1,1,13,0,0,1,36000]])
        receive(self.root,p,{'ab':{'id':22}})
        result=export_capture(self.folder,dict(source='mixed',gate='phase15',layout=self.layout,revision=123),
                              [dict(type='series',agents=[22],turns=1),dict(type='turn',turn=1,local=[[]])])
        self.assertEqual(result['state'],'partial')
        self.assertEqual(result['places'][self.place_22_a68]['unknown'],1)

    def test_mixed(self):self.compare(True)
    def test_loss(self):self.compare(False,True)

    def test_empty_final(self):
        p=dict(self.packet,rows=[],sources=[0]*3)
        self.assertEqual(receive(self.root,p,{'ab':{'id':22}}),b'BCACK 22 123 1 1')

    def test_corrupt(self):
        self.packet['rows'][0][-1]=0
        self.assertRaises(ValueError,receive,self.root,self.packet,{'ab':{'id':22}})
        self.assertFalse(self.folder.exists())

    def test_legacy(self):
        self.assertEqual(export_capture(self.folder,{},[]),{'state':'legacy'})

    def test_monitor_ack(self):
        import monitor
        with (patch.object(monitor,'REG',{'ab':{'id':22}}),
              patch.object(monitor,'DATA',str(self.root)),
              patch.object(monitor,'cmd_sock') as sock):
            text=json.dumps(self.packet)
            monitor.ingest(1,'127.0.0.1',text,live=False)
            sock.sendto.assert_not_called()
            monitor.ingest(2,'127.0.0.1',text,live=True)
            sock.sendto.assert_called_once_with(b'BCACK 22 123 3 1',('127.0.0.1',5007))
            self.assertEqual(json.loads((self.folder/'capture.jsonl').read_text()),self.packet)

    def test_peak_scale(self):
        from bmi_top_scan import analyse
        import struct, math
        for fw,scale in [('bmi-cal-air1',4096),('bmi-cal-air2',16384)]:
            path=self.root/fw
            with path.open('w') as log:
                for i in range(16):
                    for page in range(4):
                        payload=bytearray()
                        for k in range(32):
                            t=(page*32+k)/128
                            n=round(scale*(1-math.cos(2*math.pi*t)))
                            payload.extend(struct.pack('>8H',*([round(k*1e6/128/8),n]*4)))
                        p=dict(type='bnorm',id=22,fw=fw,base=i*1000000+page*250000,norm=payload.hex())
                        log.write(json.dumps(dict(rx=i+1,raw=json.dumps(p)))+'\n')
            ch=analyse(path,[dict(start=0,end=16,rpm=60)])[0]['channels'][0]
            self.assertAlmostEqual(ch['measured_rpm'],60)
            self.assertEqual(ch['hits'],ch['turns'])
            self.assertGreater(ch['hits'],10)

if __name__=='__main__':unittest.main()
