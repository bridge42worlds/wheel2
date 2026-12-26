"""Pass an estimated profile into the same gate, FIFO and counting code as ESP32."""
import csv
import math
import subprocess
import statistics
from test_bmi_cal import wheel,bc,Path

ids=list(range(11,17))
angles=[i*15+1.08*math.sin(1.82*i)+.26*math.sin(.94*i) for i in range(24)]
profile=bc.analyse(ids,wheel(ids,offsets=angles))
profile.update(version=1,active=False,agents=ids,width_deg=18,range_g=8)
assert profile['fitted']==24
commands=bc.window_commands(profile,42)
root=Path(__file__).resolve().parents[1]
exe=root/'build/bw.exe'
for rpm, drift in [(74,False),(72.53,False),(74,True),(72.53,True)]:
    payload=' '.join(map(str,angles))+f'\n{rpm}\n'+'\n'.join(commands.values())+'\n'
    run=subprocess.run([str(exe)]+(["drift"] if drift else []),input=payload,text=True,capture_output=True)
    if run.returncode:
        raise RuntimeError(run.stderr)
    period=60e6/rpm
    times=[[] for _ in range(24)]
    errors=[];widths=[];nominal=[]
    for row in run.stdout.splitlines():
        i,n,t,w,valid,peak=map(int,row.split())
        assert n==len(times[i]) and valid and peak<1020
        times[i].append((t,t+w))
        deg=360*(t+w/2)/period
        errors.append(math.remainder(deg-angles[i],360))
        widths.append(360*w/period)
        # Same measured first gate, but skip the inter-sensor correction.
        first_start, first_end=times[i//4*4][n]
        nominal.append(math.remainder((first_start+first_end)*180/period+15*(i%4)-angles[i],360))
    assert all(len(t)==240 for t in times)
    overlaps=[]
    for i,series in enumerate(times):
        following=times[(i+1)%24]
        for start,end in series:
            # Compare against actual next event, not extrapolation beyond the record.
            nxt=next((t for t,_ in following if t>start),None)
            if nxt is not None:
                overlaps.append((i+1,(end-nxt)*360/period))
    assert len(overlaps)==24*240-1
    assert all(sum(a==i for a,o in overlaps)>=239 for i in range(1,25))
    rms=lambda x:math.sqrt(statistics.mean(t*t for t in x))
    print(rpm,drift,len(errors),len(overlaps),'rms/max',round(rms(errors),4),round(max(map(abs,errors)),4),
          'nominal rms',round(rms(nominal),4),'width',round(min(widths),4),round(max(widths),4),
          'min overlap',round(min(o for _,o in overlaps),4),'seam',round(min(o for a,o in overlaps if a==24),4))
    assert min(o for _,o in overlaps)>0
    assert max(map(abs,errors))<.6 and rms(errors)<rms(nominal)
    with (root/f'build/bw-{rpm}-{int(drift)}.csv').open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['from','to','intervals','min_deg','mean_deg','max_deg'])
        for i in range(1,25):
            vals=[x for a,x in overlaps if a==i]
            w.writerow([i,i%24+1,len(vals),min(vals),statistics.mean(vals),max(vals)])
