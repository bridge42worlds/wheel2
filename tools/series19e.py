"""Audit non-computing replay and fresh calculation separately, without printing raw data."""
from collections import defaultdict, Counter
from pathlib import Path
import json, re, sys
from series19d import analysis, RAW, witness
from batch19_report import HEADER,decode
from compare19d import archive

def sizes():
    source=Path("firmware/prime_lab/counts19.h").read_text()
    return [(int(a),int(b)) for a,b in re.findall(r'\{(\d+),(\d+)\}',source)]

def verify(r):
    audits={}; packets=defaultdict(list); times=defaultdict(dict)
    sched=sizes()
    with RAW.open('rb') as f:
        for line in f:
            if not (b'batch19-500e' in line or b'batch19-1000e' in line):continue
            if not (b'audit19' in line or b'prm' in line or b'"ev' in line):continue
            x=json.loads(line)
            if not r['start']-10<x['rx']<r['end']+10:continue
            p=json.loads(x['raw'])
            i=p['id']
            if i not in (6,14):continue
            if p['type']=='vl':
                for c,seq,ctrl,n,checks,hits in p.get('audit19',[]):
                    item=[seq,ctrl,n,checks,hits]
                    if audits.setdefault((c,i),item)!=item:raise ValueError('inconsistent audit')
                for c,t,*_ in p.get('ev',[]):times[c][i]=t
            if p['type']=='prm':
                for rec in p.get('p',[]):
                    if len(rec)>=3 and rec[2] in (18,19):
                        packet=bytes.fromhex(rec[1])
                        if len(packet)>=HEADER.size:
                            packets[i,HEADER.unpack_from(packet)[0],rec[2]].append(packet)
    seen=set()
    signal=witness(r['start'],r['end'])
    for row in r['rows']:
        # Exploratory 200 ms band. 9 rounds x 12 slots x 3 ms + 15 ms lead.
        row['around_g']=signal(row['rx']-.439,.2)
        c=row['cycle']; row['audit']={}; clean=True
        for j,i in enumerate((6,14)):
            item=audits.get((c,i));own=row['ab'[j]]
            if not item:
                clean=False
                if own:row['unknown_tx']=True
                continue
            seq,ctrl,n,checks,hits=item
            if (i,seq) in seen:raise ValueError('window reused')
            seen.add((i,seq))
            if ctrl and (checks or hits):raise ValueError('unexpected computation on replay')
            if not ctrl and checks!=3*n:raise ValueError('incomplete active check')
            expected=sched[c%len(sched)][j] if ctrl else hits
            if not n or ctrl!=row['kind'] or own!=expected:clean=False
            pp=packets[i,seq,19 if ctrl else 18]
            complete=False
            if pp:
                if ctrl:
                    # Validate coverage and mode only. Never run primality on control windows.
                    meta=[HEADER.unpack_from(p) for p in pp]
                    complete=all(m[3]==n and m[6]==0 and len(p)==HEADER.size+18*min(12,n-m[2]) for p,m in zip(pp,meta)) and {m[2] for m in meta}==set(range(0,n,12))
                else:
                    try:
                        decoded=decode(pp)
                        complete=decoded['hits']==hits and decoded['samples']==n
                    except ValueError:pass
            row['audit'][str(i)]=dict(seq=seq,replay=ctrl,n=n,checks=checks,hits=hits,raw_complete=complete,
                amin_mg=HEADER.unpack_from(pp[0])[5] if complete else None)
        row['verified']=clean and not row['mixed'] and row['reports']==12 and row['votes']==12 and bool(row['a'] and row['b']) and not row['other']
    r['modes']={}
    for k in (0,1):
        rows=[x for x in r['rows'] if x['kind']==k]
        items=[v for x in rows for v in x['audit'].values()]
        r['modes'][k]=dict(cycles=len(rows),verified=sum(x['verified'] for x in rows),
            windows=len(items),raw_complete=sum(v['raw_complete'] for v in items),
            input_values=sum(3*v['n'] for v in items),checks=sum(v['checks'] for v in items),
            hits=sum(v['hits'] for v in items),tx=sum(x['a']+x['b'] for x in rows),
            wrong_mode=sum(v['replay']!=k for v in items),unknown_tx=sum(bool(x.get('unknown_tx')) for x in rows))
    return r
if __name__=='__main__':
    r=verify(analysis(sys.argv[1],int(sys.argv[2])))
    from statistics import mean
    rig=[v for v in map(json.loads,Path(sys.argv[1]).read_text().splitlines()) if r['start']<=v[0]<=r['end']]
    r['field_uT']=[mean(v[-1][j][2] for v in rig if v[-1][j][2]>0) for j in (0,1)]
    r['mag_blank']=[sum(not v[-1][j][2] for v in rig) for j in (0,1)]
    r['vibration_mg']=mean(v[6][1] for v in rig)
    path=Path(sys.argv[3]);path.write_text(json.dumps(r,indent=1))
    archive(r,path)
    print({k:r[k] for k in ['cycles','full','both','confirmed','extra','fifo','mixed','leader','valid_static','modes']})
