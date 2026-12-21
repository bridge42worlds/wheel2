from pathlib import Path
import json,sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
runs=[json.loads(Path(p).read_text()) for p in sys.argv[1:]]
signal=json.loads(Path('docs/band19e.json').read_text())
fig,axes=plt.subplots(3,2,figsize=(12,7),height_ratios=[2,1,1],layout='constrained',sharex='col',sharey='row')
fig.suptitle('Неподвижный датчик №8 и сверка 12 плат',fontsize=18,color='#1c304e',weight='bold')
for col,r in enumerate(runs):
 rows=r['rows']
 t=r['start']
 ax,v,b=axes[:,col]
 for panel in (ax,v,b):
  panel.grid(axis='y',color='#e0e8ec')
  panel.spines[['top','right']].set_visible(False)
  panel.tick_params(labelsize=9)
  panel.set_xlim(0,r['end']-t)
 ax.set_title(f'Участок {col+1}    ·    {len(rows)} циклов',color='#1c304e')
 for k,c,name in [(0,'#136787','Вычисление'),(1,'#c47427','Контроль')]:
  d=[x for x in rows if x['g'] is not None and x['kind']==k]
  ax.scatter([x['rx']-t for x in d],[(x['g']-1.014)*1e6 for x in d],color=c,s=12,label=name,alpha=.85)
 ax.legend(loc='best',ncol=2,frameon=False,fontsize=9)
 vs=np.array(signal['series'][col])
 v.plot(vs[:,0]-t,vs[:,2],color='#9daab3',lw=1.1,label='Все частоты')
 v.plot(vs[:,0]-t,vs[:,1],color='#7853a3',lw=1.2,label='39–43 Гц')
 v.set_ylim(bottom=0);v.legend(frameon=False,fontsize=8,ncol=2,loc='upper right')
 for x in rows:
  b.vlines(x['rx']-t,0,12,lw=1.6,color='#1a9178' if x['verified'] else '#bf4f43')
 b.set_yticks([]);b.set_ylim(0,12);b.set_xlabel('Секунды от начала рабочего участка')
axes[0,0].set_ylabel('Отклонение от 1,014 g\nв миллионных долях g')
axes[1,0].set_ylabel('Вибрация, mg')
axes[2,0].set_ylabel('Зелёный — полная\nпроверка цикла')
fig.savefig('docs/series19e.png',dpi=150)
