"""Cross-check the monitor log and the independently received BMI bench packets."""
import csv
import collections
import json
import statistics as st
import struct
import sys
from pathlib import Path
from bmi_sim import IDS, MAPPED_FW, prime, PERIOD


def read_blocks(path):
    with path.open('rb') as f:
        while header:=f.read(6):
            turn,slot,n=struct.unpack('<HHH',header)
            yield turn,slot,struct.unpack(f'<{n}H',f.read(2*n))


def mask_for(value):
    if len(value)!=64:
        raise ValueError('malformed confirmation record')
    return sum(int(value[i:i+8],16)<<(4*i) for i in range(0,len(value),8))


def reconstruct(final, snapshots):
    """Rebuild outcomes from a 256-turn rolling window. Reject missing coverage."""
    sent=heard=last=0
    for item in [*snapshots,final]:
        if not item or item.get('rev')!=final['rev'] or item.get('air',{}).get('rev')!=final['rev']:
            continue
        air=item['air']
        end=air['sent']+air['failed']
        if end<last or end>last+256:
            raise ValueError('incomplete rolling telemetry')
        if end==last:
            continue
        send_bits=mask_for(item['sent_bits'])
        hear_bits=mask_for(item['heard_bits'])
        # A slot must be immutable until its turn ages out of the 256-bit ring.
        for turn in range(max(0,end-256),last):
            if ((send_bits>>(turn%256))&1)!=(sent>>turn)&1 or ((hear_bits>>(turn%256))&1)!=(heard>>turn)&1:
                raise ValueError('inconsistent overlap in rolling history')
        for turn in range(last,end):
            sent|=((send_bits>>(turn%256))&1)<<turn
            heard|=((hear_bits>>(turn%256))&1)<<turn
        if sent.bit_count()!=air['sent'] or heard.bit_count()!=air['heard_all'] or heard & ~sent:
            raise ValueError('invalid rolling telemetry')
        last=end
    if last!=final['air']['rounds']:
        raise ValueError('pending turn at shutdown')
    return heard,sent


