"""Independent 128 Hz BMI160, MPU and ICM stationary cells. All axes remain signed."""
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
PROFILES={'bmi-static4':'bmi','mpu-static2':'mpu','icm-static2':'icm'}
LABELS={'bmi':NAMES,'mpu':('MPU A','MPU B'),'icm':('ICM A','ICM B')}
PAIR=np.dtype([('mask','u1'),('s',[('dt','<u2'),('xyz','<i2',3)],2)])
WIRE = np.dtype([('mask','u1'),('s',[('dt','<u2'),('xyz','<i2',3)],4)])
FRAME = np.dtype([('rx','<f8'),('boot','<u4'),('seq','<u4'),('group','<u4'),('off','<i8'),
                  ('base','<i8'),('tx','<i8'),('lost','<u4'),('f',WIRE)])
LSB = 16384
HZ = 128

def decode(p,rx):
    if p.get('fw') not in PROFILES or p.get('type')!='s4xyz':
        raise ValueError('static profile')
    for key in ('id','boot','i0','lost','group','base','tx','off'):
        n=p.get(key)
        if type(n)!=int or not (-(1<<53) if key=='off' else 0)<=n<(1<<53 if key in ('base','tx','off') else 1<<32):
            raise ValueError(key)
    if not 0<p['id']<=65535 or p['tx']<p['base'] or not p['group'] and p['off']:
        raise ValueError('static clock')
    pair=PROFILES[p['fw']]!='bmi'
    wire=np.frombuffer(bytes.fromhex(p['data']),PAIR if pair else WIRE)
    if not 1<=len(wire)<=16 or (wire['mask']>(3 if pair else 15)).any():
        raise ValueError('static count')
    times=wire['s']['dt'].astype(np.int64).ravel()*8
    if times[0] or np.any(np.diff(times)<0) or times[-1]>p['tx']-p['base']+4:
        raise ValueError('static timestamps')
    data=np.empty(len(wire),FRAME)
    for key in ('boot','group','off','tx','base','lost'):
        data[key]=p[key]
    data['rx']=rx
    data['seq']=np.arange(len(wire))+p['i0']
    if pair:
        data['f']=np.zeros(len(wire),WIRE)
        data['f']['mask']=wire['mask']
        data['f']['s'][:,:2]=wire['s']
    else:data['f']=wire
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
    g=np.column_stack((g,np.linalg.norm(g,axis=1)))
    dc=g.mean(axis=0)
    y=(g-dc)*1000
    window=np.hanning(n)
    spec=2*np.abs(np.fft.rfft(y*window[:,None],axis=0))[:241]/window.sum()
    spec[0]=0
    # Peak envelope retains short excursions in each of 128 display bins.
    bins=np.array_split(y,128)
    wave=np.stack([[z.min(axis=0),z.max(axis=0)] for z in bins]).reshape(-1,4)
    return dict(g=round(float(dc[3]),6),dc=dc.round(6).tolist(),
                hz=round(hz,2),fft=spec.T.round(4).tolist(),wave=wave.T.round(4).tolist(),
                rms=y.std(axis=0).round(4).tolist(),rails=int((np.abs(xyz.astype('i4'))>=32767).any(axis=1).sum()))

def primary(watch,mac,now,end=None):
    if not watch or not mac:return None
    with watch.lock:
        s=watch.sensors.get(mac)
        if not s or not s.head or now-s.last_rx>3:return None
        hz=s.fs or s.hz
        n=round(hz*4)
        back=0 if end is None else round((s.last_rx-end)*hz)
        if back<0 or n+back>s.cap:return None
        ix=np.arange(s.head-back-n,s.head-back)%s.cap
        if not s.ok[ix].all():return None
        xyz=s.buf[ix].copy()
        lsb=s.lsb
    return plot(np.arange(n)/hz,xyz,lsb)

