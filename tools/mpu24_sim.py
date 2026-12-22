"""Collect published, complete summaries of mpu24-net7 from the raw monitor log."""
import json, sys
from pathlib import Path
keys="windows good frames changes odd primes min max peak ovf err start_us width_us gap_us reads compute_us bit_or late missed batches max_compute_us max_ready_us".split()
def collect(path,version='mpu24-net7'):
    seen={}
    with open(path,encoding='utf8') as f:
        for line in f:
            if version not in line:continue
            try:p=json.loads(json.loads(line)['raw'])
            except (KeyError,ValueError):continue
            if p.get('id')!=24 or not p.get('done'):continue
            assert len(p['sim'])==4 and all(len(x)==len(keys) for x in p['sim'])
            seen[p['page']]=dict(positions=p.get('positions',16),arc=p.get('arc',21.6),mode=p['mode'],direct=p['direct'],sensors=[dict(zip(keys,x)) for x in p['sim']])
            if 'gateUs' in p:
                seen[p['page']]['periodUs']=p.get('periodUs',810811)
                seen[p['page']]['gateUs']=p['gateUs']
            if 'profile' in p:
                seen[p['page']]['profile']=p['profile']
    return dict(sorted(seen.items()))
if __name__=='__main__':
    guard='--guard' in sys.argv
    burst='--burst' in sys.argv
    wheel='--wheel24' in sys.argv
    parallel='--parallel24' in sys.argv
    overlap='--overlap24' in sys.argv or parallel
    tight='--tight24' in sys.argv
    d=collect(sys.argv[1],'mpu24-net14' if parallel else 'mpu24-net12' if overlap else 'mpu24-net11' if tight else 'mpu24-net10' if wheel else 'mpu24-net9' if burst else 'mpu24-net8' if guard else 'mpu24-net7')
    for i,p in d.items():
        if 'gateUs' in p:
            print('arc',p['arc'],'period us',p['periodUs'],'overlap min/max us, gaps, unexpected counts',*p['gateUs'])
        a=p['sensors']
        s=lambda k:sum(x[k] for x in a)
        n=s('good') or 1
        print(i,p['mode'],p['direct'],'ok',s('good'),s('windows'),'frames, changes, words, primes per window',*(round(z/n,2) for z in (s('frames'),s('changes'),3*s('frames'),s('primes'))),'odd',s('odd'),'peak',max(x['peak'] for x in a),'ovf,err,late,miss',*(s(k) for k in ('ovf','err','late','missed')),'compute,ready',a[0]['max_compute_us'],a[0]['max_ready_us'])
    if len(d)==(6 if overlap else 3 if burst or wheel or tight else 1 if guard else 4) and len(sys.argv)>2 and not sys.argv[2].startswith('--'):
        Path(sys.argv[2]).write_text(json.dumps(d,indent=2)+'\n')
