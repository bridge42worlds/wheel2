"""Run the actual USB sketch against simulated Wire and the real PC decoder."""
import io
from pathlib import Path
import subprocess
from mpu24_run import Capture

exe = Path(__file__).resolve().parents[1]/"build"/"mpu24_host.exe"

def simulate(cmd,*args,drop=False):
    n=int(cmd[1])
    files=[io.BytesIO() for _ in range(n)] if cmd.startswith("r") else []
    cap=Capture(n,files)
    raw=subprocess.check_output([exe,cmd,*args]).decode("ascii")
    for line in raw.splitlines():
        if drop and line.startswith("DATA,2,"):
            drop=False
            continue
        cap.consume(line)
    for i,f in enumerate(files):
        assert f.getvalue()==bytes((j+i)%256 for j in range(60000*6))
    return cap.summary()

if __name__=="__main__":
    for n in (2,4):
        for mode in "cr":
            res=simulate(mode+str(n))
            assert res["total_values"]==n*180000
            assert all(not s["warnings"] for s in res["sensors"].values())
    for args,drop in [(("missing",),False),(("overflow",),False),((),True)]:
        try:
            simulate("r4",*args,drop=drop)
        except ValueError as err:
            print("Detected:",err)
        else:
            raise AssertionError("missed failure")
    print("PASS: simulated 2/4 sensors, raw bytes and counters")
