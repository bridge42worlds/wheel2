"""Independent 128 Hz stationary BMI160 cells. All axes remain signed."""
import csv
import tempfile
import math
import threading
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
import numpy as np

CHANNELS = ('A68','B68','A69','B69')
NAMES = ('За объёмом','Внизу между колёсами','В плоскости колеса','Дальний контроль')
WIRE = np.dtype([('mask','u1'),('s',[('dt','<u2'),('xyz','<i2',3)],4)])
FRAME = np.dtype([('rx','<f8'),('boot','<u4'),('seq','<u4'),('group','<u4'),('off','<i8'),
                  ('base','<i8'),('tx','<i8'),('lost','<u4'),('f',WIRE)])
LSB = 16384
HZ = 128

def decode(p,rx):
    if p.get('fw')!='bmi-static4' or p.get('type')!='s4xyz':
        raise ValueError('static profile')
    for key in ('id','boot','i0','lost','group','base','tx','off'):
        n=p.get(key)
        if type(n)!=int or not (-(1<<53) if key=='off' else 0)<=n<(1<<53 if key in ('base','tx','off') else 1<<32):
            raise ValueError(key)
    if not 0<p['id']<=65535 or p['tx']<p['base'] or not p['group'] and p['off']:
        raise ValueError('static clock')
    wire=np.frombuffer(bytes.fromhex(p['data']),WIRE)
    if not 1<=len(wire)<=16 or (wire['mask']>15).any():
        raise ValueError('static count')
    times=wire['s']['dt'].astype(np.int64).ravel()*8
    if times[0] or np.any(np.diff(times)<0) or times[-1]>p['tx']-p['base']+4:
        raise ValueError('static timestamps')
    data=np.empty(len(wire),FRAME)
    for key in ('boot','group','off','tx','base','lost'):
        data[key]=p[key]
    data['rx']=rx
    data['seq']=np.arange(len(wire))+p['i0']
    data['f']=wire
    return data

def local(data,ch):
    return data['base']+data['f']['s']['dt'][:,ch].astype(np.int64)*8

def plot(t,xyz,lsb):
    # Never fill a missing sample for spectral analysis. Resample jitter only.
    if len(t)<2 or t[-1]-t[0]<3.96:return None
    hz=(len(t)-1)/(t[-1]-t[0])
    if hz<122 or np.min(np.diff(t))<=0 or np.max(np.diff(t))>2.4/hz:return None
    n=round(hz*4)
    if len(t)<n-3:return None
    grid=t[-1]+(np.arange(n)-n+1)*4/n
    g=np.stack([np.interp(grid,t,x) for x in xyz.T],axis=1)/lsb
    dc=g.mean(axis=0)
    y=(g-dc)*1000
    window=np.hanning(n)
    spec=2*np.abs(np.fft.rfft(y*window[:,None],axis=0))[:241]/window.sum()
    spec[0]=0
    # Peak envelope retains short excursions in each of 128 display bins.
    bins=np.array_split(y,128)
    wave=np.stack([[z.min(axis=0),z.max(axis=0)] for z in bins]).reshape(-1,3)
    return dict(g=round(float(np.linalg.norm(g,axis=1).mean()),6),dc=dc.round(6).tolist(),
                hz=round(hz,2),fft=spec.T.round(4).tolist(),wave=wave.T.round(4).tolist(),
                rms=y.std(axis=0).round(4).tolist(),rails=int((np.abs(xyz.astype('i4'))>=32767).any(axis=1).sum()))

def primary(watch,mac,now):
    if not watch or not mac:return None
    with watch.lock:
        s=watch.sensors.get(mac)
        if not s or not s.head or now-s.last_rx>3:return None
        hz=s.fs or s.hz
        n=round(hz*4)
        ix=np.arange(s.head-n,s.head)%s.cap
        if not s.ok[ix].all():return None
        xyz=s.buf[ix].copy()
        lsb=s.lsb
    return plot(np.arange(n)/hz,xyz,lsb)

