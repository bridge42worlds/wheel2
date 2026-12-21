"""Recount accelerometer-only primes from full resolution December 17 windows."""
import json,statistics
from pathlib import Path
from batch19_report import prime

def recount(path,cid):
    results=[]
    for line in path.read_text().splitlines():
        w=json.loads(line)
        if w['cid']!=cid or not w['hr'] or len(w['r'])<10 or w['sha']!=2:
            continue
        start=(len(w['r'])-10)//2
        values=[(v>>2)&262143 for r in w['r'][start:start+10] for v in r[:3]]
        results.append(sum(map(prime,values)))
    if not results:
        raise ValueError('No full-resolution windows')
    return dict(windows=len(results),values=len(results)*30,primes=sum(results),
                mean=round(statistics.mean(results),4),median=statistics.median(results),
                zero=results.count(0),maximum=max(results))

if __name__=='__main__':
    for path in sorted((Path(__file__).resolve().parents[1]/'data/wlog/2026-12-17').glob('*.jsonl')):
        print(path.name, recount(path,2629))
