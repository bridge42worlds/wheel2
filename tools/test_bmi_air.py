"""Build test_bmi_windows.cpp with BMI_AIR_REPLAY as bw_air.exe and also
with BMI_SIM as bw_sim.exe. Build test_bmi_air.cpp as air.exe."""
import math, subprocess, tempfile, json, os, struct
from unittest.mock import patch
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


def replay(payload, angles, sequence, reverse=False):
    run=subprocess.run([str(root/'build/bw_air.exe'),'drift']+(['reverse'] if reverse else []),input=payload,text=True,capture_output=True)
    if run.returncode:raise RuntimeError(run.stderr)
    # Keep actual FIFO-derived payloads and measured local capture times.
    rows=[list(map(int,s.split())) for s in run.stdout.splitlines() if not s.startswith("B ")]
    assert len(rows)==5784 and all(valid and peak<1020 for _,_,_,_,valid,peak in rows)
    centers=[abs(math.remainder((t+w/2)*74*6e-6-angles[i],360)) for i,n,t,w,_,_ in rows]
    ordered=sorted((t,t+w,sequence.index(i)) for i,n,t,w,_,_ in rows)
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
                    repeat = wire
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
        assert row["air_complete_ms"] <= row["last_ms"]
        assert row["air_complete_before_next"] is (True if i<240 else None)
    first=turns[1].report(turns[2].start)
    assert turns[1].add(turns[2].start+.01,repeat)
    retried=turns[1].report(turns[2].start)
    assert retried["verified"] and retried["air_complete_before_next"]
    assert retried["air_complete_ms"]==first["air_complete_ms"]
    assert retried["before_next"] is False and retried["last_ms"]>first["last_ms"]
    assert turns[1].report(turns[1].start)["air_complete_before_next"] is False
    assert incomplete.report()["air_complete_ms"] is None
    assert conflict.report()["air_complete_ms"] is None
    assert not incomplete.report()["verified"] and incomplete.report()["air"]==5
    assert not conflict.report()["verified"] and conflict.report()["conflicts"]
    assert not Turn().add(0,b"bad")
    print("observer verified 240 turns, missing and corrupted copies rejected")

replay(payload, angles, list(range(24)))


def mapped_replay(reverse,orders):
    # Independent fixture from the hand-labelled harness, indexed by hardware ID.
    # Physical places 1..24 are fixed even when the passage direction changes.
    direction = "to_supply" if reverse else "from_supply"
    other = "from_supply" if reverse else "to_supply"
    boards = list(orders)[::(-1 if reverse else 1)]
    codes = {i:orders[i][::(-1 if reverse else 1)] for i in boards}
    seq = [j*4+int(h)-1 for j,a in enumerate(boards) for h in codes[a]]
    physical = [0.0]*24
    for k, hw in enumerate(seq):
        physical[hw] = angles[-1]-angles[-1-k] if reverse else angles[k]
    samples = wheel(boards,offsets=physical,reverse=reverse)
    wrong = bc.analyse(boards[::-1],samples,other)
    assert all(e["state"]=="order" for e in wrong["edges"])
    sess = bc.Session()
    sess.start(boards,direction)
    for a in boards:
        sess.data[a].extend(samples[a])
        sess.info[a] = dict(mac=str(a))
    result = sess.snapshot(fit=True,stop=True)
    assert result["fitted"]==24 and len(result["edges"])==24
    assert all(e["state"]=="covered" for e in result["edges"])
    assert [r["place"] for r in result["sensors"]]==list(range(1,25))[::(-1 if reverse else 1)]
    with tempfile.TemporaryDirectory() as tmp:
        name=sess.save(tmp)
        reg={str(i):dict(registered=True,id=i,fw="bmi-air3",ip=str(i),last=bc.time.time()) for i in boards}
        lines=[]
        def send(line,ip):
            assert ip==line.split()[1]
            lines.append(line)
        for incorrect in (other,"manual"):
            try: bc.dispatch(tmp,name,reg,send,direction=incorrect)
            except ValueError: pass
            else: raise AssertionError("direction mismatch")
        reg['23']['fw']='bmi-air2'
        try: bc.dispatch(tmp,name,reg,send,direction=direction)
        except ValueError: pass
        else: raise AssertionError("legacy firmware")
        assert not lines
        reg['23']['fw']='bmi-air3'
        resp=bc.dispatch(tmp,name,reg,send,direction=direction)
        assert resp["sent"]==boards and resp["maps"]==codes
        assert len(lines)==6
        for j,line in enumerate(lines):
            assert line.split()[-2:]==[str(j),"240"]
            assert line.split()[:4]==["BW2",str(boards[j]),str(resp["revision"]),codes[boards[j]]]
        # Reproducible revision expected by the C++ mock.
        commands=[line.replace(" "+str(resp["revision"])+" "," 42 ",1) for line in lines]
        path=Path(tmp)/"bmi-cal"/name
        result["layout"][0][1]=result["layout"][1][1]
        path.write_text(json.dumps(result))
        lines.clear()
        try: bc.dispatch(tmp,name,reg,send,direction=direction)
        except ValueError: pass
        else: raise AssertionError("modified layout")
        assert not lines
        bc.dispatch(tmp,name,reg,send,stop=True)
        assert lines==[f'BW1 {a} 0' for a in boards]
    print(direction, boards, flush=True)
    replay(' '.join(map(str,physical))+'\n74\n'+'\n'.join(commands)+'\n',physical,seq,reverse)
    # Timer-only bench must address exactly the same physical FIFOs.
    from bmi_sim import slot_maps
    slots=slot_maps(direction)
    assert slots==list(codes.items())
    cmds=[f'BWS2 {a} 42 {slot} 8000 240 30 {code}' for slot,(a,code) in enumerate(slots)]
    data=' '.join(map(str,physical))+'\n74\n'+'\n'.join(cmds)+'\n'
    sim=subprocess.run([str(root/'build/bw_sim.exe')],input=data,text=True,capture_output=True)
    if sim.returncode: raise RuntimeError(sim.stderr)
    windows=sorted((int(t),int(i)) for line in sim.stdout.splitlines() if not line.startswith('B ')
                   for i,_,t,*_ in [line.split()])
    assert [i for _,i in windows]==seq*241
    print('stationary FIFO order verified',len(windows))


with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'marking.json'
    initial=json.loads(bc.bmi_layout.DEC26_MAP.read_text(encoding='utf8'))
    for orders in ({22:'3412',25:'4321',23:'3412',26:'3412',27:'3412',28:'3412'},
                   {22:'3142',25:'3142',23:'3142',26:'2413',27:'3142',28:'3142'},
                   {22:'3142',25:'4321',23:'1324',26:'2413',27:'3412',28:'4231'}):
        for cell in initial['cells']:
            cell['physical_channels']=[bc.CHANNELS[int(ch)-1] for ch in orders[cell['confirmed_agent']]]
        path.write_text(json.dumps(initial),encoding='utf8')
        with patch.object(bc.bmi_layout,'MAP_FILE',path):
            for reverse in (False,True):
                mapped_replay(reverse,orders)
