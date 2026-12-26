"""Summarize the two net19/net20 stationary FIFO tests from a monitor log."""
import argparse
import json
from pathlib import Path
from mpu24_sim import keys


def summary(p):
    channels = [dict(zip(keys,s,strict=True)) for s in p['sim']]
    assert len(channels)==4
    return dict(period_us=p['periodUs'],arc=p['arc'],cycles=channels[0]['batches'],
                windows=sum(x['windows'] for x in channels),good=sum(x['good'] for x in channels),
                frames=sum(x['frames'] for x in channels),
                overflow=sum(x['ovf'] for x in channels),errors=sum(x['err'] for x in channels),
                max_width_error_us=max(x['width_us'] for x in channels),
                max_start_error_us=max(x['start_us'] for x in channels),
                peak_fifo_bytes=max(x['peak'] for x in channels),
                overlap_us=p['gateUs'][:2],extra_gap=p['gateUs'][2],wrong_count=p['gateUs'][3])


def collect(path, fw):
    results={}
    prev=-1
    polls=[]
    missing=0
    for line in path.open(encoding='utf8'):
        if fw not in line or 'sim' not in line or not line.endswith('\n'):
            continue
        envelope=json.loads(line)
        p=json.loads(envelope['raw'])
        if p.get('id')!=24 or p.get('fw')!=fw or 'sim' not in p:
            continue
        if p['seq']<prev:
            results.clear()
            polls.clear()
            missing=0
        elif prev>=0:
            missing+=max(0,p['seq']-prev-1)
        prev=p['seq']
        if p.get('mt') and (not polls or polls[-1][2]!=p['mt'][2]):
            polls.append(p['mt'])
        if p['done']:
            results[p['page']]=summary(p)
        if p['done']==2 and len(results)==2:
            break
    temp={}
    if polls:
        temp=dict(reads=polls[-1][2],seen=len(polls),errors=polls[-1][1],
                  ids=polls[-1][5::2],peak_us=polls[-1][3],
                  mask_fail=sum(m[0]!=15 for m in polls))
    return dict(fw=fw,pages=results,temp=temp,missing_seq=missing)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('log',type=Path)
    ap.add_argument('--version',default='mpu24-net20')
    args=ap.parse_args()
    print(json.dumps(collect(args.log,args.version)))
