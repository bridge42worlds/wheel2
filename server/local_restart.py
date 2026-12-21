"""Local-only restart requests, valid for a single running instance."""
import json
import os
from pathlib import Path
import time
import uuid

RELOAD = 75

def serve(server, directory, blocked):
    if not directory:
        server.serve_forever()
        return
    root = Path(directory)
    token = uuid.uuid4().hex
    identity = root / "instance.json"
    temp = root / (token + ".tmp")
    temp.write_text(json.dumps(dict(token=token,pid=os.getpid())),encoding="ascii")
    temp.replace(identity)
    request = root / (token + ".restart")
    server.timeout = 0.4
    try:
        while True:
            server.handle_request()
            if not request.exists():
                continue
            age = time.time()-request.stat().st_mtime
            request.unlink()
            if not 0 <= age < 10:
                continue
            reason = blocked()
            if reason:
                (root / (token+".refused")).write_text(reason, encoding="utf8")
                continue
            print("[server] idle, local restart requested",flush=True)
            server.server_close()
            raise SystemExit(RELOAD)
    finally:
        identity.unlink(missing_ok=True)
