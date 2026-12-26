"""Packet timing on the monitor clock. Each slot has a distinct start offset.
The estimate includes queueing jitter; it cannot prove physical alignment.
"""
from pathlib import Path
import statistics as st
import csv,json,sys,math
from collections import defaultdict
from bmi_sim import IDS,PERIOD
from bmi_air_watch import DATA,AIR,CHUNK

def estimate(folder):
    folder=Path(folder)
    radio=json.loads((folder/'air.json').read_text())
    n=radio['summary']['expected']
    rows=radio['turns']
    progress=defaultdict(set)
    complete={}
    arrivals=defaultdict(dict)
    groups=defaultdict(list)
    end_gate=(23/24+18/360)*PERIOD*1000
    with (folder/'arrival.csv').open(newline='') as f:
        for row in csv.DictReader(f):
            turn=int(row['turn'])
            src=int(row['src'])
            dt=float(row['ms_from_first_gate'])-end_gate
            if int(row['kind'])==DATA and src not in arrivals[turn]:
                arrivals[turn][src]=dt-int(row['stamp'])
            if int(row['kind'])==AIR and rows[str(turn)]['verified'] and turn not in complete:
                progress[turn].add((src,int(row['part'])))
                if len(progress[turn])==6*math.ceil(rows[str(turn)]['numbers']/CHUNK):
                    complete[turn]=dt
                    groups[(turn-1)//60].append(dt)
    quants=[]
    # Compare low-delay samples to reduce the influence of Wi-Fi queues.
    for j in range(math.ceil(n/60)):
        p=[]
        for i in range(6):
            values=sorted(z[i] for k,z in arrivals.items() if (k-1)//60==j and i in z)
            p.append(round(values[len(values)//10],2) if values else None)
        quants.append(p)
    shift=[round(b-a,2) if a is not None and b is not None else None for a,b in zip(quants[0],quants[-1])]
    vals=sorted(complete.values())
    return dict(expected=n,by_turn=complete,offsets=quants,shift_ms=shift,
                p95=round(vals[math.ceil(len(vals)*.95)-1],2) if vals else None,
                interval_max=[round(max(groups[j]),2) if groups[j] else None for j in range(len(quants))])

if __name__=='__main__':
    for p in sys.argv[1:]:
        r=estimate(p)
        print(p,r['shift_ms'],r['p95'],r['interval_max'])
