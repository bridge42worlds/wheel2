"""Receive-only observer for bmi-air1, bmi-air2 and bmi-air3 broadcasts."""
import argparse
import json
from pathlib import Path
import socket
import struct
import time

HEADER = struct.Struct('<4I6H')
START, DATA, READY, AIR = range(1,5)
CHUNK = 560


class Turn:
    def __init__(self, max_turn=240):
        self.max_turn=max_turn
        self.start = None
        self.last = None
        self.last_new_air = None
        self.fragments = {}
        self.ready = {}
        self.sizes = {}
        self.bad = False
        self.packets = 0
        self.bytes = 0

    def add(self, t, message):
        if len(message)<HEADER.size:
            return False
        magic,rev,num,checksum,kind,src,part,total,stamp,n = HEADER.unpack_from(message)
        if (magic!=0x31545742 or not rev or not 1<=num<=self.max_turn or src>=6 or
                len(message)!=HEADER.size+n*2 or kind not in (START,DATA,READY,AIR)):
            return False
        if kind==START:
            if src!=5 or n or stamp>16:
                return False
            self.start = min(self.start if self.start is not None else t,t-stamp/1000)
        elif kind==READY:
            if n or not 1<=total<=10080:
                return False
            if self.ready.setdefault(src,(total,checksum))!=(total,checksum):
                self.bad=True
        else:
            if not (0<total<=(1680 if kind==DATA else 10080)
                    and n==min(CHUNK,total-part*CHUNK) and n>0):
                return False
            key = (kind,src)
            ident = (total,checksum if kind==AIR else None)
            if self.sizes.setdefault(key,ident)!=ident:
                self.bad=True
            block = message[HEADER.size:]
            fragment = (kind,src,part)
            if kind == AIR and fragment not in self.fragments:
                self.last_new_air = t
            if self.fragments.setdefault(fragment,block)!=block:
                self.bad=True
            if kind==AIR:
                self.last=t
        self.packets+=1
        self.bytes+=len(message)
        return True

    def table(self,kind,src):
        n=self.sizes.get((kind,src),(0,None))[0]
        if n:
            values=b''.join(self.fragments.get((kind,src,i),b'') for i in range((n+CHUNK-1)//CHUNK))
            if len(values)==2*n:
                return values
        return None

    def report(self,next_start=None):
        local=[self.table(DATA,i) for i in range(6)]
        copies=[self.table(AIR,i) for i in range(6)]
        match=all(copies) and len(set(copies))==1
        equal=match and all(local) and b''.join(local)==copies[0]
        checked=False
        if equal:
            h=2166136261
            for block in local:
                h=((h^(len(block)//2))*16777619)&0xffffffff
                for (v,) in struct.iter_unpack('<H',block):
                    h=((h^v)*16777619)&0xffffffff
            ident=(len(copies[0])//2,h)
            checked=all(self.ready.get(i)==ident==self.sizes.get((AIR,i)) for i in range(6))
        # Times refer to this receiver. A duplicate may arrive after the next
        # START even when every part of all six copies was already available.
        complete = self.last_new_air if match and not self.bad and self.start is not None else None
        return dict(packets=self.packets,bytes=self.bytes,data=sum(map(bool,local)),
            ready=len(self.ready),air=sum(map(bool,copies)),matching=match,
            conflicts=self.bad,verified=bool(checked and not self.bad and self.start is not None),
            numbers=len(copies[0])//2 if match else None,
            air_complete_ms=round(1000*(complete-self.start),2) if complete is not None else None,
            air_complete_before_next=complete<next_start
                if complete is not None and next_start is not None else None,
            last_ms=round(1000*(self.last-self.start),2)
                if self.last is not None and self.start is not None else None,
            before_next=self.last<next_start if match and next_start is not None else None)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seconds',type=int,default=300)
    ap.add_argument('--turns',type=int,default=240)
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
        s.bind(('',39724))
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
            turn=turns.get(num) or Turn(max_turn=a.turns)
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
