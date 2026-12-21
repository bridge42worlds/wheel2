"""Extract a directed RSSI matrix from common ten-second intervals, no live equipment."""
from pathlib import Path
from collections import defaultdict
from statistics import median
import json
root=Path(__file__).resolve().parents[1]
ids=[3,5,6,11,12,14,15,16,17,18,19,20]
def extract(src):
    bins=defaultdict(dict)
    with src.open("rb") as stream:
        for line in stream:
            if b'nbr' not in line:continue
            event=json.loads(line)
            p=json.loads(event['raw'])
            dest=p.get('id')
            if p.get('type')!='nbr' or dest not in ids:continue
            row={s:r for s,r,age,*_ in p.get('nb',[]) if s in ids and s!=dest and -127<=r<=127 and 0<=age<=5}
            if row:bins[int(event['rx']//10)][dest]=row
    common=[v for v in bins.values() if len(v)==len(ids)]
    if not common:raise ValueError('no shared intervals')
    pairs=[]
    for dst in ids:
        for src in ids:
            if dst==src:continue
            values=[b[dst][src] for b in common if src in b[dst]]
            valid=[r for r in values if r<0]
            if values:pairs.append([dst,src,median(valid) if valid else None,len(values),len(valid)])
    return dict(intervals=len(common),pairs=pairs)
if __name__=='__main__':
    raw=root/'data/raw/2026-12-19.jsonl'
    result=extract(raw)
    print(result['intervals'],len(result['pairs']),sorted(result['pairs'],key=lambda x:x[2] or 0)[:6])
    (root/'docs/radio_links19.json').write_text(json.dumps(result,indent=1)+'\n',encoding='ascii')
