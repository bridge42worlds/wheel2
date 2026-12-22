"""Offline regression for the raw packet format. No network or hardware."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from batch19_report import decode, HEADER, report
from batch19_group import IDS, audit


def fragment(first, count=25, hits=50):
    # 2, 4 and -1 (unsigned 18-bit 262143 composite). Use 3 instead of 4.
    row = (8,12,-4,0,2,-2)
    raw = b''.join(x.to_bytes(3, 'little', signed=True) for x in row)
    return HEADER.pack(9,1234567,first,count,500,41,hits,500) + raw * min(count-first,12)


class BatchTest(unittest.TestCase):
    def test_complete(self):
        d = decode([fragment(i) for i in [24,0,12,0]])
        self.assertEqual((d['hits'], d['power'], d['duration_ms']), (50,75,50))

    def test_neighbors(self):
        parts=[fragment(i,hits=75) for i in (0,12,24)]
        self.assertEqual(decode(parts,neighbors=True)['hits'],75)
        with self.assertRaisesRegex(ValueError,'prime count'):
            decode(parts)

    def test_missing(self):
        with self.assertRaisesRegex(ValueError, 'missing'):
            decode([fragment(0),fragment(24)])

    def test_corrupt(self):
        for p in (fragment(0)[:-1],fragment(0,hits=45),fragment(0)[:-3]+bytes([1,0,0])):
            with self.assertRaises(ValueError):
                decode([p,fragment(12),fragment(24)])

    def test_conflict(self):
        with self.assertRaisesRegex(ValueError,'conflict'):
            decode([fragment(0),fragment(0)[:-3]+bytes(3),fragment(12),fragment(24)])

    def test_mismatched_count(self):
        with self.assertRaisesRegex(ValueError,'prime count'):
            decode([fragment(i,hits=49) for i in (0,12,24)])

    def test_twelve_relays(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'ev'
            with path.open('w') as f:
                for i in IDS:
                    n={6:9,14:16}.get(i,0)
                    ev=[[1,0,0,n,int(i==3)],[2,0,0,n,1],[3,0,0,0,1]]
                    for tx in [1,6]:
                        r=dict(type='vl',id=i,fw='batch19-500b',on=1,ev=ev,
                               h=[11,11,11],tab=25,tfull=0,tx=tx)
                        print(json.dumps(dict(rx=tx,raw=json.dumps(r))),file=f)
            g=audit(path,0,7)
            self.assertEqual(g['complete'],3)
            self.assertEqual(g['matching_at_least_once'],2)
            self.assertEqual(g['all_confirmed'],1)
            self.assertEqual(g['extra'],0)
            self.assertEqual(g['primes'],{6:18,14:32})
            self.assertEqual(g['transmitters'],12)

    def test_report(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'events'
            with path.open('w') as f:
                for node, start, end in [(6,1,201),(14,10,210)]:
                    for p in [dict(type='vl',batch=[3,9,start,end,25,50,0],
                                   ev=[[1,0,0,2,1],[2,0,0,int(node==6),1],[3,0,0,5,0]]),
                              dict(type='prm',cid=45,p=[[12,fragment(j).hex(),18] for j in [12,0,24]])]:
                        p.update(id=node,fw='batch19-500')
                        print(json.dumps(dict(rx=1,raw=json.dumps(p))),file=f)
            r=report(path,[6,14],0,2)
            self.assertEqual(r['paired'],1)
            self.assertEqual(r['exchange']['both_conditions'],1)
            self.assertEqual(r['exchange']['nonempty'],2)
            self.assertEqual(r['exchange']['empty_by_agent'],{6:0,14:1})
            self.assertEqual(r['exchange']['confirmed_per_minute'],30)
            self.assertEqual(r['finish_spread_us_median'],9)
            self.assertEqual(r['span_us_median'],209)
            self.assertEqual(r['agents'][6]['power'],75)

if __name__=='__main__':
    unittest.main()
