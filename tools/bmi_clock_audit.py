"""Audit previously recorded clock sessions without issuing commands or altering data."""
import argparse
import collections
import json
from pathlib import Path


def collect(path,cids):
    # Match P3, VL and TEL by local sequence and uptime. No wall time assumed
    # synchronized; order of adjacent datagrams may differ on the host.
    pending=collections.defaultdict(dict)
    result=collections.defaultdict(lambda: collections.defaultdict(list))
    for line in path.open('rb'):
        if not line.endswith(b'\n') or not (b'bmi-cal' in line or b'mpu24-net' in line):
            continue
        d=json.loads(line)
        p=json.loads(d['raw'])
        kind=p.get('type')
        if kind not in ('tel','p3','vl'):
            continue
        slot=p['id'],p['seq']
        row=pending[slot]
        if row and abs(d['rx']-row['rx'])>2:
            row.clear()
        row[kind]=p
        row['rx']=d['rx']
        if 'tel' in row and 'p3' in row and 'vl' in row:
            c=row['tel']['cid']
            if c in cids and row['tel']['run'] and row['vl']['on']:
                result[c][p['id']].append(row)
            del pending[slot]
        if len(pending)>200:
            pending.pop(next(iter(pending)))
    return result


def describe(data):
    # Endpoints are sampled asynchronously. Differences are evidence of stalls,
    # not a per-beacon loss rate. Each window includes only the same configuration.
    out={}
    for c,devices in data.items():
        if 24 not in devices or len(devices)<2:
            continue
        lo=max(seq[0]['rx'] for seq in devices.values())+3
        hi=min(seq[-1]['rx'] for seq in devices.values())-2
        if hi<=lo:
            continue
        run=out[c]=dict(seconds=round(hi-lo,2),boards={})
        for i,all_rows in devices.items():
            r=[v for v in all_rows if lo<=v['rx']<=hi]
            if len(r)<2:
                continue
            counter='ms' if i==24 else 'syn'
            # In a master's vl record the second ms is the transmitted count.
            count=[x['vl'][counter] for x in r]
            seq=[x['p3']['seq'] for x in r]
            idle=[j for j in range(1,len(r)) if count[j]==count[j-1] and seq[j]==seq[j-1]+1]
            run['boards'][i]=dict(fw=r[0]['tel']['fw'],packets=len(r),
                missing=seq[-1]-seq[0]+1-len(r),pulses=count[-1]-count[0],
                frequency=round((count[-1]-count[0])/(r[-1]['rx']-r[0]['rx']),3),
                stalls=len(idle),rxdrop_delta=r[-1]['tel']['rxdrop']-r[0]['tel']['rxdrop'])
            if i!=24:
                zero=[j for j,x in enumerate(r) if x['p3']['bc'][3]==0]
                run['boards'][i].update(no_clock=[seq[j] for j in zero],
                    stale_at_stall=sum(j in idle for j in zero),
                    bad_xyz=sum(x['p3']['bc'][0]!=15 for x in r),
                    step_us=max((abs(x['p3']['bc'][4]-y['p3']['bc'][4])
                        for x,y in zip(r,r[1:]) if x['p3']['bc'][3] and y['p3']['bc'][3]),default=None))
    return out


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('log',type=Path)
    ap.add_argument('sessions',type=int,nargs='+')
    ap.add_argument('--out',type=Path)
    args=ap.parse_args()
    result=describe(collect(args.log,set(args.sessions)))
    if args.out:
        args.out.write_text(json.dumps(result,indent=2),encoding='utf8')
    for cid,run in result.items():
        print(cid,run['seconds'],[(i,b['packets'],b['pulses'],b['stalls'],b.get('no_clock',[]))
                                  for i,b in sorted(run['boards'].items())])
