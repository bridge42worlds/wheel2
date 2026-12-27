"""Replay only the two archived 2026-12-27 air1 runs from the local dataset."""
import sys, json, csv, math
from pathlib import Path
from collections import Counter
import numpy as np
root=Path(__file__).resolve().parents[1]
out=root/'data/threshold-experiments/analysis-68'
out.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(root/'server'))
from bmi_cal import decode
def save(file,rows):
 with (out/(file+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:csv.writer(f).writerows(rows)
pr=[n for n in range(2,616) if all(n%d for d in range(2,math.isqrt(n)+1))]
freq=[['run','prime','total','intervals','max_boards','22','25','23','26','27','28']]
win=[['run','place','agent','channel','hits','turns','median_min_g','p95_min_g']]
tab=[['run','index','n','unique','shared6','static_sd_mg','static_peak_mg','22','25','23','26','27','28']]
raw=[['run','agent','channel_index','device_us','X','Y','Z','direct','neighbours']]
for j,rev in enumerate([1798390705,1798391025],1):
 d=out.parent/str(rev)
 s=json.loads((d/'summary.json').read_text())
 logs=list(map(json.loads,(root/s['prime_log']).open()))
 a=logs[0]['agents']
 ts=[r for r in logs if r['type']=='turn']
 full=[r for r in ts if r['complete']]
 v=Counter(x for r in ts for b in r['local'] if b for x in b)
 assert sum(v.values())==s['primes'] and set(v)<=set(pr)
 print(j,len(pr),set(pr)-set(v),v.most_common(10),[(p,v[p]) for p in pr if p>=580 or p==2])
 print('bins',[sum(v[p] for p in pr if i<=p<i+100) for i in range(0,601,100)])
 for p in pr:
  cnt=[[b.count(p) if b else 0 for b in r['local']] for r in ts]
  freq.append([j,p,v[p],sum(any(b) for b in cnt),max(sum(x>0 for x in b) for b in cnt),*np.sum(cnt,axis=0)])
 q=np.array([r['counts'] for r in full])
 print('board mean',q.mean(0).round(2),'full',q.sum(),q.sum(1).min(),q.sum(1).max(),q.sum(1).std())
 for c in json.loads((d/'windows.json').read_text())['channels']:
  win.append([j,*[c[k] for k in ['place','agent','channel','hits','turns']],*np.percentile(c['minima_g'],[50,95])])
  if c['place']==19:print('19',win[-1])
 idx=json.loads((d/'static8-index.json').read_text())
 assert all(u['i0']+u['n']==w['i0'] for u,w in zip(idx,idx[1:]))
 xyz=np.fromfile(d/'static8.bin',dtype='<i2').reshape(-1,3)/idx[0]['lsb']
 g=np.linalg.norm(xyz,axis=1)
 hz=idx[0]['hz']; mg=(g-np.median(g))*1000
 peak=np.argmax(abs(mg));print('static',g.mean(),mg.std(),peak/hz,mg[peak],np.percentile(abs(mg),[99,99.99]))
 stats=[]
 for r in ts:
  t=r['turn']; nums=[x for b in r['local'] if b for x in b]
  shared=sorted(set.intersection(*map(set,r['local']))) if r['complete'] else []
  part=mg[round((t-1)*hz*.882353):round(t*hz*.882353)]
  ok=len(part)>440
  tab.append([j,t,len(nums),len(set(nums)),str(shared) if r['complete'] else '',part.std() if ok else '',max(abs(part)) if ok else '',*r['counts']])
  if ok and r['complete']:stats.append([bool(shared),len(nums),part.std(),max(abs(part))])
  if shared or (peak/hz)//.882353==t-1:print(t,shared,len(nums),round(float(part.std()),3))
 z=np.array(stats);print('sd shared,other',*[np.mean(z[z[:,0]==i,2]) for i in [1,0]],'corr',np.corrcoef(z[:,1],z[:,2])[0,1])
 m=[[sum(1<<x for x in set(b)) for b in r['local']] for r in full]
 n=len(m);rng=np.random.default_rng(68);counts=[]
 for trial in range(5000):
  b,c,e,f,h=rng.choice(range(1,n),5,replace=False).tolist()
  counts.append(sum(bool(row[0]&m[(i+b)%n][1]&m[(i+c)%n][2]&m[(i+e)%n][3]&m[(i+f)%n][4]&m[(i+h)%n][5]) for i,row in enumerate(m)))
 print('null',np.mean(counts),np.percentile(counts,[2.5,97.5]),np.mean(np.array(counts)>=sum(bool(r['shared6']) for r in full)))
 start=idx[0]['t']; end=start+len(g)/hz
 seen=set();direct=Counter();near=Counter();hits={}
 for line in (root/'data/raw/2026-12-27.jsonl').open('rb'):
  if b'threshold' not in line and b'\\"bc\\"' not in line:continue
  l=json.loads(line)
  if not start-2<l['rx']<end+6:continue
  p=json.loads(l['raw']);u=p.get('id')
  if u not in a:continue
  if p.get('run')==rev and p.get('radio',[0])[0]==rev:hits[u]=(p['done'],sum(p['hits']))
  if not (start+2<l['rx']<end-1 and p.get('bc')):continue
  for frame,_,_ in decode(p['bc'])[2]:
   for i,(t,*axes) in enumerate(frame):
    if (u,i,t) in seen or sum(x*x for x in axes)*10000>=(15*4096)**2:continue
    seen.add((u,i,t)); ns=list(map(abs,axes))
    dr=[x for x in ns if x in pr];nb=[x+d for x in ns if x%2==0 for d in [-1,1] if x+d in pr]
    direct.update(dr);near.update(nb);raw.append([j,u,i,t,*axes,str(dr),str(nb)])
 print('xyz',len(seen),direct.total(),near.total(),hits)
for file,rows in [('frequencies',freq),('windows',win),('intervals',tab),('xyz',raw)]:save(file,rows)
