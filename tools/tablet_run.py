"""Tablet run worker. The HTTP server owns cancellation and supervises exit."""
import datetime
import json
import math
from pathlib import Path
import socket
import sys
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'server'))
import tablet
import bmi_capture
import rim_passport
import station
from bmi_cal import decode
from bmi_top_scan import analyse
from prime_watch import Observer
from rim_series_speed import SeriesSpeed
from threshold_report import export, export_sources

ROOT = Path('data/threshold-experiments')
PERIOD = .882353


def api(path, data=None):
    request=urllib.request.Request('http://127.0.0.1:8090/api/'+path,
        data=json.dumps(data).encode() if data else None,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=4) as response:
        result=json.load(response)
    if result.get('ok') is False:
        raise ValueError(result.get('error','Ошибка сервера'))
    return result


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def drive(w):
    return 'a' if w==1 else 'b'


def feedback(m,w):
    return m.get('rim_feedback' if w==1 else 'rim_feedback2') or {}


def controller(m):
    a=next((a for a in m['agents'] if a['id']==10),None)
    check(a and a.get('alive') and a.get('mot'),'Нет связи с моторным контроллером №10')
    v=a['mot']
    check(a['alive'] and a['age']<2.5 and a['temp']<60 and v['ok'] and not v['wdf'],'Проверьте №10')
    check(m['pair']=='free' and not m['swap'] and not m['mod'] and not m['phase_on'] and m['wd']==5,
          'На №10 нужен независимый режим и штатная привязка выходов')
    return v


