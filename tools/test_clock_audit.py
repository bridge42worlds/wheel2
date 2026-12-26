"""Clock counters and time validity are separate observables."""
import unittest
from bmi_clock_audit import describe


def fake(master=False):
    data=[]
    for i in range(40):
        # One missing pulse. Same receiver logic at +0.3 s and +0.7 s can
        # produce different freshness outcomes even with identical counters.
        data.append(dict(rx=i,tel=dict(fw="test",rxdrop=0),
            p3=dict(seq=i,bc=[15,0,0,42,0,""]),
            vl=dict(ms=i,syn=i-int(i>=10))))
    return data


class TestClockAudit(unittest.TestCase):
    def test_freshness(self):
        data={24:fake(True),22:fake(),23:fake()}
        data[23][10]['p3']['bc'][3]=0
        stats=describe({1:data})[1]['boards']
        self.assertEqual(stats[24]['stalls'],0)
        self.assertEqual(stats[22]['stalls'],1)
        self.assertEqual(stats[23]['stalls'],1)
        self.assertEqual(stats[22]['no_clock'],[])
        self.assertEqual(stats[23]['no_clock'],[10])
        self.assertEqual(stats[23]['missing'],0)
        self.assertEqual(stats[23]['stale_at_stall'],1)

    def test_sequence_gap_not_stall(self):
        data={24:fake(True),22:fake()}
        del data[22][9]
        stats=describe({1:data})[1]['boards'][22]
        self.assertEqual(stats['missing'],1)
        self.assertEqual(stats['stalls'],0)

    def test_distinct_sessions(self):
        self.assertEqual(describe({1:{24:fake()},2:{22:fake()}}),{})


if __name__=='__main__':
    unittest.main()
