"""No hardware required. Non-overlapping statistics from rolling p3 packets."""
import struct
import unittest
if __package__:
    from .bmi_soak import Board, sync, trend
else:
    from bmi_soak import Board, sync, trend


def sample(seq, ms=None, group=11):
    base=seq*1000000
    # Alternate timestamp rounding for frames repeated by consecutive packets.
    data=b''.join(struct.pack('<Hhhh', round((j*62500+250*i)/32),0,0,4096)
                  for j in range(18) for i in range(4))
    return dict(type='p3',seq=seq,ms=ms if ms is not None else base//1000,
                bc=[15,0,base,group,2*seq,data.hex()],bt=[512]*4,bte=0)


class TestSoak(unittest.TestCase):
    def test_rollover(self):
        b=Board()
        for i in range(20):
            b.take(i,sample(i))
        r=b.report()
        self.assertEqual((r['blocks'],r['frames'],r['gaps']),(2,322,0))
        self.assertEqual(r['sensors'][0]['mean_g'],1)
        self.assertIsNone(r['sensors'][1]['norm_mg_vs_temp'])
        b.take(21,sample(21))
        b.take(22,sample(0))
        r=b.report()
        self.assertEqual((r['restarts'],r['gaps'],r['lost_seq']),(1,1,1))

    def test_mask_and_temperature(self):
        b=Board()
        p=sample(0)
        p['bc'][0]=7
        p['bc'][-1]=''
        p['bt'][1]=-32768
        b.take(0,p)
        r=b.report()
        self.assertEqual((r['mask_fail'],r['missing_bt'],r['frames']),(1,1,0))

    def test_same_group_new_epoch(self):
        b=Board()
        for i in range(60):
            msg=sample(i)
            if i>=40:
                msg["bc"][4]-=2000000
            b.take(i,dict(type="tel",seq=i,cid=1 if i<20 else 2))
            b.take(i,msg)
        reports=sync({1:b})
        self.assertEqual(len(reports),3)
        for row in reports.values():
            self.assertEqual(row['boards'][1]['relative_ppm'],2)

    def test_clock(self):
        a,b=Board(),Board()
        for j in range(25):
            a.take(j,sample(j))
            b.take(j,sample(j,group=0 if j==10 else 11))
        stats=next(iter(sync({1:a,2:b}).values()))['boards']
        self.assertEqual(stats[1]['relative_ppm'],2)
        self.assertEqual(stats[2]['tagged'],stats[2]['packets']-1)
        self.assertIsNone(trend([1]*50,list(range(50))))
        self.assertEqual(trend(list(range(50)),[-v for v in range(50)])['slope_per_C'],-1)


if __name__=='__main__':
    unittest.main()
