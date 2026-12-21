"""Launch the monitor normally, or request a graceful restart from a supervised copy."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
STATE=ROOT/"build"/"monitor-local"
ID=STATE/"instance.json"

def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1",port))==0

def run():
    STATE.mkdir(parents=True,exist_ok=True)
    # Only one supervisor can acquire the file lock. OS releases it on exit.
    import msvcrt
    with (STATE/"supervisor.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        if occupied(8090):
            raise SystemExit("Port 8090 is already in use. A second server was not started.")
        ID.unlink(missing_ok=True)
        while True:
            result=subprocess.run([sys.executable,"-X","utf8","-u","server/monitor.py"],
                cwd=ROOT,env={**os.environ,"WHEEL_LOCAL_RESTART":str(STATE)})
            if result.returncode!=75:
                return result.returncode
            if occupied(8090):
                raise SystemExit("Port 8090 occupied after shutdown")

def restart():
    if not ID.exists():
        raise SystemExit("No supervised monitor is running.")
    old=json.loads(ID.read_text(encoding="ascii"))
    key=old["token"]
    refused=STATE/(key+".refused")
    refused.unlink(missing_ok=True)
    (STATE/(key+".restart")).touch(exist_ok=False)
    for _ in range(240):
        time.sleep(.5)
        if refused.exists():
            raise SystemExit(refused.read_text(encoding="utf8"))
        if ID.exists() and json.loads(ID.read_text(encoding="ascii"))["token"]!=key:
            with urllib.request.urlopen("http://127.0.0.1:8090/api/control",timeout=5) as response:
                print("Restarted. Turn settings:", "rb" in json.load(response)["default"])
            return
    raise SystemExit("Restart not confirmed. Inspect monitor log.")

if __name__=="__main__":
    if sys.argv[1:]==["restart"]:
        restart()
    elif len(sys.argv)==1:
        sys.exit(run())
    else:
        raise SystemExit("monitor_service.py [restart]")
