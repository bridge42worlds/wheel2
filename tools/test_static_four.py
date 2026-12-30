"""Offline packet, archive and axis checks, no hardware."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import static_four as s
import monitor
import station
from static_watch import Watch

def packet(n,group=98,mask=15):
    w=np.zeros(16,s.WIRE)
    w['mask']=mask
    w['s']['dt']=np.rint(np.arange(16)[:,None]*7812.5/8).astype(int)+np.arange(4)*40
    w['s']['xyz'][:,:,0]=np.rint(200*np.sin(2*np.pi*12*(np.arange(16)+n*16)/128))[:,None]
    w['s']['xyz'][:,:,1]=-392
    w['s']['xyz'][:,:,2]=16380
    return dict(type='s4xyz',id=24,mac='aa',fw='bmi-static4',boot=7,i0=n*16,group=group,
                off=500000 if group else 0,base=1000000+125000*n,tx=1125000+125000*n,
                lost=0,data=w.tobytes().hex())

class Four(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.r=s.Recorder()

    def test_clocks_and_sign(self):
        for k in range(40):
            p=packet(k)
            self.assertEqual(self.r.take(self.root,p,100+(k+1)/8),f'S4ACK 24 7 {k*16}'.encode())
            self.r.take(self.root,p,100+(k+1)/8)
        cell=self.r.snapshot(105,[])[0]
        self.assertEqual(cell['group'],98)
        for row in cell['plots']:
            self.assertEqual(np.argmax(row['fft'][0]),48)
            self.assertAlmostEqual(max(row['fft'][0]),200/16384*1000,delta=.05)
            self.assertAlmostEqual(row['dc'][1],-392/16384,places=5)
        self.assertFalse(self.r.snapshot(109,[])[0]['live'])
        meta=dict(capture_start=101,capture_end=103,epoch_us=2500000,clock_group=98)
        stat=s.export(self.root,self.root,meta)['24']
        self.assertEqual(stat['synced'],[256]*4)
        self.assertEqual(stat['samples'],[256]*4)
        lines=(self.root/'static4-24.csv').read_text(encoding='utf-8-sig').splitlines()
        self.assertEqual(len(lines),1025)
        self.assertIn('A68,За объёмом,7,128,2000000,2500000,98,1,1,0,-392,16380',lines[1])
        self.assertIn('101.000320,320,24,B68',lines[2])

    def test_missing_independent(self):
        for n in range(36):
            self.r.take(self.root,packet(n,0,7),100+(n+1)/8)
        c=self.r.snapshot(104.5,[])[0]
        self.assertEqual(c['group'],0)
        self.assertTrue(all(c['plots'][:3]))
        self.assertIsNone(c['plots'][3])
        summary=s.export(self.root,self.root,dict(capture_start=100,capture_end=104))['24']
        self.assertEqual(summary['synced'],[0]*4)
        self.assertEqual(summary['samples'],[512,512,512,0])
        self.assertEqual(summary['invalid'],[0,0,0,512])

    def test_gap_and_restart(self):
        for n in (0,2,3):
            self.r.take(self.root,packet(n),100+(n+1)/8)
        self.r.take(self.root,dict(packet(0),boot=9),101)
        info=s.export(self.root,self.root,dict(capture_start=100,capture_end=102))['24']
        self.assertEqual((info['gaps'],info['restarts']),(16,1))
        self.assertTrue(all(p is None for p in self.r.snapshot(101,[])[0]['plots']))

    def test_telemetry(self):
        with patch.object(monitor,'DATA',str(self.root)),patch.object(monitor,'REG',{'aa':dict(id=24,label='Static')}),patch.object(monitor,'refresh_registry'),patch.object(monitor,'agents',{}),patch.object(monitor,'four_recorder',self.r),patch.object(monitor,'cmd_sock') as sock:
            p=packet(0)
            monitor.handle_datagram(100,'test',json.dumps(p,separators=(',',':')))
            sock.sendto.assert_called_once_with(b'S4ACK 24 7 0',('test',5007))
            self.assertRaises(ValueError,s.decode,dict(p,data='ff'),100)
            self.assertRaises(ValueError,s.decode,dict(p,tx=1),100)
            self.assertEqual(station.DEFAULT[0]['names'],list(s.NAMES))

    def test_pairs_and_windows(self):
        for agent,fw in [(24,'bmi-static4'),(31,'mpu-static2'),(32,'icm-static2')]:
            for n in range(48):
                p=dict(packet(n),id=agent,fw=fw)
                if agent!=24:
                    z=np.zeros(16,s.PAIR)
                    z['mask']=3
                    z['s']=np.frombuffer(bytes.fromhex(p['data']),s.WIRE)['s'][:,:2]
                    z['s']['xyz'][:,1,1]=-1234
                    p.update(data=z.tobytes().hex(),chip=[0x6868,0x7069] if agent==31 else [0x4768,0x4769])
                self.r.take(self.root,p,100+(n+1)/8)
        cells=self.r.snapshot(106,[],105.45)
        self.assertEqual([len(x['plots']) for x in cells],[4,2,2])
        self.assertTrue(all(len(p['fft'])==len(p['wave'])==4 for c in cells for p in c['plots']))
        self.assertEqual(cells[1]['plots'][1]['dc'][1],round(-1234/16384,6))
        self.assertEqual(np.argmax(cells[2]['plots'][1]['fft'][0]),48)
        info=dict(capture_start=101,capture_end=103,clock_group=98,epoch_us=2500000)
        summary=s.export(self.root,self.root,info)
        self.assertEqual(summary['31']['samples'],[256,256])
        self.assertEqual(summary['32']['synced'],[256,256])
        self.assertTrue((self.root/'static-mpu-31.csv').exists())
        d=s.windows(self.r,None,None,106.1,.5,measurement=dict(start=101,elapsed=2))
        self.assertEqual(len(d['points']),8)
        for point in d['points'].values():
            self.assertEqual(point['n'],64)
            self.assertEqual(point['total']['n'],256)
            self.assertEqual(sum(point['axes'][0]['counts']),64)
            self.assertEqual(point['total']['axes'][1]['sd'],0)
            self.assertGreater(point['axes'][3]['mean'],.999)
            self.assertTrue(all(v is None for v in point['total']['trend'][-2:]))
        self.assertEqual(list(s.windows(self.r,None,None,106.1,1,selected='31.1')['points']),['31.1'])
        self.assertRaises(ValueError,s.windows,self.r,None,None,106,3)
        bad=bytearray.fromhex(p['data'])
        bad[0]=4
        self.assertRaises(ValueError,s.decode,dict(p,data=bad.hex()),106)
        self.assertEqual([len(g['names']) for g in station.validate(station.DEFAULT)],[4,2,2])

    def test_primary(self):
        watch=Watch(str(self.root),log=lambda *a:None)
        for k in range(17):
            w=np.zeros((140,3),'<i2')
            w[:,2]=16000
            w[:,1]=np.rint(100*np.sin(2*np.pi*7*(np.arange(140)+k*140)/500))
            watch.add('ab',dict(i0=k*140,mi=k*140,ms=280*k,mms=280*k,lsb=16000,avg=2,hz=500,
                 afs=2,seq=k,b64=base64.b64encode(w).decode()),100+k*.28)
        for pair in watch.files.values():
            for file in pair:self.addCleanup(file.close)
        data=s.primary(watch,'ab',104.5)
        self.assertEqual(np.argmax(data['fft'][1]),28)
        self.assertEqual(data['dc'][2],1)
        current=s.windows(self.r,watch,'ab',104.9,.5,measurement=dict(start=101,elapsed=2))
        center=current['points']['8.0']
        self.assertEqual(center['n'],250)
        self.assertEqual(center['total']['n'],1000)
        self.assertGreater(center['axes'][3]['mean'],1)
        self.assertEqual(len(data['wave']),4)

def tearDownModule():
    monitor.cmd_sock.close()

if __name__=='__main__':unittest.main()
