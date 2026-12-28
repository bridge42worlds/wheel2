"""Same C++ phase estimator as the boards, replayed from the 128 Hz modulus archive."""
import json,subprocess,tempfile
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.signal import find_peaks
from scipy.ndimage import median_filter
from test_bmi_dual import compiler,ROOT,EXE
from wheel1_dec27 import raw,runs,layout,out
from phase_reference import reference

def replay(corrections=None,trace=None):
    pages=defaultdict(list)
    offsets=defaultdict(list)
    with raw.open('rb') as f:
        for line in f:
            if b'bnorm' not in line:
                if b'p3' in line:
                    rec=json.loads(line)
                    for k in (22,23):
                        r=runs[k-1]
                        if r['start']-5<=rec['rx']<=r['end']+1:
                            p=json.loads(rec['raw'])
                            if p['type']=='p3' and 'bc' in p and p['bc'][3]:
                                offsets[k,p['id']].append(p['bc'][2:5])
                continue
            rec=json.loads(line)
            for k,r in enumerate(runs,1):
                if r['start']-4<=rec['rx']<=r['end']:
                    p=json.loads(rec['raw'])
                    if p.get('type')!='bnorm':continue
                    assert p['fw'] in ('bmi-cal3','bmi-cal-air1')
                    block=np.frombuffer(bytes.fromhex(p['norm']),dtype='>u2').reshape(-1,8).astype('i8')
                    block[:,::2]=block[:,::2]*8+p['base']
                    pages[k,p['id']].append((rec['rx']>=r['start']+1.5,block))
                    break
    streams={}
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        exe=d/('phase'+EXE)
        subprocess.run([*compiler(),'-std=c++17','-O2','-UNDEBUG','tools/test_rim_phase.cpp','-o',str(exe)],cwd=ROOT,check=True)
        subprocess.run([exe],check=True)
        with (d/'in').open('wb') as f:
            for key,blocks in sorted(pages.items()):
                x=np.vstack([a for _,a in blocks])
                start=min(a[0,0] for keep,a in blocks if keep)
                x=x[np.argsort(x[:,0],kind='stable')]
                x=x[np.r_[True,np.diff(x[:,0])>16]]
                streams[key]=x,start
                frame=np.empty(len(x),dtype=[('time','<i8'),('v','<i4',9)])
                frame['time']=x[:,0]
                frame['v'][:,0]=round(60e6/runs[key[0]-1]['rpm'])
                frame['v'][0,0]*=-1
                frame['v'][:,1:]=x
                frame['v'][:,1::2]-=x[:,0,None].astype('i4')
                frame[:1].tofile(f)
                if corrections is not None:np.asarray(corrections[key[1]],dtype="<i4").tofile(f)
                frame[1:].tofile(f)
        subprocess.run([exe,d/'in',d/'out']+(['geo'] if corrections is not None else []),check=True)
        angles=np.fromfile(d/'out',dtype='<i4').reshape(-1,4)
    rows=[]
    refs={k:reference(streams,offsets,layout,k) for k in (22,23)}
    audit=[]
    for (k,agent),(x,start) in streams.items():
        phase,angles=angles[:len(x)],angles[len(x):]
        take=x[:,0]>=start-16
        for a,ch,pos in layout:
            if a!=agent:continue
            t=x[take,2*ch-2];g=x[take,2*ch-1]/4096
            p=phase[take,ch-1]
            if trace is not None and k>=22:trace[k,pos]=(t,p)
            if k in refs:
                ref=refs[k][pos-1][take]
            dt=np.median(np.diff(t))
            nominal=60e6/runs[k-1]['rpm']
            peaks=find_peaks(median_filter(g,size=7),distance=int(.72*nominal/dt),prominence=.5)[0]
            for j,(lo,hi) in enumerate(zip(peaks,peaks[1:]),1):
                assert .82*nominal<t[hi]-t[lo]<1.18*nominal and np.diff(t[lo:hi+1]).max()<2.4*dt
                s=slice(lo,hi)
                inside=(p[s]>=-750)&(p[s]<750)
                low=g[s]<.15
                if k in refs:
                    assert np.isfinite(ref[s]).all()
                    mask=(ref[s]>=-7.5)&(ref[s]<7.5)
                    delta=(p[s]/100-ref[s]+180)%360-180
                    audit.append([k,pos,j,mask.sum(),(mask&inside).sum(),np.median(abs(delta))])
                rows.append([k,pos,j,low.sum(),inside.sum(),(low&inside).sum(),(inside&~low).sum(),
                             (low&~inside).sum(),(p[s]==36000).sum(),g[s].min(),
                             np.min(g[s][inside],initial=np.inf),p[s][np.argmin(g[s])]/100])
    df=pd.DataFrame(rows,columns='step place turn low sector both added outside unlocked minimum sector_min angle_min'.split())
    old=pd.read_csv(out/'turns.csv')
    check=df.merge(old,on=['step','place','turn'],validate='one_to_one')
    print(len(check),len(df),len(old),(abs(check.minimum-check.low_y)>1e-6).sum())
    assert len(check)==len(df)==len(old) and np.allclose(check.minimum,check.low_y)
    ref=pd.DataFrame(audit,columns='step place turn ref common delta_deg'.split())
    if corrections is not None:return df
    ref.to_csv(out/'phase-reference.csv',index=False)
    print(ref.describe().round(2),ref.ref.sum(),ref.common.sum(),ref[ref.place==19].ref.sum())
    for a in (df,df[df.step>=22],df[(df.step>=22)&(df.place==19)]):
        print(a.iloc[:,3:9].sum(),a.sector.value_counts().to_dict())
    df.to_csv(out/'phase-turns.csv',index=False)
    return df
