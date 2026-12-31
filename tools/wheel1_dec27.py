"""Rebuild the 27 Dec 2026 wheel 1 study from the local archive. No network or hardware."""
import json
from pathlib import Path
from collections import defaultdict
import numpy as np
import pandas as pd
import bmi_top_scan as scan
from bmi_layout import december_layout
import bmi_cal

root = Path(__file__).resolve().parents[1]/'data'
out = root/'threshold-experiments'/'review-20261227'
out.mkdir(exist_ok=True)
raw = root/'raw'/'2026-12-27.jsonl'
layout = december_layout()
assert layout[18]==[27,1,19]
def read(f):
    return json.loads(f.read_text(encoding='utf-8-sig'))
def steps(name):
    return read(root/'bmi-cal-runs'/(name+'.json'))['steps']

runs = steps('1798388112-fast-wheel1')+steps('wheel1-75-down')+steps('1798389144-validation-wheel1')+steps('1798390062-hold68')+steps('1798390706-threshold-experiment')+steps('1798391026-threshold-experiment.partial')
runs.sort(key=lambda a:a['start'])
assert len(runs)==23 and all(a['end']<b['start'] for a,b in zip(runs,runs[1:]))
cal = [dict(start=1798387380+a,end=1798387380+b) for a,b in [(10,24),(30,43),(50,62),(66,82),(86,99),(106,120),(129,141),(149,162),(170,192)]]
def rebuild():
    frames=defaultdict(list)
    with raw.open('rb') as f:
        for line in f:
            if b'p3' not in line:continue
            rec=json.loads(line)
            p=json.loads(rec['raw'])
            if p.get('type')!='p3' or 'bc' not in p or p['id'] not in [22,23,25,26,27,28]:continue
            for k,s in enumerate(cal+runs):
                if s['start']+1.5<=rec['rx']<=s['end']:
                    for points,_,_ in bmi_cal.decode(p['bc'])[2]:
                        frames[k,p['id']].append(points)
                    break
    xyz=[]
    for (k,agent),rows in frames.items():
        for a,ch,pos in layout:
            if a!=agent:continue
            q=np.unique(np.array(rows)[:,ch-1,:],axis=0)
            # Repeated snapshots encode the same sample relative to different packet bases.
            q=q[np.r_[True,np.diff(q[:,0])>1000]]
            if len(q)<48:continue
            # With a steady wheel the gravity vector traces a nearly planar ellipse.
            t=(q[:,0]-q[0,0])/1e6
            u=q[:,1:]/4096
            _,_,basis=np.linalg.svd(u-u.mean(0),full_matrices=False)
            v=(u-u.mean(0))@basis[:2].T
            phase=np.unwrap(np.arctan2(v[:,1],v[:,0]))
            rate=np.polyfit(t,phase,1)[0]
            # Local phase follows speed changes. Fit short sections to avoid drift.
            centers=[]
            for ix in np.array_split(np.arange(len(t)),max(1,int(t[-1]/5))):
                z=t[ix]
                phi=np.polyval(np.polyfit(z-z[0],phase[ix],1),z-z[0])
                fit=np.linalg.lstsq(np.c_[np.ones(len(z)),np.cos(phi),np.sin(phi)],u[ix],rcond=None)[0]
                centers.append(fit[0])
            center=np.median(centers,axis=0)
            norm=np.linalg.norm(u,axis=1)
            xy=np.linalg.norm(center@basis[:2].T)
            xyz.append(dict(step=k-len(cal)+1,place=pos,rate=abs(rate)*30/np.pi,
                n=len(t),x=center[0],y=center[1],z=center[2],inplane=xy,
                axial=abs(center@basis[-1]),swing=np.median(np.linalg.norm(u-center,axis=1)),
                peak=norm.max(),low=norm.min(),peak_axis=np.abs(u).max(),
                axis2=int((np.abs(u).max(axis=1)>=2).sum()),
                min_norm_at_axis2=norm[np.abs(u).max(axis=1)>=2].min(initial=np.inf)))
    pd.DataFrame(xyz).to_csv(out/'vectors.csv',index=False)
    results=scan.analyse(raw,[{k:r[k] for k in ('start','end','rpm')} for r in runs],layout=layout)
    turns=[]
    for k,s in enumerate(results,1):
        for a in s['channels']:
            for j,(v,w) in enumerate(zip(a['minima_g'],a['continuous_width_deg']),1):
                turns.append([k,a['place'],a['agent'],a['channel'],a['measured_rpm'],j,v,w,a['hz'],a['max_gap_ms']])
    pd.DataFrame(turns,columns='step place agent channel rpm turn low width hz max_gap_ms'.split()).to_csv(out/'turns.csv',index=False)
    for s,rev in zip(results[-2:],[1798390705,1798391025]):
        old=read(out.parent/str(rev)/'windows.json')
        assert [a['minima_g'] for a in old['channels']]==[a['minima_g'] for a in s['channels']]



