"""Summarise the register and FIFO checks for mpu24-net6."""
import json,sys
from pathlib import Path

def read(path):
    rows={}
    with open(path,encoding='utf8') as f:
        for line in f:
            if 'mpu24-net6' not in line: continue
            try: p=json.loads(json.loads(line)['raw'])
            except (ValueError,KeyError):continue
            if p.get('id')==24 and 'diag' in p:
                rows[p['row']]={k:p[k] for k in ('reg','diag')}
    return dict(sorted(rows.items()))

def report(rows):
    result=[]
    for i,data in rows.items():
        cfg=data['reg']
        r=data['diag']
        assert len(r)==4 and all(x[0]==1 and x[16] and x[17] for x in r), (i,cfg,r)
        rates=[round(1e6*(x[14]/x[17]-x[12]/x[16])/(x[15]/x[17]-x[13]/x[16])) for x in r]
        repeated=sum(x[10] for x in r)/sum(x[9] for x in r)
        low=lambda k:sorted(set(v&-v for x in r for v in x[k:k+3]))
        print(i,cfg,rates,'repeat%',round(100*repeated,1),'LSB',low(1),low(4),'odd reg/fifo',sum(x[7] for x in r),sum(x[8] for x in r),'skip',sum(x[11] for x in r),'words',3*sum(x[12]+x[14] for x in r))
        result.append(rates)
    return result

if __name__=='__main__':
    rows=read(sys.argv[1])
    print(len(rows),'modes')
    report(rows)
    if len(sys.argv)>2 and len(rows)==9:
        Path(sys.argv[2]).write_text(json.dumps(rows,indent=2)+'\n')
