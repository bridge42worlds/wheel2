"""Summarize the two predeclared main runs only. Rows are keyed by leader assignment."""
from pathlib import Path
import sys,json
from compare19d import compare

def pool(runs):
    rr=[x for r in runs for x in r['rows']]
    assert all(x['leader'] and x['kind'] in (0,1) for x in rr)
    res={'primary':compare(runs)}
    for label in ['verified','around']:
        subset=[dict(rows=[dict(x,g=x['around_g'] if label=='around' else x['g']) for x in run['rows']
                    if label=='around' or x['verified']]) for run in runs]
        res[label]=compare(subset)
    res['modes']={}
    for k in ['0','1']:
        assigned=[x for x in rr if str(x['kind'])==k]
        totals={key:sum(r['modes'][k][key] for r in runs) for key in runs[0]['modes'][k]}
        totals.update(verified_g=sum(x['verified'] and x['g'] is not None for x in assigned),
                      both=sum(bool(x['a'] and x['b']) for x in assigned),
                      confirmed=sum(bool(x['a'] and x['b'] and x['votes']==12) for x in assigned))
        res['modes'][k]=totals
    res['actual']={}
    for ctrl in [0,1]:
        observed=[v for r in rr for v in r['audit'].values() if v['replay']==ctrl]
        res['actual'][ctrl]=dict(windows=len(observed),checks=sum(x['checks'] for x in observed),
            hits=sum(x['hits'] for x in observed),raw_values=sum(3*x['n'] for x in observed),
            complete=sum(x['raw_complete'] for x in observed))
    res['both']=sum(bool(x['a'] and x['b']) for x in rr)
    res['confirmed']=sum(bool(x['a'] and x['b'] and x['votes']==12) for x in rr)
    res['verified_count']=sum(x['verified'] for x in rr)
    res['total']=len(rr)
    res['seconds']=sum(r['end']-r['start'] for r in runs)
    return res
if __name__=='__main__':
    res=pool([json.loads(Path(p).read_text()) for p in sys.argv[1:]])
    Path('docs/result19e.json').write_text(json.dumps(res,indent=2))
    print(res['actual'],res['total'],res['both'],res['confirmed'],res['verified_count'],round(res['seconds'],2))
    for k in ['primary','verified','around']:
        r=res[k]
        print(k,[round(x['delta_ug'],2) for x in r['runs']],round(r['mean_delta_ug'],3),round(r['p_two_sided'],4))
