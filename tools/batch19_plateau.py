import json,sys
from pathlib import Path
from statistics import mean
from batch19_report import report

def stable(path):
    rows=[]
    with open(path,encoding='utf8') as f:
        for line in f:
            r=json.loads(line)
            if r[1]==0 and r[2]>=5:
                if r[2]==5: rows=[]
                rows.append(r)
    if [r[2] for r in rows]!=list(range(5,33)):
        raise ValueError('Incomplete plateau')
    a,b=rows[0][0],rows[-1][0]
    raw=Path('data/raw/2026-12-19.jsonl')
    result=report(raw,[6,14],a,b)
    result.update(start=a,end=b,seconds=b-a,static_g=mean(r[6][0] for r in rows),
        vibration_mg=mean(r[6][1] for r in rows),
        rpm=[mean(r[3][i] for r in rows) for i in range(2)],
        coil_mA=[mean(r[-1][i][1] for r in rows) for i in range(2)],
        field_zero_reports=[sum(r[-1][i][2]==0 for r in rows) for i in range(2)],
        field_nonzero_uT=[mean(v) if v else None for v in
                          ([r[-1][i][2] for r in rows if r[-1][i][2]>0] for i in range(2))])
    return result

if __name__=='__main__':
    for p in sys.argv[1:]:
        r=stable(p)
        print(p,round(r['start'],3), round(r['seconds'],2), round(r['static_g'],6),r['exchange'],r['reused_sequences'])
        print([(i,x['windows'],round(x['power'],1),round(x['hits'],1)) for i,x in r['agents'].items()],r['invalid_windows_or_fragments'],r.get('finish_spread_us_median'))
