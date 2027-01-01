"""Validated tablet plans, cached wheel tuning and short operator reports."""
import json
import math
import os
from pathlib import Path
import sys
import statistics
import tempfile
import time
from bmi_layout import WHEEL1_TACH, wheel_layout


def startup_tach(plan, wheel):
    """Use the installed K1 gyro for startup only. Isolation keeps its explicit assignment."""
    if wheel not in plan.get("wheels", []):
        return None
    if plan.get("autonomous"):
        return plan.get("tach", {}).get(str(wheel))
    if wheel == 1:
        return WHEEL1_TACH
    return None


def plan(body):
    prepare=body.get("action")=="prepare"
    wheels=body.get("wheels",[1])
    if (not isinstance(wheels,list) or any(type(w)!=int for w in wheels)
            or wheels not in ([1],[2],[1,2]) or prepare and len(wheels)!=1):
        raise ValueError("Выберите колесо")
    directions=body.get("directions",{str(w):1 for w in wheels})
    if (not isinstance(directions,dict) or set(directions)!=set(map(str,wheels))
            or any(type(d)!=int or d not in (-1,1) for d in directions.values())):
        raise ValueError("Выберите направление для каждого задействованного колеса")
    seconds=0 if prepare else body.get("seconds")
    if not prepare and (type(seconds)!=int or not 15<=seconds<=300):
        raise ValueError("Время от 0,25 до 5 минут")
    mode=body.get("timing","independent")
    autonomous=body.get("autonomous",False)
    tach=body.get("tach",{})
    if type(autonomous)!=bool or not isinstance(tach,dict):
        raise ValueError("Проверьте режим")
    if autonomous and (prepare or set(tach)!=set(map(str,wheels)) or
                       any(type(v)!=int or v<=0 for v in tach.values()) or len(set(tach.values()))!=len(wheels)):
        raise ValueError("Нужен отдельный тахометр для каждого колеса")
    clock_source="rim" if autonomous else body.get("clock_source","motor")
    if clock_source not in ("motor","rim") or (prepare and clock_source=="rim"):
        raise ValueError("Проверьте источник меток")
    source=body.get("source","direct")
    if source not in ("direct","mixed") or mode not in ("independent","together"):
        raise ValueError("Проверьте режим эксперимента")
    # Older clients and saved plans without the field use the legacy timer.
    pulse=body.get("pulse")
    if pulse is not None:
        if prepare or not isinstance(pulse,dict) or set(pulse)-{'span','passes','unique','step'}:
            raise ValueError("Проверьте параметры импульсов")
        pulse=dict(dict(span=1,passes=16,unique=False,step=24),**pulse)
        n,r,s=pulse['span'],pulse['passes'],pulse['step']
        if (any(type(x)!=int for x in (n,r,s)) or type(pulse['unique'])!=bool
                or n not in (1,2,5,10,30,60) or s not in (12,16,24,32) or not 1<=r<=20):
            raise ValueError("Недопустимые параметры импульсов")
        if n>=30 and seconds<n:
            raise ValueError("Время опыта меньше периода накопления")
        if n==1 and (r-1)*s>456:
            raise ValueError("Сократите число повторов или интервал между ними")
    fields=body.get("fields",{})
    if not isinstance(fields,dict) or not set(fields)<=set(map(str,wheels)):
        raise ValueError("Поле незадействованного колеса")
    for level in fields.values():
        if type(level)!=int or level!=0 and not 5<=abs(level)<=100 or prepare and level:
            raise ValueError("Постоянное поле от 5 до 100% или выключено")
    layouts={str(w):wheel_layout("from_supply",w) for w in wheels}
    ids=[a for rows in layouts.values() for a,c,pos in rows[::4]]
    if len(set(ids))!=6*len(wheels) or set(ids)&{8,10,24}:
        raise ValueError("Проверьте разметку и номера агентов")
    if autonomous and set(tach.values()) & (set(ids)|{8,10}):
        raise ValueError("Тахометр должен быть отдельным агентом")
    return dict(pulse=pulse,autonomous=autonomous,tach=tach,prepare=prepare, wheels=wheels, fields=fields, seconds=seconds, source=source,
                timing=mode, layouts=layouts, clock_source=clock_source, directions=directions)


