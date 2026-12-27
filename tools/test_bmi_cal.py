import math
import struct
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
import bmi_cal as bc


def wheel(ids, sync=True, speeds=(36,36,60,60,60), shift=0, offsets=None, reverse=False,
          radii_mm=None):
    data = {}
    for j, agent in enumerate(ids):
        stream = []
        offset = 87000*j
        for slot, rpm in enumerate(speeds):
            w = rpm*math.pi/30
            for k in range(96):
                pts = []
                for i in range(4):
                    pos = 4*j+i
                    angle = offsets[pos] if offsets is not None else pos*15 + (shift if pos==1 else 0)
                    us = k*62500+i*330
                    a = us*1e-6*w-math.radians(angle)
                    # Arbitrary mounting angle and a small scale error.
                    radius = radii_mm[pos]/1000 if radii_mm is not None else .163
                    x = radius*w*w/9.80665-math.cos(a)
                    y = (-1 if reverse else 1)*math.sin(a)
                    mount = (5-j)*4+i if reverse else pos
                    c,s = math.cos(mount),math.sin(mount)
                    xyz = [(x*c-y*s)*1.01+.03, x*s+y*c-.04, .05]
                    pts.append(((slot+1)*6000000+us-offset, *[round(t*4096) for t in xyz]))
                stream.append((pts, 45 if sync else 0, offset))
        data[agent] = stream
    return data


class Test(unittest.TestCase):
    def test_wheel(self):
        ids=list(range(11,17))
        result=bc.analyse(ids,wheel(ids))
        self.assertEqual(result['fitted'],24)
        self.assertEqual(len(result['edges']),24)
        for e in result['edges']:
            self.assertEqual(e['state'],'covered')
            self.assertAlmostEqual(e['step_deg'],15,delta=.12)
        for s in result['sensors']:
            self.assertAlmostEqual(s['model']['bias_mg'][0],30,delta=1)
    def test_rebooted_clock(self):
        sample=wheel([1,2])
        pts,g,off=sample[2][-1]
        sample[2][-1]=(pts,g,off-1000000)
        with self.assertRaises(ValueError):
            bc.analyse([1,2],sample)

    def test_gap_and_sync(self):
        r=bc.analyse([1,2],wheel([1,2],False,shift=4))
        self.assertEqual(r['edges'][0]['state'],'gap')
        self.assertEqual(r['edges'][3]['state'],'need_sync')
    def test_single_speed(self):
        r=bc.analyse([1],wheel([1],speeds=[55]*6))
        self.assertEqual(r['fitted'],0)
    def test_stationary_and_clipping(self):
        for x in (4096, 32767):
            self.assertIsNone(bc.segment([(i*62500,x,0,0) for i in range(96)],3000000))

    def test_live_packets(self):
        import tempfile
        sess=bc.Session()
        sess.start([25])
        data=wheel([25])[25]
        for i in range(0,len(data),16):
            base=data[i][0][0][0]
            b=b''.join(struct.pack('<Hhhh',round((t-base)/32),x,y,z)
                       for row,g,o in data[i:i+16] for t,x,y,z in row)
            pkt=dict(ms=base//1000,bc=[15,0,base,0,0,b.hex()])
            sess.take(25,'mac',pkt,i/16)
        self.assertEqual(sess.snapshot(stop=True,fit=True)['fitted'],4)
        with tempfile.TemporaryDirectory() as tmp:
            name=sess.save(tmp)
            self.assertTrue((Path(tmp)/'bmi-cal'/name).is_file())
            with self.assertRaises(ValueError):
                bc.dispatch(tmp,name,{},self.fail)
            registry={'mac':dict(id=25,registered=True,ip='localhost',fw='bmi-win1',last=bc.time.time())}
            sent=[]
            send=lambda line,ip: sent.append(line)
            resp=bc.dispatch(tmp,name,registry,send)
            self.assertEqual(resp['sent'],[25])
            self.assertEqual(len(sent[0].split()),47)
            bc.dispatch(tmp,name,registry,send,stop=True)
            self.assertEqual(sent[-1],'BW1 25 0')
            with self.assertRaises(ValueError):
                bc.load_windows(tmp,'../bad.json',42)
        sess.start([25])
        sess.take(25,'mac',pkt,1)
        sess.take(25,'mac',dict(ms=pkt['ms']+1000,bc=[7,1,0,0,0,'']),2)
        self.assertFalse(sess.data[25])

    def test_decode(self):
        s=bc.Session()
        s.start([25])
        data=b''.join(struct.pack('<Hhhh',10*i,-2,3,4) for i in range(4))
        p=dict(ms=30,bc=[15,0,5000,0,0,data.hex()])
        for _ in range(2):s.take(25,'a',p,10)
        self.assertEqual(len(s.data[25]),1)
        self.assertEqual(s.data[25][0][0][3],(5960,-2,3,4))
        with self.assertRaises(ValueError):bc.decode([15,0,1,0,0,'ffff'])
        with self.assertRaises(ValueError):s.save('.')


if __name__=='__main__':
    unittest.main()
