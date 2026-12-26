"""Passive, bounded BMI160 soak report. Reads monitor logs only, sends no commands."""
import argparse
import datetime as dt
import json
from pathlib import Path
import sys
import time
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'server'))
from bmi_cal import decode


def trend(x, y, span=.5):
    # Guard against division by quantization noise and very small samples.
    x, y = np.array(x), np.array(y)
    if len(x) < 12 or np.ptp(x) < span or np.std(y) < 1e-10:
        return None
    return dict(r=round(float(np.corrcoef(x,y)[0,1]),3),
                slope_per_C=round(float(np.polyfit(x,y,1)[0]),4))


class Board:
    def __init__(self):
        self.tel = {}
        self.packets = []
        self.blocks = []
        self.buf = []
        self.prev = None
        self.max_gap = self.gaps = self.frames = self.restarts = self.lost = 0
        self.out_of_order = 0

    def take(self, rx, p):
        if p['type']=='tel':
            self.tel[p['seq']] = (p.get('temp'),p.get('cid'))
            return
        if p['type']!='p3' or 'bc' not in p:
            return
        mask, err, rows = decode(p['bc'])
        if self.packets:
            last = self.packets[-1]
            if p['ms'] < last['ms']-3000:
                self.restarts += 1
                self.buf.clear()
                self.prev = None
            elif p['seq']<=last['seq']:
                self.out_of_order += 1
                return
            else:
                self.lost += p['seq']-last['seq']-1
        bt = p.get('bt') or []
        valid = len(bt)==4 and all(type(v) is int and -32768<v<32768 for v in bt)
        esp,cid = self.tel.pop(p['seq'], (None,None))
        if len(self.tel)>10:
            self.tel.clear()
        self.packets.append(dict(rx=rx,ms=p['ms'],seq=p['seq'],group=p['bc'][3],cid=cid,
            offset=p['bc'][4],bad=mask!=15,err=err,bte=p.get('bte',0),missing=not valid,esp=esp))
        if not valid or mask!=15:
            self.buf.clear()
        for points,_,_ in rows:
            t = points[0][0]
            if self.prev is not None:
                delta = t-self.prev
                if delta<30000:  # same FIFO frame, encoded relative to another packet base
                    continue
                self.max_gap = max(self.max_gap,delta)
                if delta>93750:
                    self.gaps += 1
                    self.buf.clear()
            self.frames += 1
            self.prev = t
            if not valid or mask!=15:
                continue
            self.buf.append((points,bt))
            if len(self.buf)==160:
                a = np.array([v for v,_ in self.buf])[:,:,1:]/4096
                temps = 23+np.mean([v for _,v in self.buf],axis=0)/512
                self.blocks.append((temps,a.mean(axis=0),a.std(axis=0),rx))
                self.buf.clear()

    def report(self):
        p = self.packets
        if not p:
            return dict(packets=0)
        esp = [v['esp'] for v in p if v['esp'] is not None]
        out = dict(packets=len(p),first_rx=p[0]['rx'],last_rx=p[-1]['rx'],
                   seconds=round(p[-1]['rx']-p[0]['rx'],1),frames=self.frames,
                   max_gap_us=self.max_gap,gaps=self.gaps,restarts=self.restarts,
                   lost_seq=self.lost,out_of_order=self.out_of_order,
                   mask_fail=sum(v['bad'] for v in p),missing_bt=sum(v['missing'] for v in p),
                   max_errors={k:max(v[k] for v in p) for k in ('err','bte')},
                   esp_C=[min(esp),max(esp)] if esp else None,
                   blocks=len(self.blocks),sensors=[])
        if not self.blocks:
            return out
        temps,xyz,std,_ = map(np.asarray,zip(*self.blocks))
        for i in range(4):
            # Only stationary blocks at the initial orientation.
            still = (std[:,i].max(axis=1)<.015)
            if not still.any():
                out['sensors'].append(None)
                continue
            same = still & (np.linalg.norm(xyz[:,i]-xyz[still,i][0],axis=1)<.04)
            g = np.linalg.norm(xyz[same,i],axis=1)
            noise = np.linalg.norm(std[same,i],axis=1)*1000
            t = temps[same,i]
            out['sensors'].append(dict(blocks=len(g),temp_C=[round(t.min(),3),round(t.max(),3)],
                mean_g=round(g.mean(),5),range_mg=round(np.ptp(g)*1000,3),
                noise_xyz_mg=round(float(np.median(noise)),3),
                norm_mg_vs_temp=trend(t,1000*g),noise_mg_vs_temp=trend(t,noise)))
        return out


