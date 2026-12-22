"""Server -> real firmware parser -> synthetic 1 Hz turns, isolated from equipment."""
from pathlib import Path
import json,sys,subprocess
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'server'))
import monitor as m
import prime_profile as pp

def config(**values):
    return m.validate_cfg({**m.DEFAULT_CFG, 'run':1, 'p3':1, 'rb':10, 'rr':13, **values})

def main():
    for field,bad in [('nbh',2),('nbh',-1),('rb',-1),('rb',2.2),('rr',0),('ohz',1600),('wa',3601),('wa',0),('wo',61),('vl',1),('rb',201)]:
        try: config(**{field:bad})
        except ValueError: continue
        raise AssertionError(field)
    assert m.validate_cfg(m.DEFAULT_CFG)['rb']==0
    cases=[config(wa=w,rb=n,wo=center,ohz=hz) for w,n,center,hz in
           [(216,1,0,1000),(216,10,-18,500),(3600,10,60,1000),(3600,1,-60,200),(90,10,0,200)]]
    cases.append(config(wa=180,rb=1,rr=4,nbh=0))
    lines=[m.cfg_line(dict(c,cid=i+1)) for i,c in enumerate(cases)]
    exe=Path(sys.argv[1]) if len(sys.argv)>1 else root/'build'/'turns_host.exe'
    output=subprocess.run([exe],input='\n'.join(lines)+'\n',capture_output=True,text=True,check=True).stdout.splitlines()
    assert len(output)==len(cases),output
    for line,c in zip(output,cases):
        assert line.startswith(','),line
        s=json.loads('{'+line[1:]+'}')['turns']
        assert not s['error'] and s['done']==c['rr'],s
        assert s['groups']==(c['rr']+c['rb']-1)//c['rb'],s
        assert s['checked']==c['rr']*c['ohz']*c['wa']*3//3600,s
        assert s['hits']*3==s['checked']*2 and not s['pendingXYZ'],s
        pkt = dict(turns=s, up=10)
        pp.take('a', pkt, 100)
        pp.take('a', pkt, 101)
        result = pp.snapshot()[0]
        assert result['words'] == s['checked'] == result['negative']*3
        assert result['raw']['hits'] == s['hits']
        assert result['magnitude']['hits'] == s['checked']
        assert result['magnitude']['delta'] == 0
        if c['nbh']:
            assert result['neighbors']['above']==s['checked']//3
            assert result['neighbors']['total']==s['checked']
        else:
            assert result['neighbors'] is None
    print('PASS: server validation, firmware parser, 6 synthetic runs')
if __name__=='__main__': main()