if __name__=='__main__':replay()

def publish():
    turns=pd.read_csv(out/'phase-turns.csv')
    ref=pd.read_csv(out/'phase-reference.csv')
    d=turns[turns.step>=22].merge(ref,on=['step','place','turn'],validate='one_to_one')
    assert len(d)==7147
    stats=d.groupby('place').agg(turns=('turn','size'),low=('low','sum'),low_turns=('low',lambda s:(s>0).sum()),
        sector=('sector','sum'),sector_turns=('sector',lambda s:(s>0).sum()),both=('both','sum'),
        added=('added','sum'),outside=('outside','sum'),reference=('ref','sum'),common=('common','sum'))
    stats['saved']=stats.sector+stats.outside
    stats.to_csv(out/'phase-sensors.csv',encoding='utf-8-sig')
    doc="""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Окно 15° · Колесо 1</title>
<style>body{font:16px/1.5 'Segoe UI',sans-serif;color:#18354a;background:#f6f8fa;margin:0 auto;padding:3%;max-width:1120px}
h1,h2{line-height:1.15}p{max-width:90ch}small,b{color:#00665c}section{overflow:auto}table{width:100%;font-size:14px;background:white;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}th,td{text-align:right;padding:6px 10px;border-bottom:1px solid #dde6eb}
th{background:#16374b;color:white}.focus{background:#fff0de;font-weight:bold}.bar{min-width:140px;padding:0}
i{display:block;height:11px;border-radius:2px}aside{display:flex;flex-wrap:wrap;gap:12px}aside div{background:#e4f1ef;flex:1;padding:16px;min-width:165px}strong{display:block;font-size:27px}summary{cursor:pointer;color:#075a57}
@media print{body{background:white}td,th{font-size:9pt;padding:3px}.bar{min-width:65px}section{overflow:visible}}</style>
<small>27 ДЕКАБРЯ 2026　 /　 ОБОД 1　 /　 АРХИВНЫЙ РАСЧЁТ</small>
<h1>Захват по углу и по ускорению</h1>
<p>Два опыта с простыми, 67,901 и 68,019 об/мин. Подсчитаны отсчёты отдельных датчиков на полных оборотах. В архиве доступны модули при 128 Гц. Полные векторы XYZ и новые простые из них восстановить нельзя.</p>
<aside><div>Старый порог<strong>28 075</strong>ниже 0,15 g</div><div>Основная выборка<strong>33 646</strong>в секторе 15°</div><div>Весь архив по новому правилу<strong>38 819</strong>без двойного счёта</div></aside>
<h2>По каждому месту</h2>
<p>Слева в полоске бирюзовым отмечено пересечение сектора и порога. Оранжевым выделены дополнительные отсчёты в секторе, серым — отдельная контрольная выборка ниже 0,15 g за его пределами. Ширина полосок пропорциональна количеству отсчётов. Все проходы получили минимум три отсчёта в секторе.</p>
<section><table><thead><tr><th>№</th><th>Было проходов с данными</th><th>Стало</th><th>Было XYZ*</th><th>Сектор</th><th>Оба</th><th>Новые</th><th>Вне</th><th>Архив</th><th>Состав</th></tr></thead><tbody>"""
    for i,r in stats.iterrows():
        bar=f'linear-gradient(to right,#128279 {r.both/r.saved*100}%,#e09136 0 {r.sector/r.saved*100}%,#b5c5d2 0)'
        doc+=f'<tr class="{"focus" if i==19 else ""}"><td>{i}</td><td>{r.low_turns}/{r.turns}</td><td>{r.sector_turns}/{r.turns}</td><td>{r.low}</td><td>{r.sector}</td><td>{r.both}</td><td>{r.added}</td><td>{r.outside}</td><td>{r.saved}</td><td class="bar"><i style="width:{100*r.saved/stats.saved.max()}%;background:{bar}"></i></td></tr>'
    doc+="""</tbody></table></section>
<p>* Единица подсчёта — одно время выборки одного датчика, которому в новой прошивке соответствует одна тройка XYZ. Старый критерий воспроизведён по округлённым модулям. На границе 614/4096 g возможна разница с точным сравнением по трём осям.</p>
<h2>№19 • агент 27, A68</h2>
<p>В первом опыте 59 → 317, во втором 317 → 1 094. Из 1 411 отсчётов сектора 278 одновременно прошли прежний порог. Ещё 98 вне сектора оставлены для анализа. Всего 1 509. На 79 проходах было по четыре отсчёта в секторе, на 219 — по пять.</p>
<h2>Проверка фазы</h2>
<p>Использована первая гармоника квадрата модуля. Начальная фаза каждого канала оценена по записи перед участком, затем четыре канала одной платы дают общую поправку раз за оборот. Вход в сектор от −7,50° включительно до +7,50° исключительно проверяется до использования текущего измерения в подстройке. Скорость уточняется на каждом обороте.</p>
<p>Альтернативный расчёт с синхронизацией всех 24 каналов исключает текущий канал при вычислении очередной фазовой поправки. Получено 33 608 отсчётов, из них 31 942 выбраны обоими способами. По №19 — 1 405 вместо 1 411. Медиана пооборотных медианных расхождений 0,61°. Общая оценка и локальная используют одну физическую модель. Внешней угловой метки не было, абсолютную точность верхней точки сравнение не доказывает.</p>
<h2>Все 23 участка</h2>
<p>На 22 600 полных проходах локальный алгоритм не дал пустых секторов. Прежний порог выделил 77 388 отсчётов, сектор 104 553, их объединение 119 038. Следующая таблица разделяет калибровку и опыты. Порядок совпадает с таблицей ступеней предыдущего отчёта.</p>
<section><table><tr><th>Участок</th><th>Проходы</th><th>Порог</th><th>Сектор</th><th>Вне</th><th>Всего</th><th>№19 порог</th><th>№19 сектор</th></tr>"""
    for k,g in turns.groupby('step'):
        label={21:'Удержание',22:'Опыт 1',23:'Опыт 2'}.get(k,k)
        a=g[g.place==19]
        doc+=f'<tr><td>{label}</td><td>{len(g)}</td><td>{g.low.sum()}</td><td>{g.sector.sum()}</td><td>{g.outside.sum()}</td><td>{g.sector.sum()+g.outside.sum()}</td><td>{a.low.sum()}</td><td>{a.sector.sum()}</td></tr>'
    (out/'phase.html').write_text(doc+'</table></section></html>',encoding='utf8')

if __name__=='__main__':publish()
