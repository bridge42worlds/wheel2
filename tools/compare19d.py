"""Compare assigned modes, permuting labels within each independent run."""
from pathlib import Path
import sys,json
import numpy as np
from series19d import summary
def compare(runs,strict=False):
    rng=np.random.default_rng(19012)
    perm=np.zeros(20000)
    results=[]
    for run in runs:
        rows=[r for r in run['rows'] if r['g'] is not None and r['kind'] in (0,1) and
              (not strict or (r['votes']==12 and r['a'] and r['b'] and not r['other'] and not r['mixed']))]
        x=np.array([r['g'] for r in rows])
        k=np.array([r['kind'] for r in rows])
        assert set(k)=={0,1}
        n=sum(k==0)
        fresh,control=x[k==0].mean(),x[k==1].mean()
        results.append(dict(fresh_n=int(n),control_n=len(rows)-int(n),fresh_g=fresh,control_g=control,
                            delta_ug=(fresh-control)*1e6))
        draws=rng.permuted(np.broadcast_to(x,(len(perm),len(x))),axis=1)
        perm+=(draws[:,:n].mean(axis=1)-draws[:,n:].mean(axis=1))*1e6/len(runs)
    delta=np.mean([r['delta_ug'] for r in results])
    return dict(runs=results,mean_delta_ug=delta,
        null_95_ug=np.quantile(perm,[.025,.975]).tolist(),
        p_two_sided=(1+int((np.abs(perm)>=abs(delta)).sum()))/(len(perm)+1))
def archive(run,path):
    c=[[r['cycle'],r['a'],r['b'],r['votes']==12,r['reports'],r['votes'],r['other'],-1 if r['mixed'] else r['kind']] for r in run['rows']]
    d=dict(age=999,nodes=list(range(12)),cycles=c)
    html=Path('tools/batch19_live.html').read_text(encoding='utf8')
    html=html.replace("await (await fetch('/data')).json()",json.dumps(d)).replace("setTimeout(update,1200)","").replace("Нет свежих данных · архив","Рабочий участок · 19 декабря").replace('за последние общие циклы, до 30','за рабочий участок')
    Path(path).with_suffix('.html').write_text(html,encoding='utf8')
    Path('docs/series19d_latest.json').write_text(json.dumps(dict(group=dict(cycles=c))))
if __name__=='__main__':
    runs=[]
    for path in sys.argv[1:]:
        run=json.loads(Path(path).read_text())
        archive(run,path)
        if any(r['kind'] for r in run['rows']):runs.append(run)
    if runs:
        modes={k:summary([x for r in runs for x in r['rows'] if x['kind']==k]) for k in (0,1)}
        for v in modes.values():v.pop('gaps')
        result=dict(modes=modes,primary=compare(runs),strict=compare(runs,True))
        Path('docs/series19d_comparison.json').write_text(json.dumps(result,indent=2))
        print(result['primary'])
