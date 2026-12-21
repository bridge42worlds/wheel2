"""Analyse the latest mpu24-net4 boot from the monitor's raw JSONL."""
import argparse,csv,json
from pathlib import Path
import numpy as np

def read(path):
    bins={}
    last=None
    with open(path,encoding='utf8') as f:
        for line in f:
            if 'mpu24-net4' not in line or 'p3' not in line: continue
            try:
                row=json.loads(line)
                p=json.loads(row['raw'])
            except (KeyError,ValueError):continue
            if p.get('id')!=24 or p.get('type')!='p3' or 'bins' not in p: continue
            if last and p['up']<last['up']-5: bins={}
            last=p
            for i,*v in p['sec']:
                assert len(v)==4
                if i in bins: assert bins[i]==v
                bins[i]=v
    return last,bins

def stats(p,bins,j):
    ids=[i for i in range(j*600,(j+1)*600) if i in bins]
    if len(ids)<2:return
    a=np.array([bins[i] for i in ids],dtype=float)
    n=a[:,:,0]
    assert np.all(n>0)
    means=a[:,:,4]
    avg=np.average(means,weights=n,axis=0)
    noise=np.sqrt(np.average(a[:,:,5]**2,weights=n,axis=0))
    span=min(60,len(ids)//2)
    delta=means[-span:].mean(0)-means[:span].mean(0)
    t=np.array(p['tot'][4*j:4*j+4])
    done=len(ids)==600 and np.all(t[:,6]==2)
    if done:
        assert np.array_equal(n.sum(0),t[:,0])
        assert np.array_equal(a[:,:,8].sum(0),t[:,5])
        assert not np.any(t[:,4])
    print('stage',j,'seconds',len(ids),'validated',done,'frames',t[:,0].sum(),'primes',t[:,5].sum())
    print('Hz avg_g noise_mg drift_mg min_g max_g peak_bytes gap_ms overflow primes')
    for k in range(4):
        x,us,peak,gap,ov,pr,status=t[k]
        print(f'{x*1e6/us:.3f} {avg[k]/1e6:.6f} {noise[k]/1e3:.3f} {delta[k]/1e3:+.3f} {a[:,k,6].min()/1e6:.5f} {a[:,k,7].max()/1e6:.5f} {peak} {gap/1000:.3f} {ov} {pr}')
    for label,y in [('mean',means),('diff',np.diff(means,axis=0))]:
        if len(y)>2:print(label,np.corrcoef(y.T)[np.triu_indices(4,1)].round(3))
    print('highest RMS at second',a[:,:,5].argmax(axis=0)+1,'value mg',a[:,:,5].max(axis=0)/1000)

def plot(bins, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator
    a=np.full((1200,4,9),np.nan)
    for t,row in bins.items(): a[t]=row
    fig,axes=plt.subplots(4,2,figsize=(13,8.5),sharex=True)
    fig.patch.set_facecolor('#f6f8fb')
    fig.subplots_adjust(left=.105,right=.973,top=.82,bottom=.115,hspace=.24,wspace=.105)
    fig.text(.036,.931,'Агент 24   /   Стабильность четырёх акселерометров',fontsize=20,weight='bold',color='#172945')
    fig.text(.037,.888,'D4/D5 — №1 и №2     •     D8/D9 — №3 и №4     •     Каждая точка соответствует одной секунде',fontsize=11,color='#485971')
    axes[0,0].set_title('Среднее |a| относительно первых 60 с, милли-g',fontsize=12,pad=11)
    axes[0,1].set_title('Разброс |a| внутри секунды (σ), милли-g',fontsize=12,pad=11)
    t=(np.arange(1200)+.5)/60
    for i in range(4):
        y=a[:,i,4]/1000
        y-=np.mean(y[:60])
        axes[i,0].set_ylabel('№'+str(i+1),rotation=0,labelpad=22,fontsize=13,weight='bold',color='#172945')
        for j,v in enumerate([y,a[:,i,5]/1000]):
            ax=axes[i,j]
            ax.set_xlim(0,20)
            ax.set_xticks([0,5,10,15,20])
            ax.grid(axis='y',color='#e3e9ef',lw=.65)
            ax.spines[:].set_visible(False)
            ax.tick_params(colors='#485971',length=0,pad=5,labelsize=9)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=4))
            ax.axvline(10,c='#7d8491',ls='--',lw=1)
            for s,c in [(slice(0,600),'#006697'),(slice(600,None),'#b44913')]:
                ax.plot(t[s],v[s],color=c,lw=.75)
            if j==0:
                ax.axhline(0,c='#758397',lw=.6)
                lim=max(1,np.nanmax(np.abs(y))*1.1)
                ax.set_ylim(-lim,lim)
            else:
                ax.set_ylim(min(2.2,np.nanmin(v)*.95),max(4.1,np.nanmax(v)*1.08))
                if i==2 and np.isfinite(v[580]):
                    ax.annotate('581 с', (t[580],v[580]), xytext=(14,-6),
                                textcoords='offset points',color='#172945',fontsize=9)
    fig.text(.106,.036,'0–10 мин    Только сбор',color='#006697',weight='bold',fontsize=11)
    fig.text(.421,.036,'10–20 мин    Сбор и проверка на простоту',color='#b44913',weight='bold',fontsize=11)
    fig.text(.973,.036,'1 милли-g = 0,001 g',ha='right',fontsize=10,color='#485971')
    fig.savefig(path,dpi=150)
    plt.close(fig)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('path',type=Path)
    ap.add_argument('--csv',type=Path)
    ap.add_argument('--plot',type=Path)
    opt=ap.parse_args()
    p,bins=read(opt.path)
    print('phase',p['phase'],'bins',p['bins'],'missing',sorted(set(range(p['bins']))-bins.keys())[:20])
    for j in range(2):stats(p,bins,j)
    if opt.plot: plot(bins,opt.plot)
    if opt.csv:
        with opt.csv.open('w',encoding='utf8',newline='') as f:
            w=csv.writer(f)
            w.writerow('stage second sensor frames sumX sumY sumZ mean_ug sd_ug min_ug max_ug primes'.split())
            for i in sorted(bins):
                for k,b in enumerate(bins[i]):w.writerow([i//600,i%600+1,k+1,*b])
