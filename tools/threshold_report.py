import json,csv,math,datetime,sys,statistics
from pathlib import Path
import numpy as np
from bmi_top_scan import analyse
from bmi_capture import export_capture
import static_four

def export_sources(meta):
 info=json.loads(meta.read_text())
 rev=info['revision']
 folder=Path('data/threshold-experiments')/str(rev)
 pr=next(Path('data/bmi-primes').glob(f'*-{rev}.jsonl'))
 records=[json.loads(line) for line in pr.read_text().splitlines()]
 return export_capture(folder,info,records)

def export(meta):
 info=json.loads(meta.read_text()); rev=info['revision'];a=info['capture_start'];b=info['capture_end'];day=datetime.datetime.fromtimestamp(a).strftime('%Y-%m-%d')
 folder=Path('data/threshold-experiments')/str(rev);folder.mkdir(exist_ok=True,parents=True)
 raw=Path('data/raw')/(day+'.jsonl')
 rr=analyse(raw,[dict(start=a,end=b,rpm=info.get('rpm',68))],.15,info.get('wheel',1))[0]
 (folder/'windows.json').write_text(json.dumps(rr,indent=1),encoding='utf8')
 with (folder/'windows.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.writer(f);w.writerow(['Место','Агент','Канал','Попадания','Обороты','Полная запись'])
  for c in rr['channels']:w.writerow([c[k] for k in ('place','agent','channel','hits','turns','complete')])
 base=Path('data/accel')/day/'68ee8f5032f4';offset=0;rows=[];last=None;gaps=0
 with base.with_suffix('.bin').open('rb') as src,base.with_suffix('.idx.jsonl').open() as idx,(folder/'static8.bin').open('wb') as dest:
  for line in idx:
   p=json.loads(line);n=p['n']
   if p['rx']<a-3 or p['rx']>b+3:offset+=6*n;continue
   start=p['rx']-(p['ms']-p['mms'])/1000+(p['i0']-p['mi'])/p['hz']
   l=max(0,math.ceil((a-start)*p['hz']));h=min(n,math.ceil((b-start)*p['hz']))
   if h>l:
    src.seek(offset+6*l);data=src.read(6*(h-l));assert len(data)==6*(h-l);dest.write(data)
    if last is not None:gaps+=max(0,p['i0']+l-last)
    last=p['i0']+h
    rows.append(dict(i0=p['i0']+l,n=h-l,t=start+l/p['hz'],hz=p['hz'],lsb=p['lsb']))
   offset+=6*n
 (folder/'static8-index.json').write_text(json.dumps(rows),encoding='utf8')
 pr=next(Path('data/bmi-primes').glob(f'*-{rev}.jsonl'))
 records=[json.loads(x) for x in pr.read_text().splitlines()];turns=[r for r in records if r['type']=='turn']
 vals=[x for r in turns for batch in r['local'] if batch is not None for x in batch]
 assert all(x>1 and not any(x%i==0 for i in range(2,math.isqrt(x)+1)) for x in set(vals))
 boards={}
 for line in raw.open('rb'):
  if b'threshold' not in line:continue
  p=json.loads(json.loads(line)['raw'])
  if p.get('run')==rev and p.get('radio',[0])[0]==rev:boards[p['id']]=p
 ch=rr['channels'];summary=dict(revision=rev,period_rpm=statistics.median(c['measured_rpm'] for c in ch if c.get('measured_rpm')),every=sum(c['complete'] and c['hits']==c['turns'] for c in ch),place19=ch[18]['hits'],turns19=ch[18]['turns'],tables=len(turns),complete=sum(r['complete'] for r in turns),primes=len(vals),distinct=len(set(vals)),radio={i:p['radio'] for i,p in boards.items()},bad={i:p['bad'] for i,p in boards.items()},static_samples=sum(p['n'] for p in rows),static_missing=gaps,prime_log=str(pr))
 summary['shared']=sum(bool(r.get('shared6')) for r in turns if r['complete'])
 summary['empty_lists']=sum(lst==[] for r in turns for lst in r['local'])
 summary['capture']=export_capture(folder,info,records)
 summary['static_four']=static_four.export('data',folder,info)
 summary['static_silent']=sorted(set(info.get('static_names',{}))-set(summary['static_four']))
 summary['static_expected']=round((info['capture_end']-info['capture_start'])*static_four.HZ)
 (folder/'summary.json').write_text(json.dumps(summary,indent=1),encoding='utf8');print(summary);return summary
if __name__=='__main__':
 if '--sources-only' in sys.argv[2:]: print(export_sources(Path(sys.argv[1])))
 else: export(Path(sys.argv[1]))