def report():
    t=pd.read_csv(out/'turns.csv')
    v=pd.read_csv(out/'vectors.csv')
    assert t.low.notna().all() and len(t)==22600
    t['hit']=t.low<.15
    e=t[t.step>=22]
    rows=[]
    for a,ch,pos in layout:
        g=v[v.place==pos]
        b,a0=np.polyfit((g.rate*np.pi/30)**2/9.80665,g[['x','y','z']],1)
        h=e[e.place==pos]
        lo=h.low
        rows.append(dict(place=pos,agent=a,bus=['A68','B68','A69','B69'][ch-1],
            hits=h.hit.sum(),n=len(h),miss=len(h)-h.hit.sum(),pair=(h.width>0).sum(),
            best=lo.min(),p05=lo.quantile(.05),median=lo.median(),p95=lo.quantile(.95),
            worst=lo.max(),sd=lo.std(),width_deg=h.width.median(),radius_mm=np.linalg.norm(b)*1000,
            radial_offset=a0@b/np.linalg.norm(b),axial=g[g.step>=22].axial.mean(),
            peak16=g[g.step>=22].peak.max(),axis16=g[g.step>=22].peak_axis.max(),
            axis2=g[g.step>=22].axis2.sum()))
    stats=pd.DataFrame(rows)
    stats.to_csv(out/'sensors.csv',index=False,encoding='utf-8-sig')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import base64
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,
        'axes.spines.right':False,'axes.edgecolor':'#c1d0d5','axes.labelcolor':'#425467',
        'text.color':'#163644','xtick.color':'#425467','ytick.color':'#425467'})
    fig,ax=plt.subplots(2,1,figsize=(12,7.4),layout='constrained')
    x=stats.place
    colors=['#c44825' if i==19 else '#137b77' for i in x]
    ax[0].vlines(x,stats.p05,stats.p95,colors,lw=6,alpha=.46)
    ax[0].scatter(x,stats['median'],s=48,c=colors,zorder=5)
    ax[0].axhline(.15,color='#c44825',ls='--')
    ax[0].set(xticks=x,ylim=(0,.19),ylabel='Минимум |a|, g',xlabel='Место на ободе')
    ax[0].set_title('Два опыта при 68 об/мин  ·  точка — медиана, полоса — средние 90% оборотов',loc='left',pad=12)
    speeds=t.groupby('step').rpm.median()
    for label,places,c in [('№19',[19],'#c44825'),('№5, 6 и 14',[5,6,14],'#7256a4'),('Все 24',x,'#137b77')]:
        rates=t[t.place.isin(places)].groupby('step').hit.mean()*100
        ax[1].scatter(speeds,rates,s=48,color=c,label=label,alpha=.85)
    ax[1].legend(loc='lower left',ncol=3,bbox_to_anchor=(0,1),frameon=False)
    ax[1].set(xlabel='Измеренная скорость, об/мин  ·  каждая точка — отдельный участок',ylabel='Попадания, %',ylim=(-5,106),xticks=range(63,76))
    for a in ax:a.grid(axis='y',alpha=.18)
    fig.savefig(out/'windows.png',dpi=155)
    pic=base64.b64encode((out/'windows.png').read_bytes()).decode()
    doc="""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Колесо 1 · 27 декабря · Окна 0,15 g</title><style>
    body{font:16px/1.55 'Segoe UI',sans-serif;color:#163644;margin:3% auto;padding:0 3%;max-width:1160px}h1,h2{line-height:1.15;letter-spacing:-.02em}h2{margin-top:1.8em}
    b,small{color:#096d69}p{max-width:92ch}img{width:100%}section{overflow:auto}table{font-variant-numeric:tabular-nums;border-collapse:collapse;font-size:14px;width:100%;white-space:nowrap}
    th,td{text-align:right;padding:5px 7px;border-bottom:1px solid #dae7ea}th{background:#153743;color:white}
    tr:nth-child(even){background:#f2f7f7}tr.focus{background:#ffe8dc;color:#8c351e}aside{padding:14px 20px;background:#eff7f6;border-left:4px solid teal}
    @media print{section{overflow:visible}table{font-size:9pt}td,th{padding:2px}h2{break-after:avoid}tr,img{break-inside:avoid}}</style>
    <small>КОЛЕСО 1　 /　 27 ДЕКАБРЯ 2026　 /　 BMI160　 /　 ±8 g</small>
    <h1>Почему место №19 чаще пропускало окно</h1>
    <aside>В двух опытах №19 попал в окно на <b>235 из 298 оборотов</b>. Из 86 пропусков на всём ободе 63 пришлись на это место. Главная особенность — устойчивый сдвиг минимума к границе 0,15 g. Ускорение измерено в системе координат датчика. Попадание в окно само по себе не свидетельствует об изменении гравитации.</aside>
    <p>Пересчитаны 23 участка по 128 Гц, всего 22 600 полных проходов отдельных датчиков. Два опыта с простыми учтены отдельно от калибровки. Их исходные пооборотные минимумы совпали с архивными до последнего значения. Второй опыт прервался, в анализе только 208 с вместо запланированных 300 с.</p>
    <img alt="Разброс минимумов и сравнение скоростей" src="data:image/png;base64,"""+pic+"""">
    <h2>Два опыта • все 24 места</h2>
    <p>Один проход — один полный оборот одного датчика. Совокупно 7 061 из 7 147 проходов ниже 0,15 g (98,80%). У 18 мест нет пропусков. Медиана всех минимумов 0,072 g. Самый низкий отсчёт 0,00195 g у №3 в первом опыте, на 56-м полном обороте этого канала. Это одиночный экстремум.</p>
    <p>Пара — хотя бы два соседних отсчёта ниже порога. У №19 таких оборотов 78, ещё на 157 только изолированные попадания. Частота 128 Гц даёт шаг около 7,8 мс или 3,2° при 68 об/мин. Ширина — медиана максимального непрерывного отрезка между замерами за оборот, включая нули. Нулевая ширина не исключает одиночного попадания. Минимумы в g, P05 и P95 ограничивают центральные 90% наблюдений.</p>"""
    def table(cols,items):
        return '<section><table><thead><tr>'+''.join('<th>'+c+'</th>' for c in cols.split('|'))+'</tr></thead><tbody>'+''.join(
            '<tr class="'+('focus' if hi else '')+'">'+''.join(f'<td>{c}</td>' for c in cells)+'</tr>' for hi,cells in items)+'</tbody></table></section>'
    doc+=table('№|Плата|Вход|Попало|Мимо|Пара|Мин.|P05|Медиана|P95|Макс.|Ширина °',
        [(r.place==19,[r.place,r.agent,r.bus,f'{r.hits}/{r.n}',r.miss,r.pair,
        *[f'{x:.4f}' for x in (r.best,r.p05,r.median,r.p95,r.worst)],f'{r.width_deg:.1f}']) for r in stats.itertuples()])
    doc+='<h2>Каждая ступень по времени</h2><p>Скорость — медиана измеренных оборотов по каналам. «Без потерь» показывает число мест, вошедших в окно на каждом своём полном обороте. Последние три строки — удержание, опыт 1 и опыт 2. №5, 6 и 14 суммарно показывают, чем обходится увеличение скорости. Номер строки соответствует step в CSV.</p>'
    summary=[]
    for k,g in t.groupby('step'):
        r=g[g.place==19]
        summary.append((k>=21,[k,f'{speeds[k]:.3f}',f'{g.hit.sum()}/{len(g)}',f'{100*g.hit.mean():.2f}%',
            g.groupby('place').hit.all().sum(),f'{r.hit.sum()}/{len(r)}',f'{r.low.min():.4f}',f'{r.low.median():.4f}',
            f'{r.low.max():.4f}',int((r.width>0).sum()),int((~g.hit & g.place.isin([5,6,14])).sum())]))
    doc+=table('Шаг|об/мин|Все|Доля|Без потерь|№19|Мин.|Медиана|Макс.|Пар №19|Мимо 5+6+14',summary)
    doc+="""<h2>Проверка причин по знаковым XYZ</h2>
    <p>Для каждого места использованы отдельные векторы XYZ с частотой 16 Гц на этих же ступенях и на девяти более медленных участках от 10,8 об/мин. При вращении вектор описывает близкую к окружности кривую. Плоскость оценена по двум главным компонентам. Центр получен из гармонической регрессии на отрезках около пяти секунд, скорость — из наклона развёрнутой фазы.</p>
    <p>По каждой оси подогнана зависимость центра от ω²/g. Длина вектора коэффициентов даёт эффективный радиус, проекция свободного члена вдоль этого вектора — постоянную радиальную составляющую. Это оценка по сигналу, включающая ошибки чувствительности, геометрии и установки. Вне плоскости указана средняя абсолютная проекция центра для двух опытов. Пик — наибольший модуль в более редкой записи XYZ.</p>"""
    doc+=table('№|Радиус, мм|Сдвиг вдоль радиуса, g|Вне плоскости, g|Пик модуля, g|Пик оси, g|Отсчёты ≥2 g по оси',
        [(r.place==19,[r.place,f'{r.radius_mm:.1f}',f'{r.radial_offset:+.3f}',f'{r.axial:.3f}',f'{r.peak16:.3f}',f'{r.axis16:.3f}',r.axis2]) for r in stats.itertuples()])
    doc+='<p>При ±2 g у №5, 6, 14, 21, 22 возможна обрезка сигнала в области большого ускорения. Все такие отсчёты в опытах имели модуль выше 2,01 g и лежали далеко от верхнего окна. Важно проверить устойчивость оценки скорости и определения границ оборота.</p>'
    doc+='<p>Пограничные случаи. В bnorm модуль округлён до целого кода. В опытах у №19, 12 и 14 по одному минимуму 614/4096 g рядом с границей 614,4 кода. Архивный алгоритм засчитывает их, точное решение прошивки по квадратам XYZ в этих точках по одному модулю не восстановить.</p>'
    doc+="""<h2>Что проверить дальше</h2>
    <p>№19 и №20 имеют близкие эффективные радиусы, но вклады вдоль радиуса отличаются на 0,051 g. Даже по первым пяти медленным ступеням у №19 выходит 185,0 мм и −0,067 g. На 68 об/мин центр в плоскости около 0,886 g при амплитуде около 1,01 g, вне плоскости остаётся около 0,05–0,06 g. Это согласуется с минимумом около 0,135 g. Из этого нельзя установить, какая часть вызвана нулём датчика, наклоном оси или деформацией. Пакетных дыр, лишающих №19 полных оборотов в двух опытах, нет. Максимальный интервал соседних отсчётов 10,58 мс.</p>
    <p>Сначала сохранить исходную сборку. Сравнить повторные одинаковые по длительности серии около 68,0, 68,4, 68,8 и 69,2 об/мин в прямом и обратном порядке. Сопоставить худший канал и долю пар при неизменном пороге. Проверить нули №19, №20, №5, №6 и №14 в разных ориентациях, измерить радиусы до самих микросхем. Для отделения ошибки монтажа от сенсора полезна перестановка №19 и №20 с обновлением карты. Сырые и скорректированные результаты хранить отдельно.</p>
    <p>Вчерашний масштаб 4096 кодов/g. При переходе на ±2 g проверить насыщение отдельно по каждой оси и корректность разбиения на обороты. Модуль более 2 g сам по себе не доказывает насыщение оси. Низкая частота XYZ не позволяет восстановить точный вектор каждого минимума или предсказать результат смены диапазона.</p>
    <small>Источник • data/raw/2026-12-27.jsonl · bnorm и p3.bc · опыты 1798390705 и 1798391025. Алгоритм bmi_top_scan: первые 1,5 с исключены, от максимума до максимума, период ±18%, разрыв до 2,4 шага. Неполные края не считаются. Нумерация оборотов локальная по каждому месту. Процент попаданий не равен доле времени или одновременности всех 24 мест.</small></html>"""
    (out/'report.html').write_text(doc,encoding='utf-8')

if __name__=='__main__':
    rebuild()
    report()
