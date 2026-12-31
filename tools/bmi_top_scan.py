"""Evaluate complete revolutions from BMI-cal3 norm pages, within settled dwell times."""
import json
import struct
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.signal import find_peaks
from scipy.ndimage import median_filter
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'server'))
from bmi_layout import wheel_layout

def analyse(raw, intervals, threshold_g=.15, wheel=1, *, layout=None):
    if layout is None:
        layout=wheel_layout('from_supply',wheel)
    pages = defaultdict(dict)
    with Path(raw).open('rb') as f:
        for line in f:
            if b'bnorm' not in line:
                continue
            r=json.loads(line)
            for step in intervals:
                # Exclude snapshots overlapping the beginning of the dwell.
                if step['start']+1.5 <= r['rx'] <= step['end']:
                    p=json.loads(r['raw'])
                    if p.get('type')!='bnorm' or p.get('fw') not in ('bmi-cal3','bmi-cal-air1','bmi-cal-air2','bmi-cal-air3','mpu-cal-air3','bmi-cal-air4','mpu-cal-air4','bmi-cal-air5','mpu-cal-air5'):
                        continue
                    buf=pages[step['start'],p['id']]
                    for row in struct.iter_unpack('>8H',bytes.fromhex(p['norm'])):
                        for ch in range(4):
                            ts=p['base']+row[2*ch]*8
                            buf[ch,ts]=row[2*ch+1]/(16384 if p['fw'] in ('bmi-cal-air2','bmi-cal-air3','mpu-cal-air3','bmi-cal-air4','mpu-cal-air4','bmi-cal-air5','mpu-cal-air5') else 4096)
                    break
    result=[]
    for step in intervals:
        chans=[]
        for agent,ch,pos in layout:
            vals=sorted((ts,g) for (c,ts),g in pages[step['start'],agent].items() if c==ch-1)
            vals=[v for j,v in enumerate(vals) if j==0 or v[0]-vals[j-1][0]>16]
            row=dict(place=pos,agent=agent,channel=ch,turns=0,hits=0,complete=False)
            chans.append(row)
            if len(vals)<100:continue
            t,g=np.asarray(vals).T
            nominal=60e6/step['rpm']
            dt=np.median(np.diff(t))
            peaks=find_peaks(median_filter(g,size=7),distance=int(.72*nominal/dt),prominence=.5)[0]
            mins=[]
            periods=[]
            widths=[]
            for a,b in zip(peaks,peaks[1:]):
                valid=.82*nominal<t[b]-t[a]<1.18*nominal and np.max(np.diff(t[a:b+1]))<2.4*dt
                mins.append(float(min(g[a:b+1])) if valid else None)
                if valid:periods.append(t[b]-t[a])
                if not valid:
                    widths.append(None)
                    continue
                below=np.flatnonzero(g[a:b+1]<threshold_g)+a
                runs=np.split(below,np.flatnonzero(np.diff(below)>1)+1)
                # Measured span only. A solitary below-threshold sample has
                # zero confirmed width. Never bridge above-threshold samples.
                widths.append(round(max((t[q[-1]]-t[q[0]])*360/(t[b]-t[a])
                                        for q in runs if q.size),2) if below.size else 0.)
            row.update(turns=len(mins),hits=sum(v is not None and v<threshold_g for v in mins),
                       complete=len(mins)>=10 and None not in mins,minima_g=mins,
                       continuous_width_deg=widths,
                       measured_rpm=round(60e6/np.mean(periods),3) if periods else None,
                       hz=round((len(t)-1)*1e6/(t[-1]-t[0]),2),
                       max_gap_ms=round(np.max(np.diff(t))/1000,2))
        result.append(dict(**step,threshold_g=threshold_g,channels=chans))
    return result