class Recorder:
    def __init__(self):
        self.lock=threading.Lock()
        self.cells={}
        self.sent={}
        self.profiles={}
    def take(self,root,p,rx):
        data=decode(p,rx)
        agent=p['id']
        kind=PROFILES[p['fw']]
        ack=f"S4ACK {agent} {p['boot']} {p['i0']}".encode()
        with self.lock:
            key=(agent,p['boot'],kind)
            if self.sent.get(key,-1)>=p['i0']:return ack
            folder=Path(root)/'static-four'/datetime.fromtimestamp(rx).strftime('%Y-%m-%d')
            folder.mkdir(parents=True,exist_ok=True)
            filename=f'{agent}.bin' if kind=='bmi' else f'{agent}.{kind}.bin'
            with (folder/filename).open('ab') as f:
                f.write(data.tobytes())
            self.sent[key]=int(data['seq'][-1])
            buf=self.cells.setdefault(agent,deque(maxlen=6000))
            if buf and buf[-1]['boot'][0]!=p['boot']:buf.clear()
            if self.profiles.get(agent,(None,))[0]!=kind:buf.clear()
            chip=p.get('chip')
            if not isinstance(chip,list) or len(chip)!=2 or any(type(v)!=int or not 0<=v<=65535 for v in chip):chip=[]
            self.profiles[agent]=(kind,chip)
            buf.append(data)
        return ack

    def snapshot(self,now,groups,end=None):
        with self.lock:
            profiles=self.profiles.copy()
            cells={a:list(q)[-96:] for a,q in self.cells.items() if q}
        result=[]
        for a,blocks in cells.items():
            data=np.concatenate(blocks)
            last=data[-1]
            age=now-last['rx']+(last['tx']-last['base'])/1e6
            active=age<3
            plots=[]
            kind,chip=profiles[a]
            count=len(LABELS[kind])
            # Estimate server time using the lowest observed UDP delay.
            offset=np.min(data['rx']-data['tx']/1e6)
            for i in range(count):
                t=local(data,i)/1e6
                ok=(data['f']['mask']&(1<<i))!=0
                stop=t[-1] if end is None else end-offset
                ix=(t>stop-4.02)&(t<=stop)
                if stop>t[-1]+.012:plots.append(None);continue
                contiguous=np.all(np.diff(data['seq'][ix])==1)
                plots.append(plot(t[ix],data['f']['s']['xyz'][ix,i],LSB) if active and contiguous and ok[ix].all() else None)
            names=next((x['names'] for x in groups if x['kind']==kind and x['agent']==a),LABELS[kind])
            result.append(dict(agent=a,kind=kind,chip=chip,names=names,live=bool(active),mask=int(last['f']['mask']) if active else 0,
                               group=int(last['group']) if active else 0,lost=int(last['lost']),plots=plots))
        return result

def export(root,folder,info):
    start,end=info['capture_start'],info['capture_end']
    group,epoch=info.get('clock_group'),info.get('epoch_us')
    day=datetime.fromtimestamp(start).date()
    files={}
    while day<=datetime.fromtimestamp(end+10).date():
        for path in (Path(root)/'static-four'/str(day)).glob('*.bin'):
            parts=path.stem.split('.')
            if len(parts)>2 or not parts[0].isdecimal():continue
            kind=parts[1] if len(parts)>1 else 'bmi'
            if kind in LABELS:files.setdefault((int(parts[0]),kind),[]).append(path)
        day+=timedelta(days=1)
    summary={}
    for (agent,kind),paths in files.items():
        count_ch=len(LABELS[kind])
        counts=[0]*count_ch
        sync=[0]*count_ch
        missing=[0]*count_ch
        gaps=restarts=0
        previous=None
        names=info.get('static_names',{}).get(str(agent),LABELS[kind])
        if len(names)!=count_ch:names=LABELS[kind]
        path=folder/(f'static4-{agent}.csv' if kind=='bmi' else f'static-{kind}-{agent}.csv')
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
                    for i,ch in enumerate(CHANNELS if kind=='bmi' else ('A','B')):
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
            summary[str(agent)]=dict(kind=kind,samples=counts,synced=sync,invalid=missing,gaps=gaps,restarts=restarts,names=names)
        else:Path(f.name).unlink()
    return summary


def distribution(y,lsb):
    # Probability mass in equal-width bins. Never pass reconstructed FFT data here.
    xyz=y.astype(float)/lsb
    values=np.column_stack((xyz,np.linalg.norm(xyz,axis=1)))
    result=[]
    for v in values.T:
        mean=float(v.mean())
        sd=float(v.std())
        width=max(8*sd,2*float(np.max(np.abs(v-mean)))*1.01,5/lsb)
        n=max(1,min(41,int(np.sqrt(len(v)))|1,int(width*lsb)|1))
        counts,_=np.histogram(v,bins=n,range=(mean-width/2,mean+width/2))
        result.append(dict(mean=mean,sd=sd,width=width,counts=counts.tolist(),
                           minimum=float(v.min()),maximum=float(v.max())))
    return result


