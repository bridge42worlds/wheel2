"""Signed XYZ, legacy threshold and phase-gated streams. ACK after journal append."""
import csv
import json
import math
import pulse_report as radio_report
from collections import Counter, defaultdict
from pathlib import Path

SOURCES = ('direct', 'minus', 'plus')
PHASE_FW = ('bmi-cal-air4','mpu-cal-air4','bmi-cal-air5','mpu-cal-air5')
PRIMES = frozenset(n for n in range(2,32770) if all(n%d for d in range(2,math.isqrt(n)+1)))


def below(xyz):
    return sum(x*x for x in xyz)*10000 < (15*16384)**2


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


TRACE = 1 << 30

def validate(p):
    if 'trace' in p:
        if (p['type']!='bxyz' or p['fw'] not in PHASE_FW or p['last']!=0 or
                any(type(p[k])!=int or p[k]<0 for k in ('id','run','first','mixed')) or not p['run']
                or not isinstance(p['trace'],list) or not 1<=len(p['trace'])<=12
                or not TRACE<=p['first']<=TRACE+512-len(p['trace'])
                or any(not radio_report.valid(row) for row in p['trace'])):
            raise ValueError('pulse trace')
        return
    if 'pulse' in p and (not isinstance(p['pulse'],list) or len(p['pulse'])!=5
                         or any(type(v)!=int or not 0<=v<=512 for v in p['pulse'])):
        raise ValueError('pulse settings')
    phase = p['fw'] in PHASE_FW
    if (p['type']!='bxyz' or p['fw'] not in ('bmi-cal-air2','bmi-cal-air3','mpu-cal-air3',*PHASE_FW) or p['lsb']!=16384 or p['range_g']!=2
            or not isinstance(p['rows'],list) or len(p['rows'])>20
            or not isinstance(p['sources'],list) or len(p['sources'])!=3):
        raise ValueError('capture format')
    numbers = [p[k] for k in ('id','run','first','last','lost','bad','mixed')] + p['sources']
    if (any(type(v)!=int or not 0<=v<2**32 for v in numbers) or not p['run']
            or p['last']>1 or p['mixed']>1 or not (p['rows'] or p['last'])):
        raise ValueError('capture header')
    if type(p.get("segment",0))!=int or not 0<=p.get("segment",0)<2**32:
        raise ValueError("segment")
    if p['last'] and (not isinstance(p.get('clipped'),list) or len(p['clipped'])!=4
                      or any(type(x)!=int or x<0 for x in p['clipped'])):
        raise ValueError('clipping counters')
    if phase and p['last'] and (not isinstance(p.get('unlocked'),list) or len(p['unlocked'])!=4
                               or any(type(x)!=int or x<0 for x in p['unlocked'])):
        raise ValueError('phase counters')
    for row in p['rows']:
        if not isinstance(row,list) or len(row)!=7+int(phase) or any(type(v)!=int for v in row):
            raise ValueError('capture row')
        us,turn,ch,*xyz,mask = row[:7]
        if phase and not (-18000<=row[7]<=18000 or row[7]==36000):
            raise ValueError('angle')
        if (not 1<=ch<=4 or not (0 if "pulse" in p else 1)<=turn<=3000 or abs(us)>3_000_000_000
                or any(not -32768<=x<=32767 for x in xyz)
                or (not below(xyz) and not (phase and -750<=row[7]<750)) or classify(xyz)[0]!=mask):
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
    end = packet['first']+len(packet.get('trace',packet.get('rows')))+1
    return f"BCACK {agent} {rev} {end} {packet['last']}".encode()