class Recorder:
    def __init__(self):
        self.lock=threading.Lock()
        self.cells={}
        self.sent={}
    def take(self,root,p,rx):
        data=decode(p,rx)
        agent=p['id']
        ack=f"S4ACK {agent} {p['boot']} {p['i0']}".encode()
        with self.lock:
            key=(agent,p['boot'])
            if self.sent.get(key,-1)>=p['i0']:return ack
            folder=Path(root)/'static-four'/datetime.fromtimestamp(rx).strftime('%Y-%m-%d')
            folder.mkdir(parents=True,exist_ok=True)
            with (folder/f'{agent}.bin').open('ab') as f:
                f.write(data.tobytes())
            self.sent[key]=int(data['seq'][-1])
            buf=self.cells.setdefault(agent,deque(maxlen=96))
            if buf and (buf[-1]['boot'][0]!=p['boot'] or buf[-1]['seq'][-1]+1!=p['i0']):buf.clear()
            buf.append(data)
        return ack

    def snapshot(self,now,groups):
        with self.lock:
            cells={a:list(q) for a,q in self.cells.items() if q}
        result=[]
        for a,blocks in cells.items():
            data=np.concatenate(blocks)
            last=data[-1]
            age=now-last['rx']+(last['tx']-last['base'])/1e6
            active=age<3
            plots=[]
            for i in range(4):
                t=local(data,i)/1e6
                ok=(data['f']['mask']&(1<<i))!=0
                ix=t>t[-1]-4.02
                plots.append(plot(t[ix],data['f']['s']['xyz'][ix,i],LSB) if active and ok[ix].all() else None)
            names=next((x['names'] for x in groups if x['kind']=='bmi' and x['agent']==a),NAMES)
            result.append(dict(agent=a,names=names,live=bool(active),mask=int(last['f']['mask']) if active else 0,
                               group=int(last['group']) if active else 0,lost=int(last['lost']),plots=plots))
        return result

def export(root,folder,info):
    start,end=info['capture_start'],info['capture_end']
    group,epoch=info.get('clock_group'),info.get('epoch_us')
    day=datetime.fromtimestamp(start).date()
    files={}
    while day<=datetime.fromtimestamp(end+10).date():
        for path in (Path(root)/'static-four'/str(day)).glob('*.bin'):
            files.setdefault(int(path.stem),[]).append(path)
        day+=timedelta(days=1)
    summary={}
    for agent,paths in files.items():
        counts=[0]*4
        sync=[0]*4
        missing=[0]*4
        gaps=restarts=0
        previous=None
        names=info.get('static_names',{}).get(str(agent),NAMES)
        path=folder/f'static4-{agent}.csv'
        with tempfile.NamedTemporaryFile('w',dir=folder,delete=False,encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow('t_server,us_from_start,agent,channel,position,boot,seq,local_us,clock10_us,group,sync,valid,X,Y,Z,lsb'.split(','))
            for src in paths:
                count=src.stat().st_size//FRAME.itemsize
                if not count:continue
                frames=np.memmap(src,mode='r',dtype=FRAME,shape=(count,))
                frames=frames[(frames['rx']>=start-5)&(frames['rx']<=end+10)]
                for row in frames:
                    aligned=bool(group and epoch and group==row['group'])
                    any_row=False
                    for i,ch in enumerate(CHANNELS):
                        v=row['f']['s'][i]
                        us=int(row['base'])+int(v['dt'])*8
                        master=us+int(row['off']) if row['group'] else None
                        delta=master-epoch if aligned else round((row['rx']-start)*1e6)+us-int(row['tx'])
                        if not 0<=delta<round((end-start)*1e6):continue
                        valid=bool(int(row['f']['mask'])&(1<<i))
                        any_row=True
                        counts[i]+=int(valid)
                        sync[i]+=int(valid and aligned)
                        missing[i]+=int(not valid)
                        writer.writerow([f'{start+delta/1e6:.6f}',delta,agent,ch,names[i],row['boot'],row['seq'],us,
                                         master,row['group'],int(aligned),int(valid),
                                         *(v['xyz'] if valid else ['','','']),LSB])
                    if any_row:
                        if previous:
                            if previous[0]!=row['boot']:restarts+=1
                            else:gaps+=max(0,int(row['seq'])-previous[1]-1)
                        previous=(row['boot'],int(row['seq']))
        if previous:
            Path(f.name).replace(path)
            summary[str(agent)]=dict(samples=counts,synced=sync,invalid=missing,gaps=gaps,restarts=restarts,names=names)
        else:Path(f.name).unlink()
    return summary