def save(path, obj):
    path=Path(path)
    path.parent.mkdir(exist_ok=True,parents=True)
    payload=json.dumps(obj,ensure_ascii=False,allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix=path.name+'.',suffix='.tmp',delete=False) as f:
        temp=Path(f.name)
    try:
        temp.write_text(payload,encoding='utf8')
        for attempt in range(10):
            try:
                os.replace(temp,path)
                return
            except PermissionError:
                if attempt==9:raise
                time.sleep(min(.005*2**attempt,.05))
    finally:
        temp.unlink(missing_ok=True)


def load(path):
    try:
        value=json.loads(Path(path).read_text(encoding='utf8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def event(path, kind, source, reason, **details):
    """Best effort only. A diagnostics error must never interrupt a stop."""
    row=dict(ts=time.time(),kind=kind,source=source,reason=reason,**details)
    try:
        try:
            line=json.dumps(row,ensure_ascii=False,default=str,allow_nan=False)+'\n'
        except (ValueError,TypeError):
            # A non-finite reading can itself be the cause of the trip.
            line=json.dumps(dict(ts=row['ts'],kind=kind,source=source,reason=reason,
                                 details=str(details)),ensure_ascii=False)+'\n'
        with Path(path).with_suffix('.events.jsonl').open('ab') as out:
            out.write(line.encode('utf8'))
    except (OSError,TypeError,ValueError) as exc:
        print(f'[trial] {kind} {source} {reason} {exc}',file=sys.stderr,flush=True)
    return row


def events(path):
    rows=[]
    try:
        with Path(path).with_suffix('.events.jsonl').open('rb') as f:
            for line in f:
                try:
                    item=json.loads(line)
                    if isinstance(item,dict) and item.get('reason'):rows.append(item)
                except ValueError:continue
    except OSError:pass
    return rows


def cancel_message(path):
    row=load(Path(path).with_suffix('.cancel'))
    return row.get('reason') or 'Получена отмена · источник не записан'


def stop_info(path):
    # The worker can fail before it has written the final status.
    for row in events(path):
        if row.get('kind')=='stop':return row
    cancel=Path(path).with_suffix('.cancel')
    if cancel.exists():return dict(source='unknown',reason=cancel_message(path))
    return None


class ProgressWatch:
    """Only advancing worker timestamps renew the monotonic deadline."""
    def __init__(self, now, timeout=30):
        self.last=now
        self.timeout=timeout
        self.status={}
        self.failures=0

    def observe(self, status, now):
        stamp=status.get('updated')
        if type(stamp) not in (float,int) or not math.isfinite(stamp) or stamp<=0:
            self.failures+=1
        else:
            self.failures=0
            if stamp>self.status.get('updated',0):
                self.last=now
                self.status=status
        age=now-self.last
        if age>=self.timeout and self.status.get('phase')!='Обработка измерений':
            return f'Сервер · нет обновлений статуса {age:.1f} с · {self.status.get("phase","ожидание старта")}'


def read_progress(path):
    # A reader can collide with Windows replacing the status file.
    for delay in (0,.01,.03):
        if delay:time.sleep(delay)
        try:
            state=json.loads(Path(path).read_text(encoding='utf8'))
            if isinstance(state,dict) and 'updated' in state:return state,None
            error='нет метки updated'
        except (OSError,ValueError) as exc:
            error=f'{type(exc).__name__} {exc}'
    return {},error


def profile_path(root,wheel,direction):
    # Pre-existing profiles were all measured with positive drive commands.
    suffix="-reverse" if direction==-1 else ""
    return Path(root)/f"wheel-{wheel}{suffix}.json"


def wheel_profile(root,wheel,direction,layout):
    profile=load(profile_path(root,wheel,direction))
    if profile.get("layout")!=layout or profile.get("direction",1)!=direction:
        return {}
    return profile


def score(channels):
    measured=[c for c in channels if c.get("measured_rpm") and c["turns"]]
    if not measured:
        raise ValueError("Нет полных оборотов для оценки")
    misses={str(c["place"]):c["turns"]-c["hits"] for c in measured if c["turns"]>c["hits"]}
    absent=[c["place"] for c in channels if c not in measured]
    return dict(rpm=round(statistics.median(c["measured_rpm"] for c in measured),2),
                every=sum(c["complete"] and c["hits"]==c["turns"] for c in measured),
                coverage=round(sum(c["hits"]/c["turns"] for c in measured)/24,5),
                missing=absent,misses=misses)


def best(steps):
    return max(steps,key=lambda s:(s["every"],s["coverage"],-abs(s["rpm"]-68)))


def conclusion(w,s):
    notes=[f"Колесо {w} · {s['rpm']} об/мин · ниже 0,15 g каждый оборот {s['every']}/24"]
    if s["missing"]:
        notes.append("нет данных по местам "+", ".join(map(str,s["missing"])))
    if s["misses"]:
        notes.append("без входа ниже 0,15 g "+", ".join(f"№{k} ×{v}" for k,v in s["misses"].items()))
    return " · ".join(notes)


def report(w,folder,summary):
    import numpy as np
    folder=Path(folder)
    windows=load(folder/"windows.json")
    notes=[conclusion(w,score(windows["channels"]))]
    cap=summary["capture"]
    if cap.get("gate")=="phase15":
        places=cap["places"]
        sector=sum(c["sector"] for c in places.values())
        extra=sum(c["above"] for c in places.values())
        outside=sum(c["outside"] for c in places.values())
        count=sum(c["sector"]>0 for c in places.values())
        n19=places.get(19,places.get("19",{})).get("sector",0)
        notes.insert(0,f"Колесо {w} · сектор 15° · {sector} XYZ с {count}/24 мест · №19 ×{n19}")
        notes.append(f"В секторе ≥0,15 g · {extra} · отдельно вне сектора <0,15 g · {outside}")
        unlocked=sum(sum(c) for c in cap["unlocked"].values())
        if unlocked:
            notes.append(f"Фаза не определена · {unlocked} отсчётов")
    totals=cap.get("totals",{})
    notes.append(f"Прямые {totals.get('direct','—')} · соседи {totals.get('minus',0)+totals.get('plus',0)} · в радиотаблицах {summary['primes']}")
    if summary.get('tables'):
        notes.append(f"Полные таблицы {summary['complete']}/{summary['tables']} · общие простые у шести в {summary.get('shared',0)} интервалах · пустых списков {summary.get('empty_lists',0)}")
    notes.extend(pulse_notes(cap))
    if cap["state"]!="complete":
        notes.append(f"Неполная сверка · подтверждено {cap.get('checked',0)} из {cap.get('expected','—')}")
    rails=sum(sum(a.get("clipped",[])) for a in cap.get("agents",{}).values())
    if rails:
        notes.append(f"Граница ±2 g достигнута в {rails} отсчётах")
    if summary.get('radio'):
        failed=sum(v[4] for v in summary['radio'].values())
        if failed:notes.append(f"Суммарно по платам неудачных циклов обмена · {failed}")
    if summary["static_missing"]:
        notes.append(f"№8 · пропущено {summary['static_missing']}")
    for agent in summary.get("static_silent",[]):
        notes.append(f"Статика №{agent} · за время записи нет кадров")
    for agent,cell in summary.get("static_four",{}).items():
        expected=summary.get("static_expected",0)
        for i,n in enumerate(cell['samples']):
            if n < .95*expected:
                notes.append(f"№{agent} · {cell['names'][i]} · получено {n} из ≈{expected} XYZ")
        samples=' / '.join(map(str,cell['samples']))
        notes.append(f"Статика №{agent} · XYZ {samples} · по часам №10 {sum(cell['synced'])}/{sum(cell['samples'])}")
        if cell['gaps'] or cell['restarts'] or any(cell['invalid']):
            notes.append(f"№{agent} · потеряно кадров {cell['gaps']} · ошибок чтения {sum(cell['invalid'])} · перезапусков {cell['restarts']}")
    xyz=np.fromfile(folder/"static8.bin",dtype="<i2").reshape(-1,3)
    if len(xyz):
        index=json.loads((folder/"static8-index.json").read_text())
        g=np.linalg.norm(xyz,axis=1)/index[0]["lsb"]
        delta=(g-np.median(g))*1000
        peak=int(np.argmax(abs(delta)))
        scale=1.4826*np.median(abs(delta))
        flag="всплеск" if abs(delta[peak])>6*max(scale,1e-6) else "пик"
        notes.append(f"№8 · {flag} {delta[peak]:+.3f} mg на {peak/index[0]['hz']:.1f} с · σ {np.std(delta):.3f} mg")
    else:
        notes.append("№8 · нет записи")
    return notes


def history(data, key=None, active=None):
    """Read persisted trials only. Never derive a path from a request string."""
    root=Path(data)/'threshold-experiments'
    entries=[]
    for path in root.glob('*.plan'):
        ident=path.stem
        if not ident.isdecimal() or (key is not None and key!=ident):
            continue
        plan=load(path)
        if not plan or plan.get('prepare'):
            continue
        status=load(path.with_suffix('.status'))
        recovery=load(path.with_suffix('.recovered.json'))
        measurement=recovery.get('measurement') or status.get('measurement',{})
        start=int(ident)/1e9
        phase=status.get('phase','Нет статуса')
        running=active==ident+'.log'
        completed=phase=='Опыт завершён' or phase.startswith('Остановка после измерений')
        elapsed=measurement.get('elapsed',plan.get('seconds') if completed else None)
        entry=dict(id=ident,start=start,wheels=plan.get('wheels',[]),seconds=plan.get('seconds'),
                   directions=plan.get('directions',{}),
                   elapsed=elapsed,autonomous=plan.get('autonomous'),source=plan.get('source'),
                   phase='Отчёт восстановлен' if recovery else phase,running=running)
        if key is None:
            entries.append(entry)
            continue
        journal=load(path.with_suffix('.island.json')) or recovery.get('journal',{})
        reports=[]
        for wheel,rev in measurement.get('revisions',{}).items():
            if type(rev)!=int or rev<=0:continue
            folder=root/str(rev)
            src=load(folder/'sources.json')
            a=src.get('analysis',{})
            freq=a.get('frequencies',[])
            reports.append(dict(wheel=wheel,revision=rev,state=src.get('state','missing'),
                issues=src.get('issues',[]),totals=src.get('totals',{}),agents=src.get('agents',{}),
                pulse=src.get('pulse_report'),top=freq[:10],maximum=max((v for v,n in freq),default=None),
                analysis={k:v for k,v in a.items() if k not in ('frequencies','intervals')}))
        stop=stop_info(path)
        alerts=status.get('alerts',[])+recovery.get('alerts',[])
        if stop and stop['reason'] not in alerts:alerts.insert(0,stop['reason'])
        return dict(**entry,plan=plan,measurement=measurement,finished=None if running else status.get('updated'),
                    original=phase,notes=status.get('notes',[])+recovery.get('notes',[]),
                    alerts=alerts,journal=journal,reports=reports,stop=stop,events=events(path))

    # Pre-tablet experiments have their own metadata and sometimes a shorter partial recording.
    for path in (Path(data)/'bmi-cal-runs').glob('*-threshold-experiment.json'):
        if not path.name.split('-')[0].isdecimal():continue
        meta=load(path)
        rev=meta.get('revision')
        if type(rev)!=int or 'start' not in meta or 'settings' in meta:continue
        ident='legacy-'+str(rev)
        if key is not None and key!=ident:continue
        summary=load(root/str(rev)/'summary.json')
        if summary.get('revision')!=rev:continue
        partial=load(path.with_suffix('.partial.json'))
        if partial.get('revision')!=rev:partial={}
        def duration(d):
            if 'capture_end' in d and 'capture_start' in d:
                return round(d['capture_end']-d['capture_start'],2)
        entry=dict(id=ident,start=meta['start'],wheels=[meta['wheel']] if meta.get('wheel') else [],
                   seconds=duration(meta),elapsed=duration(partial or meta),autonomous=False,
                   source=meta.get('source'),phase='Архив · неполная серия' if partial else 'Архив',running=False)
        if key is None:
            entries.append(entry)
            continue
        notes=[f"Полных таблиц {summary.get('complete')} из {summary.get('tables')} · {summary.get('period_rpm')} об/мин",
               f"Вхождений простых {summary.get('primes')} · различных {summary.get('distinct')}"]
        return dict(**entry,plan=meta,notes=notes,alerts=[],reports=[],journal={},measurement={})
    if key is not None:return dict(ok=False,error='Запись не найдена')
    return dict(items=sorted(entries,key=lambda e:e['start'],reverse=True))

def pulse_notes(capture):
    p=capture.get('pulse_report')
    if not p:return []
    lines=[f"Импульсы · полных циклов {p['complete']}/{p['cycles']} · значений в общих таблицах {p['entries']}",
           f"Проходов в очереди {p['queued']}/{p['expected']} · приём 6/6 по платам {p['heard']}/{p['expected']}"]
    d=p.get('radio')
    if d:
        total=d['cycles']*d['passes']
        lines.extend([f"Серия у всех шести · {d['started']}/{d['cycles']} · нет подробных данных по {d['incomplete']} циклам",
                      f"Совпали номера повторов у всех · каждого услышали {d.get('joint_witnessed','—')}/{total} · взаимный приём {d['joint_rx']}/{total}"])
    if p['delay_ms']:
        lo,hi=p['delay_ms']
        lines.append(f"От сбора до очереди {lo}–{hi} мс · максимальный разброс старта плат {p['max_skew_ms']} мс")
    return lines
