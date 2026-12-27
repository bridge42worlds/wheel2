import datetime
import json,time,urllib.request as u,math,statistics,sys
from pathlib import Path
sys.path.insert(0,'server')
from bmi_cal import decode
from bmi_layout import wheel_layout
def api(path,d=None):
 return json.load(u.urlopen(u.Request('http://127.0.0.1:8090/api/'+path,data=json.dumps(d).encode() if d else None,headers={'Content-Type':'application/json'}),timeout=90 if d and d.get('action')=='stop' else 3))
ids=[22,25,23,26,27,28]; layout=wheel_layout('from_supply')
def motor(m):
 a=next(a for a in m['agents'] if a['id']==10); v=a['mot']
 assert a['alive'] and a['age']<2.5 and a['temp']<60 and v['ok'] and not v['wdf'] and not any(v['b']),'controller'
 assert m['pair']=='free' and not m['swap'] and not m['mod'] and not m['phase_on'] and m['wd']==5
 return v['a']
if not __debug__:raise RuntimeError('Checks must be enabled')
source=sys.argv[3] if len(sys.argv)>3 else "direct"
if source not in ("direct","mixed"):raise ValueError("source")
seconds=int(sys.argv[1])
if not 15<=seconds<=300:raise ValueError('Длительность 15–300 секунд')
cancel=Path(sys.argv[2])
def check_cancel():
 if cancel.exists():raise RuntimeError('Остановлено оператором')
