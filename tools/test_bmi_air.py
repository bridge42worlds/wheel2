"""Run after compiling test_bmi_windows.cpp (-DBMI_AIR_REPLAY) and test_bmi_air.cpp."""
import math, subprocess, tempfile, json, os, struct
from bmi_air_watch import Turn, HEADER, DATA, AIR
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
    for board in reg.values():
        board['fw']='bmi-air2'
    for n in (1,240,1480,3000):
        lines=[]
        bc.dispatch(tmp,'1.json',reg,lambda line,ip: lines.append(line),turns=n)
        assert [s.split()[-2:] for s in lines]==[[str(k),str(n)] for k in range(6)]
    assert len(bc.windows(tmp,reg)['boards'])==6
    for n in (0,False,1.5,3001):
        try:bc.dispatch(tmp,'1.json',reg,lambda *_:None,turns=n)
        except ValueError:pass
        else:raise AssertionError('invalid turn count')
    reg['11']['fw']='bmi-air1'
    try:bc.dispatch(tmp,'1.json',reg,lambda *_:None)
    except ValueError:pass
    else:raise AssertionError('mixed radio firmware')
    lines=[]
    bc.dispatch(tmp,'1.json',reg,lambda line,ip: lines.append(line),turns=0,stop=True)
    assert lines==[f'BW1 {i} 0' for i in ids]
payload=' '.join(map(str,angles))+'\n74\n'+'\n'.join(
    f'{cmd} {slot} 240' for slot,cmd in enumerate(bc.window_commands(profile,42).values()))+'\n'
run=subprocess.run([str(root/'build/bw_air.exe'),'drift'],input=payload,text=True,capture_output=True)
if run.returncode:raise RuntimeError(run.stderr)
# Keep actual FIFO-derived payloads and measured local capture times.
rows=[list(map(int,s.split())) for s in run.stdout.splitlines() if not s.startswith("B ")]
assert len(rows)==5784 and all(valid and peak<1020 for _,_,_,_,valid,peak in rows)
centers=[abs(math.remainder((t+w/2)*74*6e-6-angles[i],360)) for i,n,t,w,_,_ in rows]
ordered=sorted((t,t+w,i) for i,n,t,w,_,_ in rows)
assert all(j==(i+1)%24 for (_,_,i),(_,_,j) in zip(ordered,ordered[1:]))
overlap=min(stop-start for (_,stop,_),(start,_,_) in zip(ordered,ordered[1:]))
assert max(centers)<.6 and overlap>0
print('tracker peak error deg',round(max(centers),4),'min overlap us',overlap)
events=sorted(tuple(map(int,s.split()[1:])) for s in run.stdout.splitlines() if s.startswith("B "))
assert len(events)==1446
cells={}
for time,slot,n,size,*primes in events:
    assert size==len(primes) and (slot,n) not in cells
    cells[slot,n]=primes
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
        if kind in (5,6): # control traffic carries no table values
            continue
        assert turns.setdefault(num,Turn()).add(ms/1000,wire)
        if num==1:
            if kind!=AIR or src!=2:
                assert incomplete.add(ms/1000,wire)
            assert conflict.add(ms/1000,wire)
            if kind==AIR and src==2:
                assert conflict.add(ms/1000,wire[:-1]+bytes([wire[-1]^1]))
assert len(turns)==240
expected={}
fresh={}
for time,slot,n,size,*primes in events:
    fresh[slot]=primes
    if slot==5 and n>1:
        expected[n-1]=fresh.copy()
for i,t in turns.items():
    for slot in range(6):
        block=expected[i][slot]
        assert t.table(DATA,slot)==struct.pack(f'<{len(block)}H',*block)
    row=t.report(turns[i+1].start if i<240 else None)
    assert row["verified"] and row["before_next"] is not False
assert not incomplete.report()["verified"] and incomplete.report()["air"]==5
assert not conflict.report()["verified"] and conflict.report()["conflicts"]
assert not Turn().add(0,b"bad")
print("observer verified 240 turns, missing and corrupted copies rejected")
