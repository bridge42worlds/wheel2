"""Stationary BMI160 24-channel bench. Real FIFO, local computation and UDP.
Run on monitor host only. Does not send motor, output or firmware commands.
"""
import argparse
import csv
import datetime
import json
from pathlib import Path
import socket
import sys
import time
import struct
import math
from functools import lru_cache
import urllib.request

from bmi_air_watch import Turn, HEADER, AIR, DATA
from threading import Thread, Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))
from bmi_layout import DIRECTIONS, wheel_layout

# Legacy captures have no slot metadata and always used this order.
IDS = [25, 22, 23, 26, 27, 28]
PERIOD = .810811
# BWS2 carries a physical slot map. Both mapped firmwares default to UDP.
MAPPED_FW = ('bmi-sim11', 'bmi-sim12')
NUMBER_FW = ('bmi-sim10', *MAPPED_FW)
SIM_FW = ('bmi-sim8', 'bmi-sim9', *NUMBER_FW)


@lru_cache(None)
def prime(x):
    return x>=2 and all(x%d for d in range(2,math.isqrt(x)+1))


def state():
    with urllib.request.urlopen("http://127.0.0.1:8090/api/state", timeout=4) as f:
        return {a["id"]:a for a in json.load(f)["agents"] if a["id"] in IDS}


def check_targets():
    agents = state()
    with (ROOT / 'registry/devices.csv').open(encoding="utf-8-sig") as f:
        macs = {int(r['id']):r['mac'] for r in csv.DictReader(f)}
    for i in IDS:
        a = agents.get(i, {})
        if not (a.get('status')=='online' and a['age']<4 and a['mac']==macs[i]
                and a['fw'] in SIM_FW and not a['ota'][1] and not a['values']['run'] and a['values']['role']==0
                and 'bw' in a['p3']):
            raise RuntimeError(f'Agent {i} is not ready')
    if len({a['fw'] for a in agents.values()})!=1:
        raise RuntimeError("firmware mismatch")
    return agents


def monitor(out, stop):
    with (out/'health.jsonl').open('w', encoding='utf8') as f:
        while not stop.is_set():
            try:
                for i, a in state().items():
                    x=a['values']
                    row=dict(t=time.time(),id=i,age=a['age'],fw=a['fw'],rbt=a['rbt'],
                             **{k:x.get(k) for k in ('ms','temp','heap','heapmin','rssi','wdisc','seq')},
                             bw=a.get('p3',{}).get('bw'))
                    print(json.dumps(row,separators=(',',':')), file=f)
                f.flush()
            except (KeyError,OSError,ValueError) as error:
                print('monitor:',error,flush=True)
            stop.wait(1)


def listen(s, deadline, rev, turns, times, epoch, arrivals, n):
    while time.monotonic()<deadline:
        try:
            msg,_=s.recvfrom(2048)
        except socket.timeout:
            continue
        t=time.monotonic()
        if len(msg)<HEADER.size:
            continue
        _,revision,k,_,kind,src,*_=HEADER.unpack_from(msg)
        if revision!=rev or not 1<=k<=n:
            continue
        tr=turns.setdefault(k,Turn(max_turn=n))
        if (kind,len(msg)-HEADER.size) in ((5,24),(6,12)):
            arrivals.append((k,kind,src,0,HEADER.unpack_from(msg)[8],round(1000*(t-epoch-k*PERIOD),2)))
            continue
        if not tr.add(t,msg):
            continue
        _,_,_,_,_,_,part,_,stamp,_=HEADER.unpack_from(msg)
        arrivals.append((k,kind,src,part,stamp,round(1000*(t-epoch-k*PERIOD),2)))
        if kind==AIR and k not in times and all(tr.table(AIR,i) is not None for i in range(6)):
            times[k]=t


def slot_maps(direction):
    layout=wheel_layout(direction)
    return [(layout[k][0], ''.join(str(ch) for _,ch,_ in layout[k:k+4]))
            for k in range(0,24,4)]


