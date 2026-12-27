"""Offline measurement test. Input is angular motion, no motor model or network."""
import math
from pathlib import Path
import random
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from bmi_cal import FRAME
from bmi_layout import wheel_layout
from bmi_rpm import Rim, SOURCE


def run(seed=10):
    rand = random.Random(seed)
    layout = wheel_layout("from_supply")
    boards = list(dict.fromkeys(a for a, _, _ in layout))
    locations = {(a,c):p for a,c,p in layout}
    radii = [rand.uniform(.1764,.1836) for _ in layout]
    bias = [rand.uniform(-.08,.08) for _ in layout]
    times = [rand.randrange(16) for _ in boards]
    rings = [[] for _ in boards]
    rim = Rim()
    angle = prior = second = 0
    # Prescribed speeds for testing the estimator. No relation to duty cycle.
    for target in (0,10,20,30,40,50,60,70):
        measured = []
        errors = {}
        for interval in range(17):
            for sub in range(16):
                u = min(1.,(interval + sub/16)/2)
                rpm = prior + (target-prior) * (1 - math.cos(math.pi*u))/2
                w = rpm * math.pi/30
                alpha = (target-prior)*math.pi**2/120*math.sin(math.pi*u)
                stamp = second*16+sub
                for idx, board in enumerate(boards):
                    sample = []
                    for ch in range(1,5):
                        pos = locations[board,ch]-1
                        theta = angle+pos*math.pi/12
                        scale = radii[pos]/9.80665
                        xyz = [math.cos(theta)-scale*w*w+bias[pos],
                               math.sin(theta)+scale*alpha, .1]
                        sample.append([round(4096*(v+rand.gauss(0,.005))) for v in xyz])
                    ring = rings[idx]
                    ring.append(sample)
                    if len(ring)>18:
                        ring.pop(0)
                    if sub!=times[idx] or len(ring)<18:
                        continue
                    data = b''.join(FRAME.pack(round(j*62500/32),*xyz)
                                    for j,frame in enumerate(ring) for xyz in frame)
                    skew = (idx+1)*3100000
                    packet=[15,0,(stamp-17)*62500+skew,91,-skew,data.hex()]
                    rim.take(board,dict(fw=SOURCE,bc=packet),stamp/16)
                angle += w/16
            second += 1
            result = rim.read(second)
            if second<5:
                continue
            if result["reason"]:
                reason = result["reason"]
                errors[reason] = errors.get(reason,0)+1
            elif interval>=12:
                measured.append(result["rpm"])
        yield target, measured, errors, rim.fault
        prior = target


if __name__ == "__main__":
    for target, measured, errors, faults in run():
        print(target,len(measured),round(statistics.mean(measured),3) if measured else None,
              errors,faults)
