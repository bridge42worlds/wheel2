"""Analyse one isolated 12-node run using server receive time. No control API."""
import sys,json
from pathlib import Path
from collections import defaultdict, Counter
import numpy as np
from batch19_group import IDS
BASE=Path('data')
RAW=BASE/'raw/2026-12-19.jsonl'

def witness(start,end):
    p=next((BASE/'accel/2026-12-19').glob('*.bin'))
    offsets=[]; times=[]; flags=[]; offset=0; prev=None
    for line in p.with_suffix('.idx.jsonl').open():
        try: x=json.loads(line)
        except ValueError: break
        n=x['n']
        if start-2<x['rx']<end+2:
            offsets.append(offset)
            times.append(x['rx']+(np.arange(n)+1-n)/x['hz'])
            gap=prev is not None and x['i0']!=prev
            flags.append(np.full(n,bool(gap or x['lost'] or x['lsb']!=16000)))
        prev=x['i0']+n
        offset+=n
    if not offsets:return lambda t:None
    t=np.concatenate(times);bad=np.concatenate(flags)
    with p.open('rb') as f:
        f.seek(6*offsets[0])
        a=np.frombuffer(f.read(6*len(t)),'<i2').reshape(-1,3)/16000
    def measurement(rx,duration=.8):
        if rx<start or rx+duration>end:return None
        k=(t>=rx)&(t<rx+duration)
        if not 380*duration/.8<=k.sum()<=427*duration/.8 or bad[k].any():return None
        return round(float(np.linalg.norm(a[k].mean(axis=0))),9)
    return measurement

def read_cycles(start,end):
    first={}; events=defaultdict(dict); last=[]; fifo=defaultdict(list); leader={}
    with RAW.open('rb') as f:
        for l in f:
            if b'df:94' in l and b'"vp' in l:
                x=json.loads(l)
                if start-10<=x['rx']<end+9:
                    r=json.loads(x['raw'])
                    if r['id']==10 and r['type']=='vp':
                        if leader.setdefault(r['cyc'],r['kind'])!=r['kind']:raise ValueError('leader conflict')
                continue
            if b'batch19-' not in l or not (b'"ev' in l or b'"hr' in l):continue
            x=json.loads(l); t=x['rx']
            if not start-10<=t<end+9:continue
            r=json.loads(x['raw']); i=r['id']
            if i not in IDS:continue
            if start<=t<end and r['type']=='tel' and i in [6,14] and r.get('imu',{}).get('hr'):
                fifo[i].append(r['imu']['hr'][-1])
            if r['type']!='vl' or not r['on']:continue
            if start<=t<end:last.append(r['h'][2])
            for c,_,k,n,z in r['ev']:
                if not c:continue
                first.setdefault(c,t)
                if events[c].setdefault(i,(k,n,z))!=(k,n,z):raise ValueError('conflicting event')
    g=witness(start,end)
    rows=[]
    for c,d in sorted(events.items()):
        if not start<=first[c]<end:continue
        kinds={v[0] for v in d.values()}
        assigned=leader.get(c,next(iter(kinds)) if len(kinds)==1 else -1)
        a,b=[d.get(i,(0,0,0))[1] for i in (6,14)]
        extra=sum(n for i,(_,n,_) in d.items() if i not in (6,14))
        rows.append(dict(cycle=c,kind=assigned,leader=c in leader,mixed=kinds!={assigned},a=a,b=b,other=extra,reports=len(d),
                    votes=sum(v[2] for v in d.values()),rx=first[c],g=g(first[c])))
    return rows,dict(last_heard_mean=float(np.mean(last)) if last else None,
                     fifo={i:v[-1]-v[0] for i,v in fifo.items()})

def summary(rows):
    both=[r for r in rows if r['a'] and r['b'] and not r['other'] and r['reports']==12]
    return dict(cycles=len(rows),full=sum(r['reports']==12 for r in rows),
        mixed=sum(r['mixed'] for r in rows),leader=sum(r['leader'] for r in rows),
        both=len(both),confirmed=sum(r['votes']==12 for r in both),
        agreement=sum(r['votes']>0 for r in both),a=sum(r['a'] for r in rows),
        b=sum(r['b'] for r in rows),extra=sum(r['other'] for r in rows),
        gaps=sum(b['cycle']-a['cycle']-1 for a,b in zip(rows,rows[1:])),
        valid_static=sum(r['g'] is not None for r in rows))
def analysis(path,n):
    data=[]
    for x in map(json.loads,Path(path).read_text().splitlines()):
        if x[1]==0 and x[2]>=5:
            if x[2]==5:data=[]
            data.append(x)
    assert [r[2] for r in data]==list(range(5,n+1))
    start,end=data[0][0],data[-1][0]
    rows,diag=read_cycles(start,end)
    assert rows
    return dict(start=start,end=end,**diag,**summary(rows),rpm=np.mean([x[3] for x in data],axis=0).tolist(),
        current=np.mean([[v[1] for v in x[-1]] for x in data],axis=0).tolist(),rows=rows)
if __name__=='__main__':
    r=analysis(sys.argv[1],int(sys.argv[2]))
    Path(sys.argv[3]).write_text(json.dumps(r,indent=1))
    print({k:v for k,v in r.items() if k!='rows'})
    print(Counter(x['kind'] for x in r['rows']))
