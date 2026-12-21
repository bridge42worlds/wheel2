import json, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from collections import defaultdict

def snapshot():
    fpath=Path("data/raw/2026-12-19.jsonl")
    rows=defaultdict(dict)
    last={}
    modes={}
    with fpath.open("rb") as f:
        f.seek(max(0,fpath.stat().st_size-2500000))
        f.readline()
        for line in f:
            if b'batch19-' not in line or b'"ev' not in line: continue
            try:
                x=json.loads(line)
                r=json.loads(x["raw"])
            except ValueError:continue
            if r['type']!='vl' or not r['on']:continue
            i=r['id']
            if i in last and (r['vol']<last[i][1]['vol'] or x['rx']-last[i][0]>8):
                last.clear()
                rows.clear()
                modes.clear()
            last[i]=(x['rx'],r)
            for c,_,k,n,z in r['ev']:
                if c:
                    rows[c][i]=(n,z)
                    if modes.setdefault(c,k)!=k:modes[c]=-1
    cycles=[(c,d[6][0],d[14][0],all(z for n,z in d.values()),len(d),
             sum(z for n,z in d.values()),sum(n for i,(n,z) in d.items() if i not in (6,14)),modes[c])
            for c,d in rows.items() if 6 in d and 14 in d][-30:]
    archive=Path(__file__).resolve().parents[1]/'docs/group12_19.json'
    latest=archive.with_name('series19d_latest.json')
    if latest.exists():archive=latest
    if archive.exists() and not any(time.time()-v[0]<5 for v in last.values()):
        try:
            history=json.loads(archive.read_text(encoding='utf8'))['group']['cycles']
            return dict(age=999,nodes=[3,5,6,11,12,14,15,16,17,18,19,20],cycles=history)
        except (ValueError,KeyError):
            pass
    return dict(age=max([time.time()-v[0] for v in last.values()]) if len(last)>=2 else 999,
                nodes=sorted(last),cycles=cycles)
class Page(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path not in ('/','/data'):
            self.send_error(404)
            return
        data=self.path=='/data'
        body=json.dumps(snapshot()).encode() if data else Path(__file__).with_suffix('.html').read_bytes()
        self.send_response(200)
        self.send_header('Content-Type',('application/json' if data else 'text/html')+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(body)
if __name__=='__main__':HTTPServer(('127.0.0.1',8091),Page).serve_forever()
