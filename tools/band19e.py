"""Exploratory sensitivity to 39–43 Hz vibration. Does not change the assigned-mode comparison."""
import json,sys
from pathlib import Path
import numpy as np
from compare19d import compare
def bands(run):
    p=next(Path('data/accel/2026-12-19').glob('*.bin'))
    offset=0;times=[];off=None
    for l in p.with_suffix('.idx.jsonl').open():
        try:x=json.loads(l)
        except ValueError:break
        n=x['n']
        if run['start']-1<x['rx']<run['end']+2:
            if off is None:off=offset
            times.append(x['rx']+(np.arange(n)+1-n)/x['hz'])
        offset+=n
    t=np.concatenate(times)
    with p.open('rb') as f:
        f.seek(off*6)
        data=np.frombuffer(f.read(len(t)*6),'<i2').reshape(-1,3)/16
    for row in run['rows']:
        if row['g'] is None:continue
        i,j=np.searchsorted(t,[row['rx'],row['rx']+.8])
        a=data[i:j]
        w=a-a.mean(0)
        spec=np.linalg.norm(np.fft.rfft(w,axis=0),axis=1)**2
        hz=np.fft.rfftfreq(len(w),1/504)
        row['vib']=round(float(np.linalg.norm(w.std(0))),3)
        row['v41']=round(float((2*spec[(hz>=39)&(hz<=43)].sum())**.5/len(w)),3)
if __name__=='__main__':
    runs=[json.loads(Path(p).read_text()) for p in sys.argv[1:]]
    for run in runs:bands(run)
    values=[x['v41'] for r in runs for x in r['rows'] if 'v41' in x]
    threshold=np.quantile(values,.9)
    filtered=[dict(rows=[x for x in r['rows'] if 'v41' in x and x['v41']<=threshold]) for r in runs]
    res=compare(filtered)
    print(len(values),round(float(threshold),2),round(max(values),2),round(float(res['mean_delta_ug']),2),round(float(res['p_two_sided']),3))
    Path('docs/band19e.json').write_text(json.dumps(dict(threshold=threshold,result=res,
        series=[[[x['rx'],x['v41'],x['vib']] for x in r['rows'] if 'v41' in x] for r in runs]),indent=1))