def export_capture(folder, info, records, *, autonomous=False):
    path = folder/'capture.jsonl'
    if not path.exists():
        return {'state':'missing' if 'source' in info else 'legacy'}
    agents = records[0]['agents']
    places = {(a,c):pos for a,c,pos in info['layout']}
    samples, finals, problems = defaultdict(dict), {}, set()
    segments=defaultdict(dict)
    by_place=defaultdict(Counter)
    unlocked={}
    phase=info.get('gate')=='phase15'
    mixed = info['source']=='mixed'
    pulse=info.get('pulse')
    trace,closed={},{}
    with path.open(encoding='utf8') as f:
        for line in f:
            try:
                p = json.loads(line)
                validate(p)
            except (ValueError, KeyError, TypeError):
                problems.add('invalid packet')
                continue
            a = p['id']
            if p['run']!=info['revision'] or a not in agents or p['mixed']!=mixed or (p['fw'] in PHASE_FW)!=phase:
                problems.add('unexpected run, agent or mode')
                continue
            if 'trace' in p:
                for i,row in enumerate(p['trace'],p['first']-TRACE+1):
                    if not pulse or trace.setdefault((i,a),row)!=row:problems.add(f'{a} conflicting trace')
                continue
            if pulse:
                if p.get('pulse',[])[:4]!=[pulse['span'],pulse['passes'],int(pulse['unique']),pulse['step']]:
                    problems.add(f'{a} pulse mismatch')
                elif p['last']:closed[a]=p['pulse'][4]
            elif 'pulse' in p:problems.add('unexpected pulse')
            stream=segments[a].setdefault(p.get("segment",0),len(segments[a]))
            if stream:problems.add(f'{a} restarted')
            for index,row in enumerate(p['rows'], p['first']):
                index+=stream<<32
                if samples[a].setdefault(index,row)!=row:
                    problems.add(f'{a} conflicting row')
            if p['last']:
                if phase:
                    unlocked[a]=p['unlocked']
                    if any(unlocked[a]):problems.add(f'{a} phase unavailable')
                final = (p['first']+len(p['rows']),p['sources'],p['lost'],p['bad'],p['clipped'])
                if finals.setdefault(a,final)!=final:
                    problems.add(f'{a} conflicting end')
    cycles=min((closed.get(a,0) for a in agents),default=0) if pulse else records[0]['turns']
    if pulse and not cycles:problems.add('no complete pulse cycle')
    emitted = defaultdict(list)
    counts = {}
    with ((folder/'signed-xyz.csv').open('w', newline='',encoding='utf-8-sig') as raw,
          (folder/'prime-sources.csv').open('w', newline='',encoding='utf-8-sig') as primes):
        w,v = csv.writer(raw),csv.writer(primes)
        keys = ['agent','index','us_from_start','interval','channel','place']
        w.writerow(keys+['X','Y','Z','mask',*SOURCES,'angle_deg','in_sector','below_015g','norm_g'])
        v.writerow(keys+['axis','source','prime','selected'])
        for a in agents:
            counter = Counter()
            for index,row in sorted(samples[a].items()):
                us,turn,ch,x,y,z,mask = row[:7]
                angle=row[7] if phase else None
                inside=not phase or -750<=angle<750
                low=below((x,y,z))
                if phase:
                    c=by_place[places[a,ch]]
                    c['sector']+=int(inside)
                    c['both']+=int(inside and low)
                    c['above']+=int(inside and not low)
                    c['outside']+=int(not inside and angle!=36000)
                    c['unknown']+=int(angle==36000)
                key = [a,index,us,turn,ch,places[a,ch]]
                values = classify((x,y,z))[1]
                w.writerow(key+[x,y,z,mask]+[' '.join(str(n) for _,src,n in values if src==s) for s in SOURCES]+
                           ['' if angle in (None,36000) else angle/100,
                            '' if angle in (None,36000) else int(inside),int(low),math.hypot(x,y,z)/16384])
                for axis,src,n in values:
                    selected = inside and (mixed or src=='direct')
                    v.writerow(key+[axis,src,n,int(selected)])
                    if inside:counter[src]+=1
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
            elif local!=(list(dict.fromkeys(emitted[key])) if pulse and pulse['unique'] else emitted[key]):
                mismatches.append(key)
            else:
                checked+=1
    expected = cycles*len(agents)
    result = dict(state='partial' if problems or mismatches or checked!=expected else 'complete',
                  source=info['source'],lsb=16384,range_g=2,agents=counts,issues=sorted(problems),
                  totals={k:sum(c[k] for c in counts.values()) for k in ('rows',*SOURCES)},
                  checked=checked,expected=expected,radio_missing=radio_missing,mismatches=mismatches)
    if pulse:
        result['pulse_report']=pulse_report(folder,agents,pulse,cycles,closed,trace,emitted)
    if autonomous:
        turns=records[0]['turns']
        for a in agents:
            if not pulse and any(not 1<=r[1]<=turns for r in samples[a].values()):
                problems.add(f'{a} interval outside plan')
            hits=[by_place[places[a,ch]]['sector'] for ch in range(1,5)]
            if not all(hits):problems.add(f'{a} missing sector data')
            expected_hits=info.get('journal_hits',{}).get(str(a))
            if expected_hits is not None and hits!=expected_hits:
                problems.add(f'{a} sector count differs from journal')
        result.update(state='partial' if problems else 'complete',issues=sorted(problems),
                      checked=None,expected=None,radio_check='unobserved')
        if pulse:
            # Keep statistical bins comparable with historical runs. Include
            # edge passages and all multiplicities, independently of AIR policy.
            bins=defaultdict(dict)
            values=defaultdict(list)
            for a in agents:
                for idx,row in samples[a].items():
                    k=max(1,min(turns,1+row[0]//882353))
                    bins[a][idx]=[row[0],k,*row[2:]]
                    if -750<=row[7]<750:
                        values[k,a].extend(v for _,s,v in classify(row[3:6])[1] if mixed or s=='direct')
            samples,emitted=bins,values
        analysis=result['analysis']=island_statistics(samples,emitted,agents,turns,not problems)
        axes=3*analysis['sector']
        analysis['direct_pct']=round(100*result['totals']['direct']/axes,2) if axes and not problems else None
    if phase:
        result.update(gate='phase15',places=dict(by_place),unlocked=unlocked)
    (folder/'sources.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    return result


def island_statistics(samples,emitted,agents,turns,complete):
    """Count original agent contributions once, never the six retransmissions."""
    from statistics import median
    by_turn=Counter()
    for a in agents:
        for row in samples[a].values():
            if -750<=row[7]<750:by_turn[row[1]]+=1
    counts=Counter()
    intervals=[]
    for turn in range(1,turns+1):
        groups=[emitted.get((turn,a),[]) for a in agents]
        current=Counter(v for group in groups for v in group)
        counts.update(current)
        shared=Counter(v for group in groups for v in set(group))
        intervals.append(dict(interval=turn,sector=by_turn[turn],selected=sum(current.values()),
                              distinct=len(current),participants=sum(bool(g) for g in groups),
                              common=sorted(v for v,n in shared.items() if n==len(agents)),
                              repeated_across_agents=sum(n>=2 for n in shared.values())))
    total=sum(counts.values())
    result=dict(selected=total,distinct=len(counts),repeats=total-len(counts),
                repeat_pct=round(100*(total-len(counts))/total,2) if total else None,
                frequencies=counts.most_common(),intervals=intervals,sector=sum(by_turn.values()),
                complete=complete,shared_intervals=None,empty_intervals=None,outliers=None)
    if complete:
        result.update(shared_intervals=sum(bool(r['common']) for r in intervals),
                      empty_intervals=sum(r['selected']==0 for r in intervals))
        # Descriptive flag only. Normalize for the number of in-sector samples.
        rates={r['interval']:r['selected']/r['sector'] for r in intervals if r['sector']}
        if len(rates)>=10:
            mid=median(rates.values())
            mad=median(abs(x-mid) for x in rates.values())
            if mad>0:
                result['outliers']=[k for k,v in rates.items() if abs(v-mid)>6*1.4826*mad]
    return result

def pulse_report(folder,agents,config,cycles,closed,trace,emitted):
    """Queue timestamps, not antenna timestamps. Only complete passes count."""
    passes=config['passes']
    spans=[]
    delays=[]
    queued=heard=full=attempts=entries=0
    with (folder/'pulse.csv').open('w',newline='',encoding='utf-8-sig') as f:
        out=csv.writer(f)
        out.writerow(['cycle','agent','closed_ms','first_queue_ms','values','passes_queued',
                      'passes_heard_all','flags','expected_values'])
        for k in range(1,max(closed.values(),default=0)+1):
            values=[n for a in agents for n in emitted[k,a]]
            size=len(set(values)) if config['unique'] else len(values)
            times=[]
            ends=[]
            good=k<=cycles
            if good:entries+=size
            for a in agents:
                row=trace.get((k,a))
                out.writerow([k,a,*(row[:6] if row else ['']*6),size if k<=cycles else ''])
                if not row:
                    good=False
                    continue
                end,first,n,q,h,flags=row[:6]
                if k>cycles:continue
                attempts+=1
                queued+=q
                heard+=h
                if first:
                    times.append(first)
                    ends.append(end)
                good &= bool(first and n==size and q==passes and h==passes and not flags)
            if good:full+=1
            if len(times)==len(agents):
                spans.append(max(times)-min(times))
                delays.append(min(times)-max(ends))
    return dict(cycles=cycles,closed=closed,complete=full,records=attempts,
                radio=radio_report.diagnostics(folder,agents,passes,cycles,trace),
                entries=entries,expected=passes*cycles*len(agents),queued=queued,heard=heard,
                max_skew_ms=max(spans,default=None),delay_ms=[min(delays),max(delays)] if delays else None)
