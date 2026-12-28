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

def tearDownModule():
    monitor.cmd_sock.close()

if __name__=='__main__':unittest.main()
