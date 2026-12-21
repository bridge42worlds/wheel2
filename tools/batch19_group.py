"""Check all participants as a group. Use only one continuous run per interval."""
import json
from collections import defaultdict
from statistics import mean
from pathlib import Path
import sys
from batch19_plateau import stable
IDS={3,5,6,11,12,14,15,16,17,18,19,20}
def audit(path,start,end):
    cycles=defaultdict(dict)
    seen={}
    stats=defaultdict(list)
    fifo=defaultdict(list)
    with open(path,'rb') as f:
        for l in f:
            if b'batch19-' not in l or (b'"ev' not in l and b'"hr' not in l):continue
            x=json.loads(l)
            t=x['rx']
            if not start-10<=t<end+10:continue
            r=json.loads(x['raw'])
            if start<=t<end and r['type']=='tel' and r['id'] in (6,14) and r.get('imu',{}).get('hr'):
                fifo[r['id']].append(r['imu']['hr'][-1])
            if r['type']!='vl' or not r['on'] or r['id'] not in IDS:continue
            i=r['id']
            for c,_,k,n,z in r['ev']:
                if not c or k:continue
                seen.setdefault(c,t)
                cycles[c][i]=(n,z)
            if start<=t<end:
                stats[i].append(r)
    selected={c:v for c,v in cycles.items() if start<=seen[c]<end}
    shared=[v for v in selected.values() if set(v)==IDS]
    both=[v for v in shared if v[6][0] and v[14][0]]
    confirmed=[sum(z for n,z in v.values()) for v in both]
    history=[[c,v[6][0],v[14][0],all(z for n,z in v.values()),len(v),
              sum(z for n,z in v.values()),sum(n for i,(n,z) in v.items() if i not in (6,14))]
             for c,v in sorted(selected.items()) if set(v)==IDS]
    return dict(events=len(selected),complete=len(shared),both=len(both),
        cycles=history,
        fifo_resets={i:v[-1]-v[0] for i,v in fifo.items()},
        matching_at_least_once=sum(z>0 for z in confirmed),
        all_confirmed=confirmed.count(12),best=max(confirmed,default=0),
        mean_confirmed=round(mean(confirmed),2) if both else None,
        primes={i:sum(v[i][0] for v in shared) for i in (6,14)},
        extra=sum(n for v in selected.values() for i,(n,z) in v.items() if i not in (6,14)),
        transmitters=sum(v[-1]['tx']>v[0]['tx'] for v in stats.values()),
        min_tx_delta=min((v[-1]['tx']-v[0]['tx'] for v in stats.values()),default=0),
        min_max_table=min((max(r['tab'] for r in v) for v in stats.values()),default=0),
        heard_all=sum(any(r['h'][1]==11 for r in v) for v in stats.values()),
        overflow=max((r['tfull'] for v in stats.values() for r in v),default=0))
if __name__=='__main__':
    r=stable(sys.argv[1])
    r['group']=audit(Path('data/raw/2026-12-19.jsonl'),r['start'],r['end'])
    print({k:v for k,v in r['group'].items() if k!='cycles'})
    if len(sys.argv)>2:Path(sys.argv[2]).write_text(json.dumps(r,indent=2))
