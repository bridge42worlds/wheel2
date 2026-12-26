"""Run after compiling test_bmi_windows.cpp (-DBMI_AIR_REPLAY) and test_bmi_air.cpp."""
import math, subprocess, tempfile, json, os, struct
from bmi_air_watch import Turn, HEADER, AIR
from test_bmi_cal import Path,bc,wheel
ids=list(range(11,17))
angles=[i*15+1.08*math.sin(1.82*i)+.26*math.sin(.94*i) for i in range(24)]
profile=bc.analyse(ids,wheel(ids,offsets=angles))
profile.update(version=1,active=False,agents=ids,width_deg=18,range_g=8,
               info={str(i):dict(mac=str(i)) for i in ids})
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp)/'bmi-cal'
    d.mkdir()
    (d/'1.json').write_text(json.dumps(profile),encoding='utf8')
    reg={str(i):dict(registered=True,id=i,fw='bmi-air1',ip=str(i),last=bc.time.time()) for i in ids}
    lines=[]
    bc.dispatch(tmp,'1.json',reg,lambda line,ip: lines.append(line))
    assert [int(s.split()[-1]) for s in lines]==list(range(6))
    reg['11']['fw']='bmi-win1'
    try: bc.dispatch(tmp,'1.json',reg,lambda *_:None)
    except ValueError: pass
    else: raise AssertionError('mixed firmware')
payload=' '.join(map(str,angles))+'\n74\n'+'\n'.join(bc.window_commands(profile,42).values())+'\n'
run=subprocess.run([str(root/'build/bw_air.exe'),'drift'],input=payload,text=True,capture_output=True,check=True)
rows=[list(map(int,s.split())) for s in run.stdout.splitlines()]
assert len(rows)==5784
print([t+w for i,n,t,w,_,_ in rows if n==0 and i%4==3])
# Preserve physical order across the 360-degree seam. Simulate raw XYZ near top.
import random
rng=random.Random(25)
events=[]
cells={}
for i,n,t,w,valid,peak in rows:
    assert valid and peak<1020
    primes=cells.setdefault((i//4,n),[])
    for k in range(round(w*.0016)):
        a=math.radians(18*((k+.5)/(w*.0016)-.5))
        x=.163*(74*math.pi/30)**2/9.80665-math.cos(a)
        y=math.sin(a)
        for g in [x*math.cos(i)-y*math.sin(i)+.03,x*math.sin(i)+y*math.cos(i)-.04,.05]:
            v=abs(round(4096*(g+rng.gauss(0,.004))))
            for q in ([v] if v%2 else [v,v-1,v+1]):
                if q>1 and all(q%d for d in range(2,math.isqrt(q)+1)):
                    primes.append(q)
    if i%4==3:
        events.append(((t+w)//1000+3,i//4,n+1,len(primes),*primes))
events.sort()
print('cell min/max/mean', min(map(len,cells.values())), max(map(len,cells.values())),
      sum(map(len,cells.values()))/len(cells))
trace=root/'build/air-trace.bin'
subprocess.run([str(root/'build/air.exe')],env=dict(os.environ,BMI_AIR_TRACE=str(trace)),input=''.join(' '.join(map(str,e))+'\n' for e in events),text=True,check=True)

# Decode the actual wire representation produced by the firmware logic.
turns={}
incomplete=Turn()
conflict=Turn()
with trace.open("rb") as f:
    while record:=f.read(8):
        ms,n=struct.unpack("<II",record)
        wire=f.read(n)
        magic,rev,num,h,kind,src,*_=HEADER.unpack_from(wire)
        assert turns.setdefault(num,Turn()).add(ms/1000,wire)
        if num==1:
            if kind!=AIR or src!=2:
                assert incomplete.add(ms/1000,wire)
            assert conflict.add(ms/1000,wire)
            if kind==AIR and src==2:
                assert conflict.add(ms/1000,wire[:-1]+bytes([wire[-1]^1]))
assert len(turns)==240
for i,t in turns.items():
    row=t.report(turns[i+1].start if i<240 else None)
    assert row["verified"] and row["before_next"] is not False
assert not incomplete.report()["verified"] and incomplete.report()["air"]==5
assert not conflict.report()["verified"] and conflict.report()["conflicts"]
assert not Turn().add(0,b"bad")
print("observer verified 240 turns, missing and corrupted copies rejected")