def run(n,schedule,direction=None):
    agents=check_targets()
    if (agents[IDS[0]]['fw'] in MAPPED_FW) != (direction is not None):
        raise ValueError('Physical order requires bmi-sim11/12 and --direction from_supply or to_supply')
    slots=slot_maps(direction) if direction else [(i,None) for i in IDS]
    if not 1<=n<=3000 or schedule not in range(32):
        raise ValueError("invalid simulation parameters")
    if schedule>=30 and agents[IDS[0]]['fw']=='bmi-sim8':
        raise RuntimeError("schedule requires bmi-sim9 or later")
    rev=int(time.time())
    out=ROOT/'data'/'bmi-sim'/str(rev)
    out.mkdir(parents=True)
    turns,times={},{}
    arrivals=[]
    print(datetime.datetime.now(),'rev',rev,'turns',n,'out',out,flush=True)
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as rx, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as tx:
        rx.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1024*1024)
        rx.bind(('',39724))
        rx.settimeout(.08)
        stop=Event()
        monitor_thread=Thread(target=monitor,args=(out,stop),daemon=True)
        monitor_thread.start()
        epoch=time.monotonic()+8
        for attempt in range(3):
            for slot,(i,code) in enumerate(slots):
                delay=round((epoch-time.monotonic())*1000)
                body=f'{i} {rev} {slot} {delay} {n} {schedule}'
                cmd=f'BWS2 {body} {code}' if code else f'BWS1 {body}'
                tx.sendto(cmd.encode(),(agents[i]['ip'],5007))
            time.sleep(.09)
        end=epoch+(n+2.5)*PERIOD+2
        while time.monotonic()<end:
            listen(rx,min(end,time.monotonic()+10),rev,turns,times,epoch,arrivals,n)
            print('seen',len(turns),'six copies',len(times),flush=True)
    stop.set()
    monitor_thread.join(5)
    with (out/'arrival.csv').open('w',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['turn','kind','src','part','stamp','ms_from_first_gate'])
        writer.writerows(arrivals)
    rows={}
    for k,tr in sorted(turns.items()):
        next_t=turns[k+1].start if k+1 in turns else None
        r=tr.report(next_t)
        r['parts_by_cell']=[len(tr.table(DATA,i) or b'')//2 for i in range(6)]
        r['nonprime']=sum(not prime(x) for i in range(6)
                          for (x,) in struct.iter_unpack('<H',tr.table(DATA,i) or b''))
        if tr.start is not None and k in times:
            r['complete_ms']=round(1000*(times[k]-tr.start),2)
        rows[k]=r
    summary=dict(revision=rev,schedule=schedule,expected=n,firmware=agents[IDS[0]]['fw'],seen=len(rows),verified=sum(r['verified'] for r in rows.values()),
                 matching=sum(r['matching'] for r in rows.values()),
                 before_next=sum(r['before_next'] is True for r in rows.values()),
                 late=sum(r['before_next'] is False for r in rows.values()))
    if direction:
        summary.update(direction=direction, slots=slots)
    (out/'air.json').write_text(json.dumps(dict(summary=summary,turns=rows),indent=2))
    with (out/'local_tables.bin').open('wb') as f:
        for k,tr in sorted(turns.items()):
            for slot in range(6):
                block=tr.table(DATA,slot)
                if block is not None:
                    f.write(struct.pack('<HHH',k,slot,len(block)//2))
                    f.write(block)
    agents=state()
    result={i:a['p3'].get('bw') for i,a in agents.items()}
    (out/'agents.json').write_text(json.dumps(result,indent=2))
    print(summary,flush=True)
    for i,b in result.items():
        if b:
            print(i,b['rev'],b['armed'],b['good'],b['abs'],b['air'])


    return out


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--turns',type=int,default=240)
    ap.add_argument('--direction', choices=DIRECTIONS)
    ap.add_argument('--schedule',type=int,choices=range(32),default=28,
                    help='0 original, 1 one pass, 2 two passes, 3 selective repeats, 4-15 spaced schedules, 16-29 selective repairs, 30-31 also repair DATA')
    args=ap.parse_args()
    if not 1<=args.turns<=3000:
        ap.error('expected 1..3000 turns')
    run(args.turns,args.schedule,args.direction)
