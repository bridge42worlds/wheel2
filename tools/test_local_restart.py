"""Exercise the local control path without opening equipment sockets or contacting real agents."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json, sys, threading, time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import monitor
from local_restart import serve, RELOAD

def wait_for(path):
    for _ in range(60):
        if path.exists():
            return
        time.sleep(.05)
    raise AssertionError(path)

def test():
    assert not monitor.restart_blocked()
    with patch.object(monitor.bmi_cal.session, "active", True):
        assert 'calibration' in monitor.restart_blocked()
    with patch.dict(monitor.bmi_clock.active, board=({}, {}, time.monotonic()+10)):
        assert 'clock' in monitor.restart_blocked()
    packet = dict(t=time.time(),bw=dict(rev=42,armed=0,target=241))
    with patch.dict(monitor.agents, board=dict(id=25,gen=None,p3=packet)):
        assert monitor.busy_generators()==['№25']
        assert 'Generators' in monitor.restart_blocked()
        packet['bw']['armed']=240
        assert monitor.busy_generators()
        packet['bw'].pop('target')
        assert not monitor.restart_blocked()
        packet['bw']['air']={}
        assert monitor.busy_generators()  # older radio variant, no explicit target
        packet['bw']['armed']=241
        assert not monitor.restart_blocked()
        packet['bw']['armed']=1
        for key, value in [('fault',32), ('rev',0), ('armed',-1), ('target',None)]:
            with patch.dict(packet['bw'], {key:value}):
                assert not monitor.restart_blocked()
        packet['t']-=10
        assert not monitor.restart_blocked()
    with patch.dict(monitor.session_active,s={'id':1}):
        assert monitor.restart_blocked()
    with patch.object(monitor.motors,'brief',return_value=dict(phase_on=True)):
        assert 'Motor' in monitor.restart_blocked()
    with patch.object(monitor.coils,'brief',return_value=dict(wheels={1:dict(state='+')})):
        assert 'Coil' in monitor.restart_blocked()
    with TemporaryDirectory() as folder:
        root=Path(folder)
        identity=root/'instance.json'
        status=[]
        active=[True]
        def run():
            with ThreadingHTTPServer(('127.0.0.1',0),BaseHTTPRequestHandler) as server:
                try:
                    serve(server,folder,lambda: 'busy' if active[0] else None)
                except SystemExit as e:
                    status.append(e.code)
        thread=threading.Thread(target=run,daemon=True)
        thread.start()
        wait_for(identity)
        key=json.loads(identity.read_text())['token']
        req=root/(key+'.restart')
        req.touch()
        wait_for(root/(key+'.refused'))
        assert thread.is_alive()
        active[0]=False
        req.touch()
        thread.join(3)
        assert status==[RELOAD] and not identity.exists()
    print("PASS: BMI, session, motor and coil guards, busy refusal, idle shutdown")

if __name__=='__main__':
    test()