class Trial:
    def __init__(self,path,config=None):
        self.path=Path(path) if config is None else path
        self.config=tablet.load(path) if config is None else config
        self.embedded=config is not None
        self.calibrated={}
        self.measurement={}
        self.wheels=self.config['wheels']
        self.ids={w:[a for a,c,p in self.config['layouts'][str(w)][::4]] for w in self.wheels}
        self.allids=sum(self.ids.values(),[])
        self.guards={w:SeriesSpeed(self.ids[w],ceiling_rpm=77.5) for w in self.wheels}
        self.alerts=[]
        self.notes=[]
        self.targets={}
        self.streams={}
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.field=False
        self.field_at=None
        self.clock=False
        self.started=False
        self.armed={}
        self.isolated = {}
        self.autonomous = self.config.get("autonomous", False)
        self.single68=self.autonomous and self.wheels==[1] and not self.config["prepare"]
        self.old=None
        self.geometry={}
        self.offsets={}
        self.phase='Подготовка'
        self.last_reading={}

    def check_cancel(self):
        if self.path.with_suffix('.cancel').exists():
            raise RuntimeError(tablet.cancel_message(self.path))

    def progress(self,phase,**extra):
        self.phase=phase
        tablet.save(self.path.with_suffix('.status'),dict(phase=phase,alerts=self.alerts,notes=self.notes,
                    directions={str(w):self.direction(w) for w in self.wheels},
                    fields=self.config.get('fields') or None,
                    wheels=self.wheels,updated=time.time(),measurement=getattr(self,"measurement",{}),**extra))

    def warn(self,text):
        if text not in self.alerts:
            self.alerts.append(text)
            tablet.event(self.path,'warning','worker',text,phase=getattr(self,'phase',None))

    def send(self,ip,line):
        self.sock.sendto(line.encode(),(ip,5007))

    def direction(self,w):
        return self.config.get("directions",{}).get(str(w),1)

    def saved_profile(self,w):
        return tablet.wheel_profile(ROOT,w,self.direction(w),self.config["layouts"][str(w)])

    def profile(self,w):
        layout=self.config["layouts"][str(w)]
        profile=self.saved_profile(w)
        if profile.get("target") not in (64,66,68,70,72):
            return {}
        geo=profile.get("passport")
        if not rim_passport.commands(geo,layout,w) or geo.get("target")!=profile["target"]:
            return {}
        return profile

    def ensure_calibration(self):
        if self.single68:return
        missing=[w for w in self.wheels if not self.profile(w)]
        if not missing:return
        self.preflight()
        for w in missing:
            self.check_cancel()
            cfg=dict(self.config,prepare=True,wheels=[w],fields={},directions={str(w):self.direction(w)},
                     tach={str(w):self.config["tach"][str(w)]})
            stage=Trial(self.path,cfg)
            stage.notes,stage.alerts=self.notes,self.alerts
            try:
                stage.start()
                steps=stage.prepare()
            finally:
                stage.stop()
            self.check_cancel()
            stage.progress('Обработка измерений')
            stage.tune(steps)
            self.check_cancel()
            stage.progress(f'К{w} · ожидание возврата плат после настройки')
            for _ in range(15):
                self.check_cancel()
                fleet={a['id']:a for a in api('state')['agents']}
                if all((fleet.get(i,{}).get('values') or {}).get('run')==0 for i in stage.allids):
                    break
                time.sleep(1)
            else:raise ValueError(f'К{w} · платы не подтвердили завершение настройки')
            check(self.profile(w),f'К{w} · нет полного паспорта после настройки. Опыт не начат')

    def preflight(self):
        self.check_cancel()
        self.progress('Проверка плат и датчиков')
        fleet={a['id']:a for a in api('state')['agents']}
        for w in self.wheels:
            versions=set()
            for a in self.ids[w]:
                device=fleet.get(a,{})
                check(device.get('age') is not None and device['age']<3 and device.get('fw') in ('bmi-cal-air4','mpu-cal-air4','bmi-cal-air5','mpu-cal-air5'),
                      f'№{a} · нужна связь и прошивка cal-air4 или cal-air5')
                if self.config.get('pulse') and not self.config['prepare']:
                    check((device.get('values') or {}).get('pulse')==1,
                          f'№{a} · обновите cal-air5 с импульсным режимом или выберите прежний таймер')
                versions.add(device['fw'])
            check(len(versions)==1,'Разные модели в одной группе')
        if self.autonomous:
            for agent in self.allids:
                flags=fleet[agent].get('values',{})
                check(flags.get('iso')==0 and flags.get('journal')==1 and flags.get('geo')==1,
                      f'№{agent} · проверьте готовность cal-air5 с журналом и геометрией')
        if not self.config["prepare"] and not self.autonomous:
            for w in self.wheels:
                layout=self.config["layouts"][str(w)]
                profile=self.saved_profile(w)
                if not profile:continue
                geo=profile.get("passport")
                shifts=rim_passport.commands(geo,layout,w)
                if shifts:
                    check(all(fleet[i].get("values",{}).get("geo")==1 for i in shifts),
                          f"К{w} · обновите cal-air5 для поправок геометрии")
                    self.geometry[w]=geo
                    self.offsets.update(shifts)
                    self.notes.append(f"К{w} · поправки {sum(r['applied'] for r in geo['rows'])}/24")
                else:self.warn(f"К{w} · без паспорта, фаза по сигналу")
        if self.autonomous:
            for agent in self.config["tach"].values():
                board=fleet.get(agent,{})
                check(board.get("fw")=="rim-tach1" and board.get("registered") and
                      board.get("age") is not None and board["age"]<3,f"Нет тахометра №{agent}")
            meters=api("station")["tachometers"]
            for agent in self.config["tach"].values():
                check(sum(r["id"]==agent and r["ready"] for r in meters)==1,f"Проверьте BMI160 №{agent}")
        elif not self.config['prepare']:
            check(fleet.get(8,{}).get('kind')=='S' and fleet[8].get('age') is not None and fleet[8]['age']<3,'Нет статики №8')
        m=api('motors')
        v=controller(m)
        check(not any(v['a']+v['b']) and all(x['mode']=='off' for x in m['wheels'].values()),'Приводы заняты')
        if self.autonomous:
            bridge=next(a for a in m['agents'] if a['id']==10).get('bridge') or {}
            check(bridge.get('bwr')==0 and bridge.get('bwr2')==0,'№10 · проверьте bmi-bridge4 и отключение приёма таблиц')
        self.old=m['ramp']
        coils=api('coils')
        check(all(x['state']=='off' for x in coils['wheels'].values()),'Поле уже включено')
        for key,level in self.config['fields'].items():
            if level:self.coil_ready(coils,key)
        self.check_cancel()

    def start(self):
        self.preflight()
        if self.autonomous and not self.config['prepare']:
            for w in self.wheels:
                p=self.profile(w)
                if self.single68:
                    self.calibrated[w]=68
                    if not p or p['target']!=68:
                        self.notes.append('К1 · 68 об/мин · фаза по сигналу без поправок паспорта')
                        continue
                check(p,f'К{w} · отсутствует актуальный паспорт')
                self.calibrated[w]=p['target']
                self.geometry[w]=p['passport']
                self.offsets.update(rim_passport.commands(p['passport'],p['layout'],w))
                self.notes.append(f"К{w} · паспорт применён · {p['target']} об/мин")
        leader=self.allids[0] if self.config.get('clock_source')=='rim' else 10
        api('bmi-cal',dict(action='clock',agents=self.allids,seconds=540,leader=leader))
        self.clock=True
        self.progress(f'Синхронизация с №{leader}')
        for _ in range(18):
            time.sleep(1)
            self.check_cancel()
            m=api('motors')
            fs=[feedback(m,w) for w in self.wheels]
            groups={f.get('aligned',{}).get('group') for f in fs}
            if len(groups)==1 and None not in groups and all(f.get('rpm')==0 and f.get('count')==6 for f in fs):
                self.group=groups.pop()
                self.faults={w:feedback(m,w)['fault'] for w in self.wheels}
                return
        raise ValueError('Нет общей метки или подтверждения покоя')

    def coil_ready(self,coils,key):
        a=coils['agents'].get(key,{})
        for board in [a,*a.get('more',[])]:
            check(board.get('alive') and board['age']<3 and (board.get('mot') or {}).get('ok'),
                  f'Колесо {key} · нет подтверждения контроллера поля')

    def set_speed(self,targets):
        for w,rpm in targets.items():
            self.check_cancel()
            check(math.isfinite(rpm) and 0<rpm<80,'Предел задания 80 об/мин')
            self.started=True
            command=dict(wheel=drive(w),mode='rpm',dir=self.direction(w),rpm=rpm,flip=0,ramp=40)
            if w not in self.targets and tablet.startup_tach(self.config,w):
                command['trial_plan']=self.path.name
            api('motors',command)
            self.targets[w]=rpm

    def watch(self):
        self.check_cancel()
        m=api('motors')
        self.last_reading=dict(ts=time.time(),rim_stop=m.get('rim_stop'),
            motor=next((a.get('mot') for a in m.get('agents',[]) if a['id']==10),None),
            wheels={w:{k:(m['wheels'].get(drive(w)) or {}).get(k) for k in ('mode','rpm','duty')}
                    for w in self.wheels},
            feedback={w:{k:feedback(m,w).get(k) for k in
                        ('rpm','peak_rpm','count','missing','reason','fault','tach')} for w in self.wheels})
        v=controller(m)
        if self.autonomous:
            bridge=next(a for a in m["agents"] if a["id"]==10).get("bridge") or {}
            check(bridge.get("bwr")==0 and bridge.get("bwr2")==0, "Проверьте приём таблиц на №10")
        for w in (1,2):
            if w not in self.wheels:
                check(not any(v[drive(w)]),'Незадействованный выход №10 активен')
        rates={}
        for w in self.wheels:
            f=feedback(m,w)
            command=m['wheels'][drive(w)]
            check(command['mode']=='rpm' and command.get('dir')==self.direction(w)
                  and not command.get('flip') and abs(command['rpm']-self.targets[w])<.02,
                  f"Колесо {w} · привод остановлен или задание изменилось · {m.get('rim_stop') or ''}")
            if drive(w) in m.get("frozen",{}):
                check(self.autonomous and m["frozen"][drive(w)][0]==self.config["tach"][str(w)],
                      "Смена тахометра")
                self.measurement.setdefault('pwm',{})[w]=m['frozen'][drive(w)][1]
                if f.get("tach") is not None:
                    check(f["tach"]==self.config["tach"][str(w)] and f["rpm"] is not None
                          and max(f["rpm"],f["peak_rpm"])<77.5, f"Колесо {w} · проверьте тахометр")
                    rates[w]=f["rpm"]
                    continue
            check(f.get('fault')==self.faults[w] and f.get('aligned',{}).get('group')==self.group
                  and f.get('rpm') is not None,f"Колесо {w} · потеря обратной связи · {f.get('reason')}")
            check(max(f['rpm'],f['peak_rpm'])<80,'Достигнут предел 80 об/мин')
            for a in f.get('missing',[]):
                cause='охлаждение минимум 30 с' if a in f.get('cooling',[]) else 'пропуск связи'
                if a in f.get('disagreeing',[]):cause='расхождение каналов'
                count=f['count']*4
                confirmation=' · сверено с №29' if f.get('verified_tach') else ''
                self.warn(f'№{a} · {cause} · скорость по {count} датчикам{confirmation}')
            self.guards[w].check(f)
            rates[w]=f['rpm']
        if self.field:
            coils=api('coils')
            for key,level in self.config['fields'].items():
                if level:
                    self.coil_ready(coils,key)
                    setting=coils['wheels'][key]
                    check(setting['state']==('+' if level>0 else '-') and not setting.get('ac')
                          and setting['level']==abs(level)*10,'Изменилось задание поля')
                    if time.monotonic()-self.field_at>4:
                        first=coils['agents'][key]
                        for board in [first,*first.get('more',[])]:
                            mot=board['mot']
                            check(not mot.get('wdf') and mot['a'][:2]==[level*10]*2,
                                  f'Колесо {key} · контроллер не подтвердил ШИМ поля')
        return rates

    def hold(self,targets,seconds,phase):
        self.set_speed(targets)
        start=time.monotonic()
        stable=None
        samples=[]
        while time.monotonic()-start<seconds+65:
            time.sleep(.65)
            rates=self.watch()
            if any(abs(rates[w]-r)>2 for w,r in targets.items()):
                stable=None
            elif stable is None:
                stable=time.monotonic()
            elapsed=time.monotonic()-stable if stable else 0
            self.progress(phase,rates=rates,remaining=max(0,math.ceil(10+seconds-elapsed)))
            if elapsed<10:
                samples=[]
                continue
            if not samples:begin=time.time()
            samples.append(rates)
            if elapsed>=10+seconds:
                return begin,time.time(),samples
        raise ValueError('Не удалось получить устойчивый участок')

    def prepare(self):
        w=self.wheels[0]
        steps=[]
        for target in (50,58,64,66,68,70,72):
            begin,end,_=self.hold({w:target},18,f'Настройка колеса {w} · {target} об/мин')
            steps.append(dict(start=begin,end=end,rpm=target))
        return steps

    def tune(self,steps):
        w=self.wheels[0]
        raw=rawfile(steps[0]['start'])
        observations=analyse(raw,steps,.15,w,layout=self.config['layouts'][str(w)])
        scores=[]
        for row in observations[2:]:
            s=tablet.score(row['channels'])
            s['target']=row['rpm']
            scores.append(s)
            self.notes.append(tablet.conclusion(w,s))
        chosen=tablet.best(scores)
        self.notes.insert(0,f"Лучшее измерение {chosen['rpm']} об/мин · уставка {chosen['target']} об/мин")
        result=dict(layout=self.config['layouts'][str(w)],direction=self.direction(w),target=chosen['target'],steps=scores,
                    observations=observations,updated=time.time())
        try:
            rates=[tablet.score(row["channels"])["rpm"] for row in observations]
            geo=rim_passport.build(raw,steps,result["layout"],rates,w,chosen["target"])
            geo.update(updated=result["updated"],rates=rates,direction=self.direction(w))
            result["passport"]=geo
            self.notes.append(f"Радиус {geo['mean']} мм · поправки {sum(r['applied'] for r in geo['rows'])}/24")
        except (ValueError,OSError) as exc:
            self.warn(f"Паспорт не обновлён · {exc}")
        tablet.save(self.path.with_suffix(f'.wheel-{w}.tuning' if self.embedded else '.tuning'),result)
        channels=observations[2+scores.index(chosen)]['channels']
        incomplete=sorted(set(range(1,25))-{c['place'] for c in channels if c['complete']} | set(chosen['missing']))
        if incomplete:self.warn(f'К{w} · неполные данные на местах {incomplete}')
        if not chosen['every']:self.warn(f'К{w} · ни одно место не подтвердило окно на каждом обороте')
        if 'passport' in result and chosen['every']>0 and not incomplete:
            tablet.save(tablet.profile_path(ROOT,w,self.direction(w)),result)
        else:
            self.warn('Неполная калибровка · прежняя уставка сохранена')

    def correction(self,agent):
        values=getattr(self,"offsets",{}).get(agent)
        p=self.config.get("pulse")
        if p:
            offsets=" ".join(map(str,values or [0]*4))
            return f" {offsets} P{p['span']} {p['passes']} {int(p['unique'])} {p['step']}"
        return " "+" ".join(map(str,values)) if values else ""

    def experiment(self):
        targets={}
        for w in self.wheels:
            if self.autonomous:
                targets[w]=self.calibrated[w]
                continue
            targets[w]=self.saved_profile(w).get('target',68)
        self.measurement=dict(targets=targets,group=self.group)
        pulse=self.config.get('pulse')
        if pulse:
            unit='с' if pulse['span']>=30 else 'об.'
            self.notes.append(f"Импульсы · {pulse['span']} {unit} · {pulse['passes']} проходов · шаг {pulse['step']} мс")
        self.hold(targets,4,'Одна ступень · 68 об/мин · стабилизация и замер' if self.single68 else 'Выход на рабочие обороты')
        self.check_cancel()
        for key,level in self.config['fields'].items():
            if level:
                self.check_cancel()
                self.field=True
                api('coils',dict(wheel=key,state='+' if level>0 else '-',level=abs(level)*10,ac=None))
        self.field_at=time.monotonic()
        if self.autonomous:
            return self.island_run(targets)
        self.progress('Подготовка радиотаблиц')
        fleet={a['id']:a for a in api('state')['agents']}
        self.bridge=fleet[10]['ip']
        duration=self.config['seconds']
        turns=round(duration/PERIOD)
        source=self.config['source']
        base=int(time.time())
        for lane,w in enumerate(self.wheels):
            rev=base+lane
            members=[fleet[i] for i in self.ids[w]]
            observer=Observer()
            profile=("pulse-" if pulse else "")+f"phase15-2g-{source}"
            error=observer.start('data',rev,[(v['id'],v['ip'],'') for v in members],512 if pulse else turns,profile,
                                 'from_supply',mode='N1',bridge_ip=self.bridge,port=39724+lane)
            check(not error,error)
            self.streams[w]=(lane,rev,members,observer)
            macs=' '.join(v['mac'].replace(':','') for v in members)
            self.send(self.bridge,f'BWM{lane+1} {rev} {duration+45} E {macs}')
        for _ in range(10):
            time.sleep(.4)
            self.watch()
            ten=next(a for a in api('motors')['agents'] if a['id']==10)
            if all((ten.get('bridge') or {}).get('bwr2' if i else 'bwr')==rev
                   for i,rev,_,_ in self.streams.values()):break
        else:raise RuntimeError('№10 не подтвердил приём таблиц')
        fleet={a['id']:a for a in api('state')['agents']}
        pkt=next(fleet[i]['p3'] for i in self.allids if (fleet[i].get('p3') or {}).get('bc') and fleet[i]['age'] is not None and fleet[i]['age']<2 and fleet[i]['p3']['bc'][3]==self.group)
        _,_,frames=decode(pkt['bc'])
        points,g,off=frames[-1]
        check(g==self.group,'Смена группы времени')
        begin=time.time()+6
        epoch=round(points[0][0]+off+(begin-pkt['t'])*1e6)
        resume={}
        static_names={str(c['agent']):c['names'] for c in station.read_groups('data')
                      if c['kind'] in ('bmi','mpu','icm') and c['agent']}
        for w,(lane,rev,members,observer) in self.streams.items():
            shift=lane*PERIOD/2 if self.config['timing']=='independent' else 0
            a=begin+shift
            b=a+turns*PERIOD
            meta=Path('data/bmi-cal-runs')/f'{rev}-threshold-experiment.json'
            tablet.save(meta,dict(revision=rev,wheel=w,capture_start=a,capture_end=b,source=source,pulse=pulse,gate="phase15",
                                  passport=self.geometry.get(w),clock_group=self.group,epoch_us=epoch+round(shift*1e6),static_names=static_names,
                                  layout=self.config['layouts'][str(w)],rpm=targets[w],settings=self.config))
            self.armed[w]=(meta,b)
            for _ in range(3):
                self.check_cancel()
                for slot,v in enumerate(members):
                    resume[v['id']]=(v['ip'],f"BCRES {v['id']} {rev} {self.group} {slot} {turns} {epoch+round(shift*1e6)} {int(source=='mixed')} {round(60e6/targets[w])}"+self.correction(v["id"]))
                    self.send(v['ip'],f"BCEXP {v['id']} {rev} {self.group} {slot} {turns} {epoch+round(shift*1e6)} {int(source=='mixed')} {round(60e6/targets[w])}"+self.correction(v["id"]))
                time.sleep(.1)
        finish=max(b for _,b in self.armed.values())
        if pulse:self.pulse_end=finish
        self.measurement.update(start=begin,revisions={w:v[1] for w,v in self.streams.items()})
        last_retry=begin
        while time.time()<finish+2.5:
            if not pulse and last_retry+4<time.time()<finish-1:
                self.check_cancel()
                last_retry=time.time()
                for ip,line in resume.values():self.send(ip,line)
            rates=self.watch()
            self.measurement['elapsed']=max(0,min(duration,time.time()-begin))
            live=[]
            for wheel,(_,_,_,obs) in self.streams.items():
                snapshot=obs.snapshot()
                if isinstance(snapshot,dict):
                    live.append(f"Колесо {wheel} · полных таблиц {snapshot['complete']} из {snapshot['closed']}")
            self.progress('Запись статики и переизлучение' if time.time()>=begin else 'Ожидание общего старта',
                          remaining=max(0,math.ceil(finish-time.time())),rates=rates,live=live)
            time.sleep(.6)

    def island_run(self,targets):
        self.measurement=dict(targets=targets,group=self.group)
        self.progress("Сверка тахометров с ободом")
        fleet={a["id"]:a for a in api("state")["agents"]}
        packet=fleet[self.allids[0]]["p3"]
        _,_,frames=decode(packet["bc"])
        points,group,offset=frames[-1]
        check(group==self.group and offset==0 and time.time()-packet["t"]<2.5,
              "Нет свежих меток ведущего на ободе")
        turns=round(self.config["seconds"]/PERIOD)
        begin=time.time()+10
        epoch=round(points[0][0]+(begin-packet["t"])*1e6)
        last_shift=0
        for lane,w in enumerate(self.wheels):
            revision=int(begin)+lane
            last_shift=lane*PERIOD/2 if self.config["timing"]=="independent" else 0
            for slot,agent in enumerate(self.ids[w]):
                command=(f"BCISO {agent} {revision} {group} {slot} {turns} "
                         f"{epoch+round(last_shift*1e6)} {int(self.config['source']=='mixed')} "
                         f"{round(60e6/targets[w])}"+self.correction(agent))
                self.isolated[agent]=(fleet[agent]["ip"],revision,command)
        self.check_cancel()
        api("tablet-freeze",dict(plan=self.path.name))
        pending=set(self.allids)
        while pending and time.time()<begin-4:
            self.watch()
            for agent in pending:
                ip,_,command=self.isolated[agent]
                self.send(ip,command)
            time.sleep(.45)
            fleet={a["id"]:a for a in api("state")["agents"]}
            pending={a for a in pending if fleet.get(a,{}).get("values",{}).get("iso")!=self.isolated[a][1]}
        check(not pending, f"Нет подтверждения автономного старта {sorted(pending)}")
        self.notes.append(f"Метки №{self.allids[0]} · подтверждено {len(self.allids)} плат")
        self.measurement.update(start=begin,revisions={w:self.isolated[self.ids[w][0]][1] for w in self.wheels})
        end=begin+turns*PERIOD+last_shift
        readings={w:[] for w in self.wheels}
        while time.time()<end+1:
            rates=self.watch()
            now=time.time()
            if now>=begin:
                self.measurement['elapsed']=min(self.config['seconds'],now-begin)
                for w in rates:
                    readings[w].append(rates[w])
            if now>begin+1:
                online=[a["id"] for a in api("state")["agents"]
                        if a["id"] in self.isolated and a["age"] is not None and a["age"]<1.5]
                check(not online,f"Внешняя телеметрия обода возобновилась {online}")
            self.progress("Автономно · обод вне сети" if now>=begin else "Подтверждён старт",
                          isolated=self.wheels if now>=begin else [],
                          rates=rates,remaining=max(0,math.ceil(end-now)))
            time.sleep(.6)
        for w,values in readings.items():
            if values:
                self.notes.append(f"К{w} · тахометр №{self.config['tach'][str(w)]} · "
                                  f"среднее {sum(values)/len(values):.2f} об/мин · {min(values):.2f}–{max(values):.2f} об/мин")
        self.notes.append("Изоляция завершена · ожидание журналов после остановки")

    def read_journals(self):
        fields=("version rev group turns done bad a68 b68 a69 b69 radio_rev rounds formed "
                "sent confirmed failed errors missing gaps deciC pauses").split()
        logs=self.island_logs={}
        deadline=time.monotonic()+145
        # After confirmed shutdown only read telemetry and files. A stop
        # request must never discard the results of a completed capture.
        while time.monotonic()<deadline:
            for a in api("state")["agents"]:
                i=a["id"]
                if i not in self.isolated or a.get("age") is None or a["age"]>=3:continue
                raw=a.get("values",{}).get("iso_log")
                if not isinstance(raw,str):continue
                try:values=list(map(int,raw.split(",")))
                except ValueError:continue
                if len(values)!=len(fields):continue
                r=dict(zip(fields,values))
                if (r["version"]==1 and r["rev"]==self.isolated[i][1] and r["group"]==self.group
                    and r["turns"]==round(self.config["seconds"]/PERIOD)):
                    logs[i]=r
            self.progress(f"Выгрузка XYZ · журналов {len(logs)}/{len(self.isolated)}")
            if len(logs)==len(self.isolated):break
            time.sleep(1)
        missing=sorted(set(self.isolated)-set(logs))
        tablet.save(self.path.with_suffix(".island.json"),dict(agents=logs,missing=missing))
        if missing:self.warn(f"Не получены журналы {missing}")
        burst=self.config.get("pulse")
        for i,r in sorted(logs.items()):
            if (r["rev"]!=r["radio_rev"] or r["done"]!=r["turns"] or r["confirmed"]!=(r["rounds"] if burst else r["turns"]) or not r["rounds"]
                or r["bad"] or r["pauses"] or r["errors"]):
                self.warn(f"№{i} · подтверждено {r['confirmed']}/{r['rounds'] if burst else r['turns']} · пауз {r['pauses']}")
        for w in self.wheels:
            rows=[logs[i] for i in self.ids[w] if i in logs]
            if rows:
                hits=sum(r[k] for r in rows for k in ("a68","b68","a69","b69"))
                self.notes.append(f"К{w} · по полученным журналам · отсчётов в секторе {hits} · "
                                  f"таблиц собрано {sum(r['formed'] for r in rows)} · "
                                  f"отправлено {sum(r['sent'] for r in rows)}")
                peak=max(r["deciC"] for r in rows)
                self.notes.append(f"К{w} · журналов {len(rows)}/6 · подтверждений плат "
                                  f"{sum(r['confirmed'] for r in rows)}/{sum(r['rounds'] for r in rows) if burst else 6*rows[0]['turns']} · "
                                  + (f"до {peak/10:.1f} °C" if peak>-1000 else "нет температуры"))

    def analyze_archives(self):
        self.progress('Обработка измерений')
        for w in self.wheels:
            ids=self.ids[w]
            rev=self.isolated[ids[0]][1]
            folder=ROOT/str(rev)
            info=dict(revision=rev,layout=self.config['layouts'][str(w)],direction=self.direction(w),gate='phase15',
                      source=self.config['source'],pulse=self.config.get("pulse"),wheel=w,group=self.group,
                      journal_hits={str(i):[self.island_logs[i][k] for k in ('a68','b68','a69','b69')]
                                    for i in ids if i in self.island_logs})
            records=[dict(type='series',agents=ids,turns=round(self.config['seconds']/PERIOD))]
            result=bmi_capture.export_capture(folder,info,records,autonomous=True)
            if result['state']=='missing':
                self.warn(f'К{w} · нет архива XYZ. Статистика простых недоступна')
                continue
            tablet.save(folder/'island-info.json',dict(info,series=records[0]))
            self.notes.extend(tablet.pulse_notes(result))
            a=result['analysis']
            if not a['complete']:
                self.warn(f'К{w} · неполный архив XYZ · '+', '.join(result['issues'][:6]))
                continue
            t=result['totals']
            self.notes.append(f"К{w} · прямые {t['direct']} из {3*a['sector']} координат ({a['direct_pct']}%) · соседи −1 {t['minus']} / +1 {t['plus']}")
            pct='—' if a['repeat_pct'] is None else str(a['repeat_pct'])+'%'
            self.notes.append(f"Выбрано {a['selected']} · различных {a['distinct']} · повторов {a['repeats']} ({pct})")
            self.notes.append(f"Общие у шести в {a['shared_intervals']} интервалах · пустых {a['empty_intervals']}")
            if a['frequencies']:
                self.notes.append('Частые простые · '+', '.join(f'{v} × {n}' for v,n in a['frequencies'][:5]))
            if a['outliers'] is None:self.notes.append('Недостаточно вариации для оценки выбросов')
            elif a['outliers']:self.warn(f"К{w} · проверьте интервалы {a['outliers']}")
            else:self.notes.append('Выбросов частоты простых по правилу 6 MAD не обнаружено')

    def stop(self):
        pending=sys.exc_info()[1]
        errors=[]
        def attempt(fn):
            try:fn()
            except Exception as exc:errors.append(str(exc))
        if self.started:attempt(lambda:api('motors',{'stop':True,'trial_end':self.path.name}))
        if self.field:attempt(lambda:api('coils',{'off':True}))
        if pending is not None or self.started:
            tablet.event(self.path,'stop' if pending is not None else 'drive_off','worker',
                         (str(pending) or type(pending).__name__) if pending is not None else 'Плановая остановка',
                         phase=self.phase,measurement=self.measurement,reading=self.last_reading,
                         errors=errors,exception=type(pending).__name__ if pending else None)
        # The drive and fields have already been commanded off. Do not cancel
        # the tail of a multi-fragment burst on a normal completion.
        if getattr(self,'pulse_end',0) and sys.exc_info()[1] is None and not errors:
            tail=15 if self.config['pulse']['span']>=5 else 3
            deadline=time.monotonic()+min(tail,max(0,self.pulse_end+tail-time.time()))
            while not errors and time.monotonic()<deadline:
                if self.path.with_suffix('.cancel').exists():break
                attempt(lambda:self.progress('Завершение импульсов и выгрузка журналов'))
                time.sleep(.2)
        for agent,(ip,_,_) in self.isolated.items():
            attempt(lambda:self.send(ip,f"BCEXP {agent} 0 0 0 0 0"))
        for lane,rev,members,observer in self.streams.values():
            for v in members:attempt(lambda:self.send(v['ip'],f"BCEXP {v['id']} 0 0 0 0 0"))
            attempt(lambda:self.send(self.bridge,f'BWM{lane+1} 0'))
            observer.stop()
            if observer.worker:observer.worker.join(1)
        if self.clock:attempt(lambda:api('bmi-cal',dict(action='clock-stop')))
        if self.started:
            # At 50 permille/s a full ramp down can take 20 s, plus telemetry.
            if pending is not None:self.warn(str(pending))
            for _ in range(48):
                self.progress('Ожидание остановки №10')
                m=api('motors')
                v=controller(m)
                if not any(v['a']+v['b']) and all(x['mode']=='off' for x in m['wheels'].values()):
                    api('motors',dict(ramp=self.old))
                    break
                time.sleep(.5)
            else:errors.append('Нет подтверждения остановки №10')
        self.sock.close()
        check(not errors,' · '.join(errors))

    def wait_capture(self,seconds=12):
        # Stop and radio shutdown have already been requested. Files can still
        # receive the last XYZ counters and the pulse trace via acknowledged UDP.
        pending={ROOT/str(rev)/'capture.jsonl':set(self.ids[w])
                 for w,(_,rev,_,_) in self.streams.items()}
        offsets={}
        deadline=time.monotonic()+seconds
        while pending:
            for path,ids in list(pending.items()):
                try:
                    with path.open('rb') as f:
                        f.seek(offsets.get(path,0))
                        while line:=f.readline():
                            if not line.endswith(b'\n'):break
                            offsets[path]=f.tell()
                            if b'"last":1' not in line and b'"last": 1' not in line:continue
                            try:p=json.loads(line)
                            except ValueError:continue
                            if p.get('last')==1 and p.get('run')==int(path.parent.name):
                                ids.discard(p.get('id'))
                except (FileNotFoundError,PermissionError):pass
                if not ids:del pending[path]
            if not pending:return
            if time.monotonic()>=deadline:
                self.warn('Нет финальных пакетов · №'+', №'.join(map(str,sorted(set.union(*pending.values())))))
                return
            time.sleep(.2)

    def run(self):
        try:
            try:
                if self.autonomous:self.ensure_calibration()
                self.start()
                if self.config['prepare']:steps=self.prepare()
                else:self.experiment()
            finally:
                self.stop()
            if self.autonomous:
                self.read_journals()
                self.analyze_archives()
                if self.path.with_suffix('.cancel').exists():
                    self.progress('Остановка после измерений · обработка завершена')
                    return
            self.progress('Обработка измерений')
            if self.config['prepare']:self.tune(steps)
            else:
                if self.armed:self.wait_capture()
                for w,(path,_) in self.armed.items():
                    summary=export(path)
                    folder=ROOT/str(summary['revision'])
                    self.notes.extend(tablet.report(w,folder,summary))
            self.check_cancel()
            self.progress('Настройка завершена' if self.config['prepare'] else 'Опыт завершён')
        except Exception as exc:
            if not tablet.stop_info(self.path):
                tablet.event(self.path,'stop','worker',str(exc) or type(exc).__name__,
                             phase=getattr(self,'phase',None),exception=type(exc).__name__)
            self.warn(str(exc))
            if self.armed and self.streams:
                try:self.wait_capture()
                except OSError as e:self.warn(str(e))
            for path,_ in self.armed.values():
                try:export_sources(path)
                except Exception as e:self.warn(str(e))
            self.progress('Серия прервана')
            raise


def rawfile(start):
    return Path('data/raw')/(datetime.datetime.fromtimestamp(start).strftime('%Y-%m-%d')+'.jsonl')


if __name__=='__main__':
    Trial(sys.argv[1]).run()
