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
    print("PASS: session, motor and coil guards, busy refusal, idle shutdown")

if __name__=='__main__':
    test()
