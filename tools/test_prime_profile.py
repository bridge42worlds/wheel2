"""Exact full range and retransmission checks, no equipment."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import prime_profile as pp

def main():
    for bits, total in [(16,6542),(18,23000)]:
        hist = [1,1]+[1 << (i-1) for i in range(1,bits)]
        assert pp.expected(hist,bits,1<<bits,total) == total
    # Four sensors, each sends raw words 2, 3, -3 (65533).
    rows = [[1,1,1,1,2,2] for _ in range(4)]
    p = dict(bits=16, neg=4, absHits=12, raw=[4,0,4]+[0]*13+[4], abs=[4,0,8]+[0]*14)
    p["neighbors"]=[0,4,0]
    pkt = dict(page=0,up=60,sim=rows,profile=p)
    for page in [0,1,0,1]:
        pp.take('a',dict(pkt,page=page),101)
    r, = pp.snapshot()
    assert r['words']==24 and r['raw']['hits']==16 and r['magnitude']['pct']==100
    assert r['neighbors']==dict(even=8,below=0,above=8,both=0,total=24,candidates=40)
    pp.take('a',dict(pkt,up=1),102)
    assert pp.snapshot()[0]['words']==12
    for bad in [None, [], {}, dict(p,raw=[]), dict(p,absHits=13),dict(p,neighbors=[4,4,0]),dict(p,neighbors=[1])]:
        pp.take('b',dict(pkt,profile=bad),103)
    assert len(pp.snapshot())==1
    print('PASS: exact densities, MPU profile, duplicates, reboot and invalid packets')

if __name__=='__main__': main()
