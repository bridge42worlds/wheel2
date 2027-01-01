"""Offline tablet scenarios. All network and actuator endpoints are fakes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import bmi_clock
import bmi_rpm
from coils import Coils
import tablet
import tablet_run as runner
from test_bmi_rpm import packet

IDS=[22,25,23,26,27,28,31,32,33,34,35,36]

def layout(direction,w):
    return [[a,c,4*i+c] for i,a in enumerate(IDS[(w-1)*6:w*6]) for c in range(1,5)]

def frames(i,sec,rpm=68):
    p=packet(rpm,sec*1000000)
    p.update(fw='bmi-cal-air4' if i<30 else 'mpu-cal-air4')
    p['bc'][3]=91
    return p


class Tablet(unittest.TestCase):
    def test_startup_tach_is_assigned_by_the_plan(self):
        with patch.object(tablet, 'wheel_layout', layout):
            recorded = tablet.plan(dict(seconds=60, tach={'1': 77}))
            prepared = tablet.plan(dict(action='prepare'))
            island = tablet.plan(dict(seconds=60, autonomous=True, tach={'1': 31}))
            other = tablet.plan(dict(seconds=60, wheels=[2]))
        self.assertEqual(tablet.startup_tach(island, 1), 31)
        self.assertIsNone(tablet.startup_tach(other, 1))
        self.assertIsNone(tablet.startup_tach(other, 2))
        for plan in (recorded, prepared):
            self.assertEqual(tablet.startup_tach(plan, 1), 29)
            self.assertIsNone(tablet.startup_tach(plan, 2))
            with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'api') as api:
                t = runner.Trial(Path(tmp) / 'saved.plan', plan)
                try:
                    t.set_speed({1: 68})
                    self.assertEqual(api.call_args.args[1]['trial_plan'], 'saved.plan')
                    t.set_speed({1: 70})
                    self.assertNotIn('trial_plan', api.call_args.args[1])
                finally:
                    t.sock.close()

    def test_missing_recovered(self):
        for ids in (IDS[:6],IDS[6:]):
            r=bmi_rpm.Rim(ids)
            for a in ids:r.take(a,frames(a,1),1)
            for a in ids[1:]:r.take(a,frames(a,3),3)
            self.assertAlmostEqual(r.read(3)['rpm'],68,delta=.1)
            self.assertEqual(r.read(3)['missing'],[ids[0]])
            self.assertEqual(r.read(4)['count'],5)
            r.take(ids[0],frames(ids[0],3),4)
            self.assertEqual(r.read(4)['count'],6)
            self.assertEqual(r.read(4)['fault'],0)
            for a in ids[:2]:
                r.take(a,dict(fw=frames(a,4)['fw'],cool=1),4)
            self.assertIsNone(r.read(4)['rpm'])

    def test_hot(self):
        r=bmi_rpm.Rim()
        for a in IDS[:6]:r.take(a,frames(a,1),1)
        r.take(22,dict(fw='bmi-cal-air4',cool=1),1)
        self.assertEqual(r.read(1)['cooling'],[22])
        self.assertAlmostEqual(r.read(1)['rpm'],68,delta=.1)
        r.take(22,frames(22,1),1)
        self.assertEqual(r.read(1)['cooling'],[])

    def test_three_rim_boards_with_independent_meter(self):
        r=bmi_rpm.Rim()
        for n in (1,2,3):
            for a in IDS[:6]:r.take(a,frames(a,n),n)
        meter=dict(id=29,ready=True,at=99.7,gyro=69.,period=66.,errors=0)
        def read(**changes):
            with patch('time.time',return_value=100):
                return r.read(3,tachometers=[dict(meter,**changes)])
        for a in (22,25,28):r.suspect[a]=74.
        f=read()
        self.assertEqual((f['count'],f['verified_tach'],f['peak_rpm']),(3,29,74.))
        self.assertEqual(f['missing'],[22,25,28])
        runner.SeriesSpeed(IDS[:6],77.5).check(f)
        self.assertIsNone(r.read(3)['rpm'])
        for bad in [dict(at=98),dict(id=31),dict(ready=False),dict(errors=1),
                    dict(gyro=45),dict(period=81),dict(gyro=float('nan'))]:
            self.assertIsNone(read(**bad)['rpm'])
        r.suspect[27]=73.
        self.assertIsNone(read()['rpm'])
        r.suspect.clear()
        self.assertEqual(r.read(3)['count'],6)

    def test_plan(self):
        for args in [dict(wheels=[1,2],action='prepare'),dict(fields={'2':10}),
                     dict(fields={'1':101}),dict(seconds=301),dict(source='bad')]:
            with self.assertRaises(ValueError):tablet.plan(dict({'seconds':60},**args))
        with patch.object(tablet,'wheel_layout',layout):
            p=tablet.plan(dict(seconds=90,wheels=[1,2],fields={'1':50,'2':-25},timing='together'))
            self.assertEqual(p['source'],'direct')
            self.assertEqual(len(p['layouts']['2']),24)
            self.assertEqual(p['directions'],{'1':1,'2':1})
            reverse=tablet.plan(dict(action='prepare',wheels=[2],directions={'2':-1}))
            self.assertEqual(reverse['directions'],{'2':-1})
            self.assertEqual(reverse['layouts']['2'],p['layouts']['2'])
            for bad in (None,[],{}, {'2':1},{'1':1,'2':-1},{'1':True},{'1':0},{'1':'-1'},{'1':2}):
                with self.assertRaises(ValueError):tablet.plan(dict(seconds=60,directions=bad))

    def test_signed_profile_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            mapped=layout('from_supply',1)
            tablet.save(Path(tmp)/'wheel-1.json',dict(target=70,layout=mapped))
            self.assertFalse(tablet.wheel_profile(tmp,1,-1,mapped))
            reverse=tablet.profile_path(tmp,1,-1)
            tablet.save(reverse,dict(target=66,direction=-1,layout=mapped))
            self.assertEqual(tablet.wheel_profile(tmp,1,1,mapped)['target'],70)
            self.assertEqual(tablet.wheel_profile(tmp,1,-1,mapped)['target'],66)
            self.assertFalse(tablet.wheel_profile(tmp,1,-1,mapped[::-1]))
            tablet.save(reverse,dict(target=66,direction=1,layout=mapped))
            self.assertFalse(tablet.wheel_profile(tmp,1,-1,mapped))

    def test_dual_clock(self):
        self.addCleanup(bmi_clock.stop)
        boards={}
        control=dict(next_cid=20,desired={})
        for i in IDS:
            c=dict(cid=1,role=0,run=0,mode=0)
            control['desired'][str(i)]=c
            boards[str(i)]=dict(id=i,fw=frames(i,1)['fw'],registered=True,ip='fake',values=c,tel_t=runner.time.time())
        boards['10']=dict(id=10,ip='fake',registered=True,fw='bmi-bridge4',last=runner.time.time(),
            mtel=dict(role=3,rcap=1,bclk=[0,0,0],mot=dict(ok=1,a=[0]*3,b=[0]*3)))
        send=Mock()
        with patch.object(bmi_clock.bmi_layout,'_wheel_map',lambda d,w:(layout(d,w),'BMI160' if w==1 else 'MPU6500')):
            bmi_clock.start(boards,control,IDS,300,False,10,send)
        self.assertEqual(len(bmi_clock.active),12)
        self.assertIn(' 12 300',send.call_args.args[0])

    def test_dual_clock_with_rim_leader(self):
        self.addCleanup(bmi_clock.stop)
        boards = {}
        control = dict(next_cid=20, desired={})
        for wheel, version in ((1, "bmi-cal-air5"), (2, "mpu-cal-air5")):
            ids = IDS[(wheel-1)*6:wheel*6]
            for agent in ids:
                key = str(agent)
                c = dict(cid=1, role=0, run=0, mode=0)
                control["desired"][key] = c
                boards[key] = dict(id=agent, fw=version, registered=True, ip="fake",
                                   values=c, tel_t=runner.time.time())
        send = Mock()
        with patch.object(bmi_clock.bmi_layout, "_wheel_map",
                          lambda d,w: (layout(d,w), "BMI160" if w==1 else "MPU6500")):
            boards[str(IDS[-1])]["fw"] = "mpu-cal-air4"
            with self.assertRaisesRegex(ValueError, "cal-air5"):
                bmi_clock.start(boards, control, IDS, 60, False, IDS[0], send)
            self.assertFalse(bmi_clock.active)
            boards[str(IDS[-1])]["fw"] = "mpu-cal-air5"
            bmi_clock.start(boards, control, IDS, 60, False, IDS[0], send)
        self.assertEqual(len(bmi_clock.active), 12)
        self.assertEqual([r["id"] for r in bmi_clock.status(boards, control) if r["leader"]], [IDS[0]])
        send.assert_not_called()

    def test_prepare_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tablet,'wheel_layout',layout):
            path=Path(tmp)/'t.plan'
            tablet.save(path,tablet.plan(dict(action='prepare',wheels=[2])))
            trial=runner.Trial(path)
            self.addCleanup(trial.sock.close)
            def sample(speed):
                return dict(rpm=speed,channels=[dict(place=i,hits=20 if speed==70 else 19,turns=20,
                                                     measured_rpm=speed,complete=True) for i in range(1,25)])
            with (patch.object(runner,'ROOT',path.parent),
                  patch.object(trial,'hold',return_value=(1,20,[])),
                  patch.object(runner.rim_passport,'build',return_value=dict(rows=[],mean=182)) as make,
                  patch.object(runner,'analyse',side_effect=lambda raw,steps,g,w,layout:[sample(s["rpm"]) for s in steps])):
                trial.tune(trial.prepare())
                saved=tablet.load(path.parent/'wheel-2.json')
                self.assertEqual(saved['target'],70)
                self.assertEqual(saved['passport']['mean'],182)
                self.assertEqual(make.call_args.args[3],[50,58,64,66,68,70,72])
                self.assertEqual(len(saved['steps']),5)

    def test_speed_cap_and_second(self):
        from motors import Motors
        log=[]
        report=dict(rpm=68.,peak_rpm=70.,fault=0,aligned=dict(group=91))
        m=Motors(lambda:[("test","dummy",True)],lambda line,ip:log.append(line),lambda w:None,
                 rim2_fn=lambda:report,log=lambda s:None)
        m.set(dict(wheel='b',mode='rpm',rpm=72))
        m.tick()
        m.tick()  # First tick sets feedforward, second closes the loop.
        self.assertTrue(m.st['b']['fb'])
        report['peak_rpm']=80
        m.tick()
        self.assertEqual(m.st['b']['mode'],'off')
        self.assertIn("MOT a=0 b=0 ",log[-1])

    def test_report(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            tablet.save(d/'windows.json',dict(channels=[dict(place=i,hits=9 if i==19 else 10,turns=10,
                       complete=True,measured_rpm=68) for i in range(1,25)]))
            xyz=np.zeros((200,3),dtype='<i2')
            xyz[:,0]=16000
            xyz[100,0]+=150
            xyz.tofile(d/'static8.bin')
            tablet.save(d/'static8-index.json',[dict(lsb=16000,hz=500)])
            result=' '.join(tablet.report(1,d,dict(capture={'state':'partial'},primes=15,static_missing=3)))
            for part in ['№19 ×1','Неполная сверка','всплеск','пропущено 3']:
                self.assertIn(part,result)

    def test_worker(self):
        for wheels in [[1],[2],[1,2]]:
            for mode in ['independent','together']:
                with self.subTest(wheels=wheels,mode=mode):
                    self.simulate(wheels,mode)

    def test_autonomous_worker(self):
        for wheels in [[1],[2],[1,2]]:
            for mode in ['independent','together']:
                with self.subTest(wheels=wheels,mode=mode):
                    self.simulate(wheels,mode,True)

    def test_status_sharing_violation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'trial.status'
            tablet.save(path,dict(n=1))
            replace=tablet.os.replace
            attempts=[]
            def transient(src,dst):
                attempts.append(1)
                if len(attempts)<3:raise PermissionError()
                replace(src,dst)
            with patch.object(tablet.os,'replace',side_effect=transient):tablet.save(path,dict(n=2))
            self.assertEqual(tablet.load(path),dict(n=2))
            self.assertEqual(list(path.parent.glob('*.tmp')),[])

    def test_saved_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'threshold-experiments'
            ident='1798556799795076000'
            p=root/(ident+'.plan')
            plan=dict(seconds=120,autonomous=True,wheels=[1],fields={'1':0})
            tablet.save(p,plan)
            tablet.save(root/'123.plan',dict(plan,prepare=True))
            tablet.save(p.with_suffix('.status'),dict(phase='Серия прервана'))
            self.assertIsNone(tablet.history(tmp)['items'][0]['elapsed'])
            self.assertEqual(tablet.history(tmp)['items'][0]['directions'],{})
            plan.update(directions={'1':-1})
            tablet.save(p,plan)
            self.assertEqual(tablet.history(tmp)['items'][0]['directions'],{'1':-1})
            tablet.save(p.with_suffix('.recovered.json'),dict(measurement=dict(elapsed=120,revisions={'1':99})))
            tablet.save(root/'99'/'sources.json',dict(state='complete',analysis=dict(complete=True,frequencies=[[3,5],[17,1]])))
            self.assertEqual([x['id'] for x in tablet.history(tmp)['items']],[ident])
            report=tablet.history(tmp,ident)
            self.assertEqual(report['phase'],'Отчёт восстановлен')
            self.assertEqual(report['original'],'Серия прервана')
            self.assertEqual(report['reports'][0]['maximum'],17)
            self.assertEqual(report['plan'],plan)
            self.assertFalse(tablet.history(tmp,'../'+ident)['ok'])

    def test_cancel_after_shutdown_preserves_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            job=runner.Trial.__new__(runner.Trial)
            job.path=Path(tmp)/'1.plan'
            job.config=dict(prepare=False)
            job.autonomous=True
            job.ensure_calibration=job.start=job.experiment=Mock()
            job.stop=lambda:job.path.with_suffix('.cancel').touch()
            job.progress=Mock()
            job.isolated={}
            job.wheels=[]
            job.alerts=[]
            job.notes=[]
            with patch.object(runner,'api',return_value={'agents':[]}):
                job.run()
            self.assertTrue(job.path.with_suffix('.island.json').exists())
            job.progress.assert_called_with('Остановка после измерений · обработка завершена')

    def test_first_autonomous_run(self):
        for wheels in [[1],[1,2]]:
            self.simulate(wheels,'together',True,'new')

    def test_incomplete_autocalibration(self):
        self.simulate([2],'independent',True,'incomplete')

    def test_pulse_cycle(self):
        for island in [False,True]:
            self.simulate([1],'independent',island,pulse={})
            self.simulate([1,2],'together',island,pulse=dict(span=5,passes=8,step=16,unique=True))

    def test_independent_drive_directions(self):
        for island in (False,True):
            for a,b in ((1,-1),(-1,1),(-1,-1)):
                with self.subTest(island=island,a=a,b=b):
                    self.simulate([1,2],'together',island,pulse={},directions={'1':a,'2':b})
        self.simulate([1,2],'independent',True,'new',directions={'1':-1,'2':1})
        self.simulate([1],'independent',True,'new',directions={'1':-1})
        self.simulate([2],'independent',directions={'2':-1})

    def test_independent_field_polarities(self):
        for island in (False,True):
            for a,b in ((-25,50),(25,-50),(0,-5),(-5,-20),(0,0)):
                with self.subTest(island=island,a=a,b=b):
                    self.simulate([1,2],'independent',island,directions={'1':1,'2':-1},fields={'1':a,'2':b})

    def test_five_minute_pulse_recording(self):
        self.simulate([1],'independent',pulse={},fields={'1':0},seconds=300,source='direct')

    def simulate(self,wheels,mode,island=False,calibration=None,pulse=None,directions=None,fields=None,
                 seconds=15,source='mixed'):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/'p.plan'
        with patch.object(tablet,'wheel_layout',layout):
            plan=tablet.plan(dict(seconds=seconds,wheels=wheels,timing=mode,autonomous=island,pulse=pulse,
                                  directions=directions or {str(w):1 for w in wheels},
                                  tach={str(w):40+w for w in wheels} if island else {},
                                  fields=fields or {str(w):10*w for w in wheels},source=source))
        tablet.save(path,plan)
        profiles={}
        for w in wheels:
            mapped=plan["layouts"][str(w)]
            rows=[dict(agent=a,channel=c,place=p,applied=True,correction=.25*c) for a,c,p in mapped]
            profiles[w]=dict(wheel=w,target=68,version=1,rows=rows,layout=mapped,mean=180)
            if not calibration:
                d=plan['directions'][str(w)]
                tablet.save(tablet.profile_path(path.parent,w,d),dict(direction=d,layout=mapped,target=68,passport=profiles[w]))
        def samples(raw,steps,g,w,layout):
            self.assertEqual(layout,plan["layouts"][str(w)])
            self.assertEqual([s['rpm'] for s in steps],[50,58,64,66,68,70,72])
            self.assertTrue(all(x['state']=='off' for x in coils.values()))
            return [dict(rpm=s['rpm'],channels=[dict(place=i,turns=20,hits=20 if s['rpm']==68 else 19,
                    measured_rpm=s['rpm'],complete=calibration!='incomplete' or i!=19) for i in range(1,25)]) for s in steps]
        trial=runner.Trial(path)
        trial.sock.close()
        trial.sock=Mock()
        now=[100.]
        motors={k:dict(mode='off',rpm=0) for k in ('a','b')}
        controller=Coils(lambda:{},Mock(),log=lambda s:None)
        coils=controller.st
        applied={}
        bridge=dict(bwr=0,bwr2=0)
        frozen={}
        any_start=[float('inf')]
        ack={}
        messages=[]
        def send(ip,line):
            messages.append(line)
            if line.startswith('BCISO '):ack[int(ip)]=int(line.split()[2])
            if line.startswith('BWM'):bridge['bwr' if line[3]=='1' else 'bwr2']=int(line.split()[1])
        trial.send=send
        def api(route,data=None):
            if route=='station':return dict(tachometers=[dict(id=40+w,ready=True) for w in wheels])
            if route=='tablet-freeze':
                any_start[0]=now[0]
                frozen.update({runner.drive(w):[40+w,650] for w in wheels})
                return {}
            if route=='bmi-cal' and data['action']=='clock' and island:
                self.assertEqual(data['leader'],data['agents'][0])
            if route=='motors':
                if data and 'wheel' in data:
                    key={'a':'1','b':'2'}[data['wheel']]
                    self.assertEqual((data['dir'],data['flip']),(plan['directions'][key],0))
                    motors[data['wheel']]=data
                if data and data.get('stop'):
                    for key in motors:motors[key]=dict(mode='off',rpm=0)
                m=dict(agents=[dict(id=10,alive=True,temp=40,age=0,bridge=bridge,
                    mot=dict(ok=True,wdf=False,a=[0]*3,b=[0]*3))],pair='free',swap=False,mod=False,
                    phase_on=False,wd=5,wheels=motors,ramp=10)
                for w in wheels:
                    rpm=motors[runner.drive(w)]['rpm']
                    m['rim_feedback' if w==1 else 'rim_feedback2']=dict(count=6,rpm=rpm,peak_rpm=rpm,fault=0,
                      aligned=dict(state='matched',group=91,end_us=int(now[0]*1e6),rates={i:rpm for i in trial.ids[w]}))
                    if frozen:
                        m["frozen"]=frozen
                        m['rim_feedback' if w==1 else 'rim_feedback2']=dict(rpm=rpm,peak_rpm=rpm,tach=40+w)
                return m
            if route=='coils':
                if data and 'wheel' in data:
                    key=data['wheel']
                    controller.set(**data)
                    line,duty,_=controller.cmd(coils[key])
                    self.assertIn(f"MOT a={plan['fields'][key]*10} b=0 ",line)
                    applied[key]=duty
                if data and data.get('off'):controller.all_off('test')
                return dict(wheels=coils,agents={k:dict(alive=True,age=0,mot=dict(ok=True,
                            a=[controller.cmd(s)[1]]*2+[2])) for k,s in coils.items()})
            if route=='state':
                if island:
                    if now[0]>any_start[0]+30:
                        return dict(agents=[dict(id=i,age=0,values=dict(iso_log=
                            f"1,{ack[i]},91,17,17,0,21,22,23,24,{ack[i]},17,17,17,17,0,0,0,0,530,0"))
                            for i in trial.allids])
                    if now[0]>any_start[0]+8:return dict(agents=[])
                    return dict(agents=[dict(id=i,age=0,ip=str(i),fw='bmi-cal-air5',values=dict(iso=ack.get(i,0),geo=1,journal=1,run=0,pulse=1),
                         p3=dict(t=now[0],**frames(i,1))) for i in trial.allids]+
                         [dict(id=40+w,age=0,fw='rim-tach1',registered=True) for w in wheels])
                return dict(agents=[dict(id=i,age=0,ip=str(i),kind='S',mac=str(i),fw=frames(i,1)['fw'].replace('air4','air5'),values=dict(geo=1,pulse=1),
                    p3=dict(t=now[0],**frames(i,1))) for i in IDS+[8,10]])
            return {}
        clock=Mock()
        clock.time.side_effect=clock.monotonic.side_effect=lambda:now[0]
        clock.sleep.side_effect=lambda n:now.__setitem__(0,now[0]+n)
        with (patch.object(runner,'api',api),patch.object(runner,'time',clock),
              patch.object(runner,'Observer') as observer,patch.object(runner,'ROOT',path.parent),
              patch.object(runner,'analyse',side_effect=samples) as analysis,
              patch.object(runner.rim_passport,'build',side_effect=lambda raw,steps,m,r,w,t:profiles[w]),
              patch.object(runner,'Path',lambda s:path.parent),
              patch.object(trial,'wait_capture'),patch.object(runner,'export',return_value=dict(revision=1)),patch.object(tablet,'report',return_value=[])):
            observer.return_value.start.return_value=None
            if calibration=='incomplete':
                with self.assertRaisesRegex(RuntimeError,'нет полного паспорта'):trial.run()
                self.assertFalse(ack or frozen)
                self.assertTrue(all(x['mode']=='off' for x in motors.values()))
                return
            trial.run()
            if seconds==300:
                self.assertEqual(trial.measurement['elapsed'],300)
                self.assertEqual(tablet.load(path.with_suffix('.status'))['phase'],'Опыт завершён')
                self.assertIsNone(tablet.stop_info(path))
                self.assertIn('drive_off',[r['kind'] for r in tablet.events(path)])
            self.assertEqual(tablet.load(path.with_suffix('.status'))['directions'],plan['directions'])
            self.assertEqual(tablet.load(path.with_suffix('.status'))['fields'],plan['fields'])
            self.assertEqual(applied,{k:10*v for k,v in plan['fields'].items() if v})
            self.assertEqual(analysis.call_count,len(wheels) if calibration and wheels!=[1] else 0)
        self.assertTrue(all(x['mode']=='off' for x in motors.values()))
        self.assertTrue(all(x['state']=='off' for x in coils.values()))
        if island:
            observer.assert_not_called()
            self.assertEqual(len(tablet.load(path.with_suffix(".island.json"))["agents"]),len(trial.allids))
            self.assertEqual(set(ack),set(trial.allids))
            self.assertTrue(any("отсчётов в секторе 540" in n and "отправлено 102" in n for n in trial.notes))
            self.assertFalse(any(line.startswith('BWM') for line in messages))
        for line in messages:
            if line.startswith(('BCISO ','BCEXP ','BCRES ')) and line.split()[2]!='0':
                self.assertEqual(line.split(" P")[0].split()[9:],[] if calibration and wheels==[1] else ['25','50','75','100'])
        epochs={line.split()[6] for line in messages if line.startswith('BCISO' if island else 'BCEXP') and line.split()[2]!='0'}
        self.assertEqual(len(epochs),1 if mode=='together' else len(wheels))
        if pulse is not None:
            commands=[line for line in messages if line.startswith('BCISO' if island else 'BCEXP') and line.split()[2]!='0']
            self.assertTrue(all(x.endswith(' P5 8 1 16' if pulse else ' P1 16 0 24') for x in commands))
            self.assertFalse(any(line.startswith('BCRES') for line in messages))

if __name__=='__main__':unittest.main()
