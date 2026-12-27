"""Start one hour of slow ID-only Morse, or stop it. First wheel, bmi-sim10/11."""
import argparse
import csv
import json
import socket
import time
import urllib.request
from bmi_sim import ROOT, IDS, state


def mark(ids,enable):
    with (ROOT/'registry/devices.csv').open(encoding='utf-8-sig') as f:
        registry = {int(r['id']):r['mac'] for r in csv.DictReader(f)}
    agents = state()
    for i in ids:
        a=agents.get(i,{})
        if not (a.get('registered') and a['mac']==registry[i] and a['status']=='online'
                and a['age']<3 and a['fw'] in ('bmi-sim10','bmi-sim11') and not a['ota'][1]
                and (not enable or not a['values']['run'])):
            raise RuntimeError(f'Check agent {i}')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        t=time.time()
        for i in ids:
            sock.sendto(f'NUMBER {i} {int(enable)}'.encode(),(agents[i]['ip'],5007))
    expected='number' if enable else 'number off'
    for _ in range(8):
        time.sleep(.2)
        with urllib.request.urlopen('http://127.0.0.1:8090/api/control',timeout=2) as f:
            ctl=json.load(f)['control']
        confirmed=[]
        for i in ids:
            ack=ctl[registry[i]].get('ack') or {}
            if ack.get('t',0)>=t-.001 and ack.get('ok') and ack.get('err')==expected:
                confirmed.append(i)
        if len(confirmed)==len(ids):
            break
    print(expected,'ack',confirmed,flush=True)
    if len(confirmed)!=len(ids):
        raise RuntimeError(f'Missing acknowledgement from {sorted(set(ids)-set(confirmed))}')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=['start','stop'])
    ap.add_argument('agents',type=int,nargs='*')
    args=ap.parse_args()
    if not set(args.agents)<=set(IDS):
        ap.error('Only agents of wheel 1 are supported')
    mark(list(dict.fromkeys(args.agents or IDS)),args.action=='start')
