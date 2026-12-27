"""BMI-cal-air2 signed threshold samples. ACK only after journal append."""
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

SOURCES = ('direct', 'minus', 'plus')
PRIMES = frozenset(n for n in range(2,2459) if all(n%d for d in range(2,math.isqrt(n)+1)))


def classify(xyz):
    mask, values = 0, []
    for i,x in enumerate(xyz):
        n = abs(x)
        for source,delta in enumerate((0,-1,1)):
            if source and n%2:
                continue
            if n+delta in PRIMES:
                mask |= 1 << (3*i+source)
                values.append(('XYZ'[i], SOURCES[source], n+delta))
    return mask, values


def validate(p):
    if (p['type']!='bxyz' or p['fw']!='bmi-cal-air2' or p['lsb']!=16384 or p['range_g']!=2
            or not isinstance(p['rows'],list) or len(p['rows'])>20
            or not isinstance(p['sources'],list) or len(p['sources'])!=3):
        raise ValueError('capture format')
    numbers = [p[k] for k in ('id','run','first','last','lost','bad','mixed')] + p['sources']
    if (any(type(v)!=int or not 0<=v<2**32 for v in numbers) or not p['run']
            or p['last']>1 or p['mixed']>1 or not (p['rows'] or p['last'])):
        raise ValueError('capture header')
    if p['last'] and (not isinstance(p.get('clipped'),list) or len(p['clipped'])!=4
                      or any(type(x)!=int or x<0 for x in p['clipped'])):
        raise ValueError('clipping counters')
    for row in p['rows']:
        if not isinstance(row,list) or len(row)!=7 or any(type(v)!=int for v in row):
            raise ValueError('capture row')
        us,turn,ch,*xyz,mask = row
        if (not 1<=ch<=4 or not 1<=turn<=3000 or abs(us)>3_000_000_000
                or sum(x*x for x in xyz)*10000 >= (15*16384)**2 or classify(xyz)[0]!=mask):
            raise ValueError('capture data')


def receive(data, packet, registry):
    validate(packet)
    agent = packet['id']
    if registry.get(packet['mac'].lower(),{}).get('id')!=agent:
        raise ValueError('capture identity')
    rev = packet['run']
    folder = Path(data)/'threshold-experiments'/str(rev)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/'capture.jsonl').open('a', encoding='utf8') as f:
        f.write(json.dumps(packet,separators=(',',':'))+'\n')
    end = packet['first']+len(packet['rows'])+1
    return f"BCACK {agent} {rev} {end} {packet['last']}".encode()


def export_capture(folder, info, records):
    path = folder/'capture.jsonl'
    if not path.exists():
        return {'state':'missing' if 'source' in info else 'legacy'}
    agents = records[0]['agents']
    places = {(a,c):pos for a,c,pos in info['layout']}
    samples, finals, problems = defaultdict(dict), {}, set()
    mixed = info['source']=='mixed'
    with path.open(encoding='utf8') as f:
        for line in f:
            try:
                p = json.loads(line)
                validate(p)
            except (ValueError, KeyError, TypeError):
                problems.add('invalid packet')
                continue
            a = p['id']
            if p['run']!=info['revision'] or a not in agents or p['mixed']!=mixed:
                problems.add('unexpected run, agent or mode')
                continue
            for index,row in enumerate(p['rows'], p['first']):
                if samples[a].setdefault(index,row)!=row:
                    problems.add(f'{a} conflicting row')
            if p['last']:
                final = (p['first']+len(p['rows']),p['sources'],p['lost'],p['bad'],p['clipped'])
                if finals.setdefault(a,final)!=final:
                    problems.add(f'{a} conflicting end')
    emitted = defaultdict(list)
    counts = {}
    with ((folder/'signed-xyz.csv').open('w', newline='',encoding='utf-8-sig') as raw,
          (folder/'prime-sources.csv').open('w', newline='',encoding='utf-8-sig') as primes):
        w,v = csv.writer(raw),csv.writer(primes)
        keys = ['agent','index','us_from_start','interval','channel','place']
        w.writerow(keys+['X','Y','Z','mask',*SOURCES])
        v.writerow(keys+['axis','source','prime','selected'])
        for a in agents:
            counter = Counter()
            for index,(us,turn,ch,x,y,z,mask) in sorted(samples[a].items()):
                key = [a,index,us,turn,ch,places[a,ch]]
                values = classify((x,y,z))[1]
                w.writerow(key+[x,y,z,mask]+[' '.join(str(n) for _,src,n in values if src==s) for s in SOURCES])
                for axis,src,n in values:
                    selected = mixed or src=='direct'
                    v.writerow(key+[axis,src,n,int(selected)])
                    counter[src]+=1
                    if selected:
                        emitted[turn,a].append(n)
            counts[a] = dict(rows=len(samples[a]), **{s:counter[s] for s in SOURCES})
            if a not in finals:
                problems.add(f'{a} no final page')
                continue
            size,total,lost,bad,clipped = finals[a]
            counts[a].update(lost=lost,bad=bad,firmware=total,clipped=clipped)
            if len(samples[a])!=size or max(samples[a],default=-1)!=size-1:
                problems.add(f'{a} sequence gap')
            if lost or bad or total!=[counter[s] for s in SOURCES]:
                problems.add(f'{a} losses, invalid intervals or counters')
    radio_missing, mismatches, checked = [], [], 0
    for r in records:
        if r['type']!='turn':
            continue
        for a,local in zip(agents,r['local']):
            key = (r['turn'],a)
            if local is None:
                radio_missing.append(key)
            elif local!=emitted[key]:
                mismatches.append(key)
            else:
                checked+=1
    expected = records[0]['turns']*len(agents)
    result = dict(state='partial' if problems or mismatches or checked!=expected else 'complete',
                  source=info['source'],lsb=16384,range_g=2,agents=counts,issues=sorted(problems),
                  totals={k:sum(c[k] for c in counts.values()) for k in ('rows',*SOURCES)},
                  checked=checked,expected=expected,radio_missing=radio_missing,mismatches=mismatches)
    (folder/'sources.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    return result