def sync(boards):
    # vid identifies membership, not a clock epoch. Split on configuration
    # changes and on a master reboot even if membership and cid are identical.
    ids = set.intersection(*[{(p['group'],p['cid']) for p in b.packets if p['group']}
                             for b in boards.values()])
    result = {}
    for group,cid in sorted(ids,key=str):
        selected = {i:[p for p in b.packets if (p['group'],p['cid'])==(group,cid)]
                    for i,b in boards.items()}
        cuts = []
        for packets in selected.values():
            cuts.extend((a['rx']+b['rx'])/2 for a,b in zip(packets,packets[1:])
                        if b['rx']-a['rx']>5 or abs(b['offset']-a['offset'])>50000)
        edges = [float('-inf'),*sorted(set(cuts)),float('inf')]
        for left,right in zip(edges,edges[1:]):
            series = {i:[p for p in seq if left<=p['rx']<right] for i,seq in selected.items()}
            if not all(series.values()):
                continue
            stamp = min(v[0]['rx'] for v in series.values())
            key = f"{group}-{cid}-{stamp:.3f}"
            window_stats(boards,series,group,cid,key,result)
    return result


def window_stats(boards,series,group,cid,key,result):
    lo = max(s[0]['rx'] for s in series.values())+3
    hi = min(s[-1]['rx'] for s in series.values())
    if hi-lo<5:
        return
    stats = {}
    for i,b in boards.items():
        window = [p for p in b.packets if lo<=p['rx']<=hi]
        ok = [p for p in window if p['group']==group and p['cid']==cid]
        if len(ok)<2:
            continue
        x = np.array([p['ms'] for p in ok])/1000
        y = np.array([p['offset'] for p in ok])
        pairs = []
        for j in range(0,len(ok)-10,10):
            rows=ok[j:j+11]
            if any(p['esp'] is None for p in rows) or rows[-1]['seq']-rows[0]['seq']!=10:
                continue
            pairs.append((np.mean([p['esp'] for p in rows]),np.polyfit(x[j:j+11],y[j:j+11],1)[0]))
        stats[i]=dict(packets=len(window),tagged=len(ok),missing_seq=window[-1]['seq']-window[0]['seq']+1-len(window),
            max_delta_us=int(abs(np.diff(y)).max()),relative_ppm=round(float(np.polyfit(x,y,1)[0]),3),
            ppm_vs_esp=trend(*zip(*pairs)) if pairs else None)
    result[key]=dict(group=group,cid=cid,first_rx=lo,last_rx=hi,seconds=round(hi-lo,1),boards=stats)



def run():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--start',type=float,required=True)
    ap.add_argument('--hours',type=float,default=4)
    ap.add_argument('--ids',type=int,nargs='+',default=[25,22,23])
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--follow',action='store_true')
    args=ap.parse_args()
    boards={i:Board() for i in args.ids}
    end=args.start+args.hours*3600
    offsets={}
    errors=0
    args.out.parent.mkdir(parents=True,exist_ok=True)
    while True:
        now=time.time()
        day=dt.date.fromtimestamp(args.start)
        while day<=dt.date.fromtimestamp(min(now,end)):
            path=ROOT/'data'/'raw'/(day.isoformat()+'.jsonl')
            day+=dt.timedelta(days=1)
            if not path.exists():
                continue
            with path.open('rb') as f:
                f.seek(offsets.get(path,0))
                for line in f:
                    if not line.endswith(b'\n'):
                        break
                    offsets[path]=f.tell()
                    if b'bmi-cal2' not in line:
                        continue
                    try:
                        row=json.loads(line)
                        if args.start<=row['rx']<end:
                            p=json.loads(row['raw'])
                            if p.get('id') in boards:
                                boards[p['id']].take(row['rx'],p)
                    except (ValueError,KeyError,TypeError,IndexError):
                        errors+=1
        result=dict(start=args.start,end=end,updated=now,elapsed=now>=end,parse_errors=errors,
                    boards={i:b.report() for i,b in boards.items()},sync=sync(boards))
        tmp=args.out.with_suffix('.tmp')
        tmp.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf8')
        tmp.replace(args.out)
        if not args.follow or now>=end:
            return
        time.sleep(min(60,end-now+1))


if __name__=='__main__':
    run()
