"""Receive-only observer for bmi-air1, bmi-air2 and bmi-air3 broadcasts."""
import argparse
import json
from pathlib import Path
import socket
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from bmi_packets import (AIR, CHUNK, DATA, HEADER, MAGIC, MAX_LOCAL, MAX_TOTAL, NOW_CHUNK,
                         PORT, READY, START, Turn)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seconds',type=int,default=300)
    ap.add_argument('--turns',type=int,default=240)
    ap.add_argument('--chunk',type=int,choices=(CHUNK, NOW_CHUNK),default=CHUNK)
    ap.add_argument('--out',type=Path,required=True)
    a=ap.parse_args()
    if not 1<=a.turns<=3000:
        ap.error("expected 1..3000 turns")
    turns={}
    # Restrict to one experiment. Start listener before applying the profile.
    revision=None
    ignored=0
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1024*1024)
        s.bind(('',PORT))
        end=time.monotonic()+a.seconds
        s.settimeout(.5)
        while time.monotonic()<end:
            try:
                message,_=s.recvfrom(2048)
            except socket.timeout:
                continue
            t=time.monotonic()
            if len(message)<HEADER.size:
                ignored+=1
                continue
            _,rev,num,*_=HEADER.unpack_from(message)
            if revision is not None and rev!=revision:
                ignored+=1
                continue
            turn=turns.get(num) or Turn(max_turn=a.turns, chunk=a.chunk)
            if not turn.add(t,message):
                ignored+=1
                continue
            revision=rev
            turns[num]=turn
    rows={i:tr.report(turns[i+1].start if i+1 in turns else None) for i,tr in sorted(turns.items())}
    summary=dict(revision=revision,seen=len(rows),expected=a.turns,ignored=ignored,
                 matching=sum(r['matching'] for r in rows.values()),
                 verified=sum(r['verified'] for r in rows.values()),
                 air_timed=sum(r['air_complete_before_next'] is not None for r in rows.values()),
                 air_late=sum(r['air_complete_before_next'] is False for r in rows.values()),
                 late=sum(r['before_next'] is False for r in rows.values()))
    print(json.dumps(summary))
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(dict(summary=summary,turns=rows),indent=2),encoding='utf8')


if __name__=='__main__':
    main()