def summary(folder):
    folder=Path(folder)
    radio=json.loads((folder/'air.json').read_text())
    meta=radio['summary']
    n=meta['expected']
    rows=radio['turns']
    agents=json.loads((folder/'agents.json').read_text())
    ids=IDS
    if 'slots' in meta or meta.get('firmware') in MAPPED_FW:
        slots=meta.get('slots',[])
        ids=[i for i,_ in slots]
        if (sorted(ids)!=sorted(IDS) or meta.get('direction') not in ('from_supply','to_supply')
                or any(code not in ('1234','2143','3412','4321','1432','2341','3214','4123')
                       or str((agents.get(str(i)) or {}).get('map'))!=code for i,code in slots)):
            raise ValueError('Missing or mismatched channel order')
    if set(agents)!=set(map(str, IDS)) or any(
            not b or b['rev']!=meta['revision'] or b['air']['rev']!=meta['revision']
            or b['fault'] or b['armed']!=n+1 for b in agents.values()):
        raise ValueError(f'{folder}: incomplete series or stale results')
    totals=collections.Counter()
    nonprime=0
    by_turn=collections.defaultdict(list)
    for turn,slot,block in read_blocks(folder/'local_tables.bin'):
        if not 1<=turn<=n or not 0<=slot<6 or len(block)!=rows[str(turn)]['parts_by_cell'][slot]:
            raise ValueError('invalid received table')
        nonprime+=sum(not prime(x) for x in block)
        totals[ids[slot]]+=len(block)
        by_turn[turn].extend(block)
    full=[int(k) for k,v in rows.items() if v['verified']]
    if any(len(by_turn[k])!=rows[str(k)]['numbers'] for k in full):
        raise ValueError('inconsistent received length')
    complete_set=set(full)
    times=[rows[str(k)]['complete_ms'] for k in full]
    unique=[len(set(by_turn[k])) for k in full]
    metrics=[json.loads(line) for line in (folder/'health.jsonl').read_text().splitlines()]
    reports=[b['air'] for b in agents.values()]
    statuses=[b['sim'] for b in agents.values()]
    errors={k:sum(s[k] for s in statuses) for k in ['io','late','off','full']}
    m=4*len(agents)*(n+1)
    good=sum(sum(b['ok']) for b in agents.values())
    generated={int(i):b['abs']-b['sim']['first'] for i,b in agents.items()}
    doses=[sum(s['frames']) for s in statuses]
    raw=3*sum(doses)
    heard=[r['heard_all'] for r in reports]
    ok=[r['sent'] for r in reports]
    complete={}
    data_requests=set()
    data_replies=set()
    parts=collections.defaultdict(set)
    last_gate=(23/24+18/360)*PERIOD*1000
    with (folder/'arrival.csv').open(newline='') as f:
        for row in csv.DictReader(f):
            if row['kind']=='6':
                data_requests.add(int(row['turn']))
            if row['kind']=='2' and meta.get('schedule') in (30,31) and int(row['stamp'])>=100:
                data_replies.add(int(row['turn']))
            if row['kind']!='4':
                continue
            k=int(row['turn'])
            if k not in complete_set or k in complete:
                continue
            parts[k].add((row['src'],row['part']))
            if len(parts[k])==6*((rows[str(k)]['numbers']+559)//560):
                complete[k]=round(float(row['ms_from_first_gate'])-last_gate,2)
    if len(complete)!=len(full):
        raise ValueError("incomplete packet timing")
    common=common_air=None
    failed_turns=failed_send=None
    if all(b.get('heard_bits') for b in agents.values()):
        bits=sent_bits=(1<<n)-1
        for i,b in agents.items():
            if n>256:
                samples=[x.get('bw') for x in metrics if x['id']==int(i)]
                ack,sent=reconstruct(b,samples)
            else:
                ack=mask_for(b['heard_bits'])
                sent=mask_for(b['sent_bits'])
            if (ack & ~sent or ack.bit_count()!=b['air']['heard_all'] or
                    sent.bit_count()!=b['air']['sent'] or sent>>n):
                raise ValueError("mismatched per-turn counters")
            bits&=ack
            sent_bits&=sent
        common=sum((bits>>(turn-1))&1 for turn in full if complete[turn]<=1000*PERIOD)
        common_air=sum((sent_bits>>(turn-1))&1 for turn in full if complete[turn]<=1000*PERIOD)
        failed_turns=[k for k in range(1,n+1) if not (bits>>(k-1))&1]
        failed_send=[k for k in range(1,n+1) if not (sent_bits>>(k-1))&1]
    elif min(heard)==n and len(full)==n:
        common=common_air=sum(x<=1000*PERIOD for x in complete.values())
    elapsed=list(complete.values())
    # Observations on the laptop may miss requests or replies. A response on
    # a successful turn is not sufficient proof that a loss was prevented.
    retried=data_requests|data_replies
    joined_retries=None
    if failed_turns is not None:
        joined_retries=sorted(k for k in retried-set(failed_turns)
                              if k in complete and complete[k]<=1000*PERIOD)
    fixes=[b.get('local_fix') for b in agents.values()]
    local_totals=[sum(x[k] for x in fixes) for k in (0,1)] if all(fixes) else None
    if nonprime!=sum(v['nonprime'] for v in rows.values()):
        raise ValueError('prime validation mismatch')
    board_counts=[b['air']['rounds'] for b in agents.values()]
    counters=collections.defaultdict(list)
    for x in metrics:
        counters[x['id']].append(x)
    if set(counters)!=set(IDS) or any(not r for r in counters.values()):
        raise ValueError('health log incomplete')
    r=dict(**meta,failed_turns=failed_turns,failed_send=failed_send,
           unverified=sorted(set(range(1,n+1))-complete_set),windows=good,expected_windows=m,errors=errors,frames=sum(doses),raw=raw,
           first_included_hits=sum(b['abs'] for b in agents.values()),
           hits=sum(generated.values()),received=sum(totals.values()),
           by_agent=generated,received_by_agent={i:totals[i] for i in ids},
           nonprime=nonprime,unique_mean=round(st.mean(unique),1) if unique else None,
           mHz_range=[min(min(s['mHz']) for s in statuses),max(max(s['mHz']) for s in statuses)],
           controls=[sum(b.get('edges',[0]*3)[k] for b in agents.values()) for k in range(3)],
           repairs=[sum(b.get('repairs',[0,0])[k] for b in agents.values()) for k in range(2)],
           local_repairs=local_totals,seen_request_turns=sorted(data_requests),
           seen_reply_turns=sorted(data_replies),joint_retry_turns=joined_retries,
           rounds=[min(board_counts),max(board_counts)],
           calc_us=max(s['calc_us'] for s in statuses),fifo_bytes=max(s['peak'] for s in statuses),
           heard_range=[min(heard),max(heard)],sent_range=[min(ok),max(ok)],joint=common,emitted_all=common_air,
           after_last_gate_ms=[round(st.mean(elapsed),2),max(elapsed)] if elapsed else [],
           late_after_gate=sum(x>PERIOD*1000 for x in elapsed),
           sample_raw_hits=sum(b['raw'] for b in agents.values()),
           observed_within=sum(t<=PERIOD*1000 for t in times),
           ms=[round(st.mean(times),2),max(times)] if times else [],
           timing_max=[max(z) for z in zip(*(b.get('rt',[]) for b in agents.values()))],
           heap_min=min(x['heap'] for x in metrics),temp_max=max(x['temp'] for x in metrics),
           reboots=sum(v['rbt']!=u['rbt'] or (v.get('ms',0) or 0)<(u.get('ms',0) or 0)
                       for data in counters.values() for u,v in zip(data,data[1:])))
    return r


if __name__=='__main__':
    for name in sys.argv[1:]:
        print(json.dumps(summary(name)))
