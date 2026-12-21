"""Plot the witness before and after the vibration interlock, relative to the last guard sample."""
import json,sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
p=next(Path('data/accel/2026-12-19').glob('*.bin'))
a=np.memmap(p,dtype='<i2',mode='r').reshape(-1,3)
t=json.loads(Path('docs/interrupted19e.json').read_text())['end']
ts=[];points=[];pos=0
for line in p.with_suffix('.idx.jsonl').open():
 x=json.loads(line);n=x['n']
 if -15<x['rx']-t<9:
  points.extend(a[pos:pos+n]/16)
  ts.extend(x['rx']-t+(np.arange(n)+1-n)/x['hz'])
 pos+=n
ts=np.array(ts);points=np.array(points)
plt.rcParams.update({'font.family':'DejaVu Sans','text.color':'#172841','axes.labelcolor':'#283d56','xtick.color':'#34526b','ytick.color':'#34526b','axes.spines.right':False,'axes.spines.top':False})
fig,(ax,bx)=plt.subplots(2,1,figsize=(10,6.5),layout='constrained')
fig.suptitle('Статический датчик №8  ·  Остановка по вибрации',fontsize=17,weight='bold')
for b in [ax,bx]:b.grid(axis='y',color='#dde6ee');b.set_axisbelow(True)
x=np.arange(-10,6,.025)
for h,col,name in [(.25,'#6ebbb4','За 0,25 с'),(2,'#213f67','За 2 с')]:
 y=[np.linalg.norm(points[(ts>=s-h)&(ts<s)].std(0)) for s in x]
 ax.plot(x,y,color=col,label=name,lw=2)
ax.axvline(0,color='#ab3d29',ls=':',lw=2)
ax.axhline(15,color='#ab3d29',ls='--',lw=1.3,label='Порог для 2 с')
ax.set(xlim=(-10,6),ylim=(0,None),ylabel='Разброс ускорения, mg',xlabel='Секунды относительно срабатывания защиты')
ax.legend(loc='upper left',frameon=False)
for s,e,col,label in [(-10,-4,'#238080','До всплеска'),(-2,.5,'#bc4c32','При остановке'),(2,6,'#435e99','После')]:
 w=points[(ts>s)&(ts<e)];w-=w.mean(0)
 h=np.hanning(len(w));spec=2*np.linalg.norm(np.fft.rfft(w*h[:,None],axis=0),axis=1)/h.sum()
 hz=np.fft.rfftfreq(len(w),1/504)
 bx.plot(hz,spec,label=label,color=col,lw=1.7)
bx.set(xlim=(10,70),ylim=(0,None),ylabel='Амплитуда, mg',xlabel='Частота, Гц')
bx.legend(loc='upper right',frameon=False)
bx.text(42,bx.get_ylim()[1]*.86,'40,8 Гц',color='#ae4126')
fig.savefig('docs/vibration19e.png',dpi=145)