def windows(recorder,watch,master,now,seconds,end=None,measurement=None,selected=None):
    if seconds not in (.5,1,2,5,10):raise ValueError('Выберите 0,5 / 1 / 2 / 5 / 10 с')
    latest=math.floor((now-.55)*2)/2
    end=latest if end is None else float(end)
    if not latest-60+seconds<=end<=latest:raise ValueError('Снимок вне последней минуты')
    meta=measurement or {}
    start=meta.get('start')
    until=min(end,start+meta.get('elapsed',0)) if start else None
    if not start or until<=start or now-start>720:start=until=None
    keep=math.ceil(now-start)+5 if start else 0
    keep=max(keep,75)
    result={}
    def analyze(key,t,xyz,ok,hz,lsb,seq=None):
        if selected and key!=selected:return
        # Absolute server seconds. Coverage and missing channels stay explicit.
        def gap(a,b):
            return bool(seq is not None and b>a and int(seq[b-1])-int(seq[a])+1!=int(b-a))
        ix=np.searchsorted(t,np.arange(latest-60,latest+1))
        norm=np.linalg.norm(xyz.astype(float),axis=1)/lsb
        trend=[round(float(norm[a:b].mean()),7) if b-a>=.95*hz and ok[a:b].all() and not gap(a,b) else None
               for a,b in zip(ix,ix[1:])]
        total=None
        if start:
            a,b=np.searchsorted(t,[start,until])
            cum=xyz[a:b][ok[a:b]]
            expected=round((until-start)*hz)
            total=dict(n=len(cum),expected=expected,partial=len(cum)<.95*expected or len(cum)!=int(b-a) or gap(a,b),
                       axes=distribution(cum,lsb) if len(cum) else [])
            sums=np.r_[0,np.cumsum(norm[a:b]*ok[a:b])]
            counts=np.r_[0,np.cumsum(ok[a:b])]
            ends=np.arange(latest-59,latest+1)
            indexes=np.searchsorted(t[a:b],ends)
            total['trend']=[round(float(sums[k]/counts[k]),7) if counts[k] and start<sec<=until else None
                            for sec,k in zip(ends,indexes)]
        a,b=np.searchsorted(t,[end-seconds,end])
        data=xyz[a:b][ok[a:b]]
        count=len(data)
        expected=round(hz*seconds)
        result[key]=dict(trend=trend,total=total,n=count,expected=expected,
                         partial=count<.95*expected or count!=int(b-a) or gap(a,b),
                         axes=distribution(data,lsb) if count else [])
    if watch and master and (not selected or selected=='8.0'):
        with watch.lock:
            s=watch.sensors.get(master)
            if s and s.head and s.last_rx and now-s.last_rx<keep:
                hz=s.fs or s.hz
                n=min(s.cap,round(keep*hz))
                ix=np.arange(s.head-n,s.head)%s.cap
                data=s.buf[ix].copy(),s.ok[ix].copy(),s.last_rx,s.lsb
            else:data=None
        if data:
            xyz,ok,last,lsb=data
            analyze('8.0',last+np.arange(1-n,1)/hz,xyz,ok,hz,lsb)
    with recorder.lock:
        cells=[(a,recorder.profiles[a][0],list(q)[-keep*8-8:]) for a,q in recorder.cells.items()
               if q and now-q[-1]['rx'][-1]<keep and (not selected or selected.startswith(str(a)+'.'))]
    for agent,kind,blocks in cells:
        d=np.concatenate(blocks)
        offset=np.min(d['rx']-d['tx']/1e6)
        for ch in range(len(LABELS[kind])):
            t=local(d,ch)/1e6+offset
            analyze(f'{agent}.{ch}',t,d['f']['s']['xyz'][:,ch],
                    (d['f']['mask']&(1<<ch))!=0,HZ,LSB,d['seq'])
    return dict(seconds=seconds,latest=latest,end=end,start=start,until=until,points=result)