check_cancel()
fleet={a['id']:a for a in api('state')['agents']}
assert all(fleet[i]['fw']=='bmi-cal-air2' and fleet[i]['age']<3 for i in ids)
assert fleet[8]['kind']=='S' and fleet[8]['age']<3
m=api('motors');old=m['ramp'];assert not any(motor(m)) and all(w['mode']=='off' for w in m['wheels'].values())
assert all(w['state']=='off' for w in api('coils')['wheels'].values())
clock=api('bmi-cal',dict(action='clock',agents=ids,seconds=540,leader=10))
results=[]; t0=time.time(); cap=False;begin=None;finish=None;motor_ip=None;members=[];rev=int(t0);turns=round(seconds/.882353)
try:
 for _ in range(15):
  f=api('motors')['rim_feedback']
  if f and f.get('aligned',{}).get('state')=='matched' and f['rpm']==0:break
  time.sleep(1)
 else:raise RuntimeError('no initial sync')
 group=f['aligned']['group'];fault=f['fault']
 import socket
 from prime_watch import Observer
 obs=Observer();sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
 def send(ip,msg):sock.sendto(msg.encode(),(ip,5007))
 sys.path.insert(0,'tools')
 from bmi_top_scan import analyse
 from rim_series_speed import SeriesSpeed
 speed_guard=SeriesSpeed(ids)
 raw=Path('data/raw')/(datetime.datetime.now().strftime('%Y-%m-%d')+'.jsonl')
 target=68.; settled=None;history=[];last=0
 check_cancel()
 assert api('motors',dict(wheel='a',mode='rpm',dir=1,rpm=target,flip=0,ramp=40))['ok']
 while time.time()-t0<seconds+180:
  check_cancel()
  time.sleep(.6);m=api('motors');out=motor(m);f=m['rim_feedback'];w=m['wheels']['a']
  assert w['mode']=='rpm' and abs(w['rpm']-target)<.02,(m['rim_stop'],w)
  assert f and f['fault']==fault and f.get('aligned',{}).get('group')==group and f['rpm'] is not None,f
  warning=speed_guard.check(f)
  if warning:print(warning,flush=True)
  boards=[v for v in api('state')['agents'] if v['id'] in ids]
  assert len(boards)==6 and all(v['age']<2.5 and v['values']['temp']<60 for v in boards)
  now=time.time()
  if begin and now>=finish+2.5:
   results.append(dict(start=begin,end=finish,rpm=68,pwm=round(statistics.mean(v for t,r,v in history if t>=begin)),feedback=history));break
  if now-t0<35 or now-last<15:continue
  last=now
  test=analyse(raw,[dict(start=now-14,end=now,rpm=68)])[0]['channels']
  periods=[c['measured_rpm'] for c in test if c.get('measured_rpm')]
  assert len(periods)==24
  measured=statistics.median(periods)
  print('period rpm',round(measured,3),'set',target,'duty',out[1],flush=True)
  check_cancel()
  if abs(68-measured)>.35:
   target=round(max(65,min(72,target+68-measured)),2)
   assert api('motors',dict(wheel='a',mode='rpm',dir=1,rpm=target,flip=0))['ok']
   if abs(68-measured)>1:settled=None
  elif settled is None:settled=now
  history.append((now,measured,out[1]))
  if settled and now-settled>=14 and not begin:
   state=api('state');agents={v['id']:v for v in state['agents']}
   assert agents[8]['age']<2 and agents[8]['kind']=='S'
   members=[agents[i] for i in ids];motor_ip=agents[10]['ip']
   assert all(v['fw']=='bmi-cal-air2' for v in members)
   assert not obs.start('data',rev,[(v['id'],v['ip'],'') for v in members],turns,'threshold-0.15g-2g-'+source,'from_supply',mode='N1',bridge_ip=motor_ip)
   send(motor_ip,f"BWM1 {rev} {seconds+45} E "+' '.join(v['mac'].replace(':','') for v in members))
   for trial in range(12):
    time.sleep(.2)
    ten=next(v for v in api('motors')['agents'] if v['id']==10)
    if (ten.get('bridge') or {}).get('bwr')==rev:break
   else:raise RuntimeError('bridge not armed')
   pkt=next(v for v in api('state')['agents'] if v['id']==22)['p3']
   _,_,frames=decode(pkt['bc']);points,g,offset=frames[-1];assert g==group
   begin=time.time()+7
   epoch=round(points[0][0]+offset+(begin-pkt['t'])*1e6)
   finish=begin+turns*.882353
   for repeat in range(3):
    check_cancel()
    for slot,v in enumerate(members):
     send(v['ip'],f"BCEXP {v['id']} {rev} {group} {slot} {turns} {epoch} {int(source=='mixed')}")
    time.sleep(.12)
   print('experiment',rev,begin,finish,flush=True)
 else:raise RuntimeError('speed did not settle')

finally:
 api('motors',{'stop':True})
 if motor_ip:
  for v in members:send(v['ip'],f"BCEXP {v['id']} 0 0 0 0 0")
  send(motor_ip,'BWM1 0'); obs.stop()
 for _ in range(45):
  time.sleep(.5);m=api('motors')
  if not any(motor(m)) and all(w['mode']=='off' for w in m['wheels'].values()):break
 print('end',motor(m),m['rim_stop'],flush=True)
 if not any(motor(m)):api('motors',{'ramp':old})
 api('bmi-cal',{'action':'clock-stop'})
 path=Path('data/bmi-cal-runs');path.mkdir(exist_ok=True);dest=path/(str(round(t0))+'-threshold-experiment.json')
 dest.write_text(json.dumps(dict(start=t0,revision=rev,source=source,layout=layout,capture_start=begin,capture_end=finish,clock=clock,steps=results)),encoding='utf8');print(dest,flush=True)
 if begin:
  from threshold_report import export_sources
  if obs.worker:obs.worker.join(1)
  print('capture',export_sources(dest),flush=True)
 if cap:
  profile=api('bmi-cal',{'action':'stop'})
  dest.with_suffix('.fit.json').write_text(json.dumps(profile),encoding='utf8')
  print('fit',profile.get('fitted'),profile.get('positions'),profile.get('advice',{}).get('reason'),flush=True)




if results:
 from threshold_report import export
 export(dest)
