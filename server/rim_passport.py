"""Physical order from the map, signed XYZ from the synchronised 16 Hz feedback copy."""
import json
from collections import defaultdict
import numpy as np
from bmi_cal import decode

def wrap(x):
    return (x+180)%360-180

def collect(raw, steps, layout):
    frames=defaultdict(list)
    ids={a for a,_,_ in layout}
    with open(raw,'rb') as f:
        for line in f:
            if b'p3' not in line or b'bc' not in line:continue
            try:
                rec=json.loads(line)
                k=next((j for j,s in enumerate(steps) if s['start']+1.5<=rec['rx']<=s['end']),None)
                if k is None:continue
                p=json.loads(rec['raw'])
                if p.get('type')!='p3' or p.get('id') not in ids or not p.get('bc'):continue
                for points,group,off in decode(p['bc'])[2]:
                    if group:
                        # The ±2 g profiles downscale by four for feedback. Reject rail values
                        # for the fit only. Archive and raw experiment samples remain intact.
                        if p.get("fw","").endswith(("air4","air5")):
                            points=[(q[0],np.nan,np.nan,np.nan) if max(map(abs,q[1:]))>=8191 else q for q in points]
                        frames[k,p['id']].append((points,group,off))
            except (KeyError,ValueError,TypeError):
                continue
    return frames

def blocks(frames,layout,k,rpm):
    clocks={g for a in {row[0] for row in layout} for _,g,_ in frames[k,a]}
    if len(clocks)!=1:return
    channels=[]
    for a,c,_ in layout:
        q=np.array([[p[c-1][0]+off,*p[c-1][1:]] for p,g,off in frames[k,a]])
        if len(q)<40:return
        q=q[np.argsort(q[:,0])]
        q=q[np.r_[True,np.diff(q[:,0])>1000]]
        channels.append((q[:,0]/1e6,q[:,1:]/4096))
    t0=max(t[0] for t,y in channels)
    end=min(t[-1] for t,y in channels)
    span=4*60/rpm
    for start in np.arange(t0,end-span,span):
        fits=[]
        for t,xyz in channels:
            sl=slice(*t.searchsorted([start,start+span]))
            x=t[sl]-start
            if len(x)<.78*16*span or np.diff(np.r_[0,x,span]).max()>.22:break
            phi=x*rpm*np.pi/30
            y=xyz[sl]
            design=np.c_[np.ones(len(x)),np.cos(phi),np.sin(phi)]
            valid=np.isfinite(y).all(1)
            if valid.mean()<.8:break
            y=y[valid]
            coef=np.linalg.lstsq(design[valid],np.c_[y,(y*y).sum(1)],rcond=None)[0]
            if np.linalg.norm(coef[1:,3])<.5:break
            fits.append(coef)
        if len(fits)==24:yield np.array(fits)

def build(raw, steps, layout, rates, wheel, target):
    frames=collect(raw,steps,layout)
    return estimate(frames,layout,rates,wheel,target)

def estimate(frames,layout,rates,wheel,target):
    groups=[]
    for k,rpm in enumerate(rates):
        if not rpm or rpm<=0:continue
        data=list(blocks(frames,layout,k,rpm))
        if len(data)>=2:groups.append((rpm,np.array(data)))
    if len(groups)<4 or np.ptp([r for r,_ in groups])<5:
        raise ValueError('Недостаточно синхронных XYZ на разных скоростях')
    centers=np.array([np.median(f[:, :,0,:3],axis=0) for _,f in groups])
    scale=(np.array([r for r,_ in groups])*np.pi/30)**2/9.80665
    def slope(keep):
        return np.polyfit(scale[keep],centers[keep].reshape(-1,72),1)[0].reshape(24,3)
    if np.ptp(scale)<.1:raise ValueError('Малый диапазон скорости')
    axis=slope(slice(None))
    radius=np.linalg.norm(axis,axis=1)
    if not np.all((radius>.045)&(radius<1.5)):raise ValueError('Неустойчивая оценка радиуса')
    unit=axis/radius[:,None]
    offset=np.median(centers-scale[:,None,None]*axis,axis=0)
    if any(np.ptp(np.delete(scale,j))<.1 for j in range(len(scale))):
        raise ValueError('Недостаточно разных скоростей')
    check=np.stack([slope(np.arange(len(groups))!=j) for j in range(len(groups))])
    drift=np.max(abs(np.linalg.norm(check,axis=2)-radius),axis=0)*1000
    tilt=np.degrees(np.arccos(np.clip(np.einsum('kij,ij->ki',check,unit)/np.maximum(1e-9,np.linalg.norm(check,axis=2)),-1,1))).max(0)
    def phase(v):
        return np.degrees(np.arctan2(-v[:,:,1],-v[:,:,0]))
    gaps=[]; corrections=[]
    for rpm,f in groups:
        radial=phase(np.einsum('bnij,nj->bni',f[:,:,1:,:3],unit))
        gaps.extend(wrap(np.roll(radial,-1,axis=1)-radial))
        if abs(rpm-target)<=3:
            corrections.extend(wrap(radial-phase(f[:,:,1:,3])))
    if not corrections:raise ValueError('Нет данных вблизи рабочей скорости')
    # Distances follow the fixed place numbers, even when every phase gap is negative.
    gaps=np.asarray(gaps)
    gap=np.median(gaps,axis=0)
    if np.all(gap<0):
        gaps=-gaps
        gap=-gap
    if np.any((gap<2)|(gap>35)) or abs(gap.sum()-360)>4:
        raise ValueError('Проверьте порядок датчиков и направление вращения')
    gap*=360/gap.sum()
    angle=np.cumsum(np.r_[0,gap[:-1]])
    mad=np.median(abs(gaps-gap),axis=0)
    corr=np.median(corrections,axis=0)
    jitter=np.median(abs(np.array(corrections)-corr),axis=0)
    rows=[]
    for i,(a,c,p) in enumerate(layout):
        ok=bool(tilt[i]<=2 and drift[i]<=6 and abs(corr[i])<=7.5 and jitter[i]<=1)
        rows.append(dict(place=p,agent=a,channel=c,radius=round(float(radius[i]*1000),2),
            angle=round(float(angle[i]),2),gap=round(float(gap[i]),2),mad=round(float(mad[i]),2),
            bias=round(float(offset[i]@unit[i]),4),sensitivity=round(float(drift[i]),2),
            tilt=round(float(tilt[i]),2),correction=round(float(corr[i]),2),
            applied=ok))
    return dict(version=1,wheel=wheel,layout=layout,target=target,steps=len(groups),blocks=len(gaps),
                mean=round(float(radius.mean()*1000),2),rows=rows)


def commands(profile,layout,wheel):
    if not profile or profile.get('version')!=1 or profile.get('wheel')!=wheel or profile.get('layout')!=layout:
        return {}
    rows=profile['rows']
    if len(rows)!=24 or [[s['agent'],s['channel'],s['place']] for s in rows]!=layout:
        raise ValueError('Паспорт не совпадает с картой каналов')
    offsets={}
    for r in rows:
        angle=round(r['correction']*100) if r['applied'] else 0
        if abs(angle)>750:raise ValueError('Поправка за пределами сектора')
        offsets.setdefault(r['agent'],[0]*4)[r['channel']-1]=angle
    return offsets
