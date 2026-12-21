"""Offline accounting model. Integer time in millionths of a turn for window tests."""
import argparse
from collections import Counter
from fractions import Fraction as F

def simulate(n, seconds=600, degrees=F("21.6"), turns=None):
    if n<1 or not 0<degrees<=360 or (turns is not None and turns<1):
        raise ValueError("Require positive turn counts and 0 < degrees <= 360")
    half=F(str(degrees))/720
    periods = [60/F(r) for r in ('72.9640753424657','72.11547945205476')]
    if turns is not None:
        seconds=(turns+half)*max(periods)
    # Conservative close after the last possible trailing half-window.
    ready = [[(k+half)*p for k in range(1, int(seconds/p)+1)
              if (k+half)*p <= seconds] for p in periods]
    used = [0,0]
    seen = set()
    sizes = Counter()
    while True:
        remaining=min(len(r)-u for r,u in zip(ready,used))
        if remaining==0 or (turns is None and remaining<n):
            break
        size=min(n,remaining)
        cutoff = max(ready[i][used[i]+size-1] for i in range(2))
        before = used.copy()
        for side in range(2):
            while used[side]<len(ready[side]) and ready[side][used[side]]<=cutoff:
                turn=used[side]
                for sensor in range(16):
                    # Include windows centered exactly at and immediately before a mark.
                    center=turn*1000000 + (sensor*62500-1 if sensor else 0)
                    start,end=center-half*1000000,center+half*1000000
                    owner=(start+end)//2000000
                    assert owner==turn and end*periods[side]<=cutoff*1000000
                    key=(side,owner,sensor)
                    assert key not in seen
                    seen.add(key)
                used[side]+=1
        sizes[tuple(a-b for a,b in zip(used,before))]+=1
    tail=[len(r)-u for r,u in zip(ready,used)]
    assert min(tail)<n and len(seen)+16*sum(tail)==16*sum(map(len,ready))
    if turns is not None:
        assert min(used)==turns and not any(tail)
    print(float(degrees), "deg", n,dict(sizes),'windows',len(seen),'pending turns',tail)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument("--batch", type=int)
    parser.add_argument("--degrees", type=F, default=F("21.6"))
    parser.add_argument("--turns", type=int, help="minimum turns per wheel, default 600 seconds")
    args=parser.parse_args()
    for threshold in ([args.batch] if args.batch is not None else (1,10)):
        simulate(threshold,degrees=args.degrees,turns=args.turns)
