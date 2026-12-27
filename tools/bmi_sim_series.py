"""Repeat stationary runs on the first wheel, with inter-run health checks."""
import argparse
import json
import time

import bmi_sim
from bmi_sim_report import summary


def series(schedules, turns, repeat, direction=None):
    for _ in range(repeat):
        for mode in schedules:
            before=bmi_sim.check_targets()
            if any(a['values']['temp']>=70 or a['values']['heap']<48000
                   for a in before.values()):
                raise RuntimeError('insufficient memory or high temperature before series')
            folder=bmi_sim.run(turns,mode,direction)
            row=summary(folder)
            (folder/'summary.json').write_text(json.dumps(row,indent=2),encoding='utf8')
            print('RESULT',mode,folder.name,row['windows'],row['verified'],row['joint'],
                  row['controls'],row['repairs'],flush=True)
            if (row['nonprime'] or row['reboots'] or row['temp_max']>=70 or
                row['errors']['io'] or row['errors']['full'] or
                row['windows']<.97*row['expected_windows']):
                raise RuntimeError(f'check before next series: {folder}')
            time.sleep(2)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('schedules',nargs='+',type=int,choices=range(32))
    ap.add_argument('--turns',type=int,default=240)
    ap.add_argument('--repeat',type=int,default=1)
    ap.add_argument('--direction',choices=bmi_sim.DIRECTIONS)
    args=ap.parse_args()
    if not 1<=args.turns<=3000 or args.repeat<1:
        ap.error('expected 1..3000 turns and a positive repeat count')
    series(args.schedules,args.turns,args.repeat,args.direction)
