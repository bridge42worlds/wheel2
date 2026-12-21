"""Directed ESP-NOW observations. Units are local receiver counts and dBm."""
import time


def integer(v, low=0, high=0xffffffff):
    return type(v) is int and low <= v <= high


def parse(p, t):
    keys = ("cid", "vid", "cycle", "cycles", "expected", "age", "espnow", "rateErrors")
    if not all(integer(p.get(k)) for k in keys):
        return None
    rows = p.get("links")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 15:
        return None
    if not p["cycles"] or not 3*p["cycles"] <= p["expected"] <= 9*p["cycles"]:
        return None
    seen = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != 5:
            return None
        src, rx, votes, dbm, size = row
        if not (integer(src, 1, 255) and src not in seen and src != p.get("id") and
                integer(rx, 0, p["expected"]) and integer(votes, 0, min(rx,p["cycles"])) and
                integer(dbm, -127, 0) and integer(size, 0, 1470)):
            return None
        seen.add(src)
    return {**{k:p[k] for k in keys}, "links":rows, "t":t-p["age"]}


def snapshot(agents, now=None):
    now = time.time() if now is None else now
    result = []
    for agent in agents:
        dest = agent.get("id")
        if not integer(dest, 1, 255):
            continue
        beats = agent.get("nbr") or {}
        report = agent.get("radio_links")
        peers = {}
        for row in beats.get("nb", []):
            if not isinstance(row,list) or len(row)<4:
                continue
            src,dbm,age,total=row[:4]
            if src==dest or not (integer(src,1,255) and integer(dbm,-127,127) and integer(age) and integer(total)):
                continue
            peers[src]={"heartbeat":dbm if dbm<0 else None,"age":max(0,int(now-beats["t"]+age)),"count":total}
        summary = None
        if report:
            summary={k:v for k,v in report.items() if k not in ("t","links")}
            summary["age"]=max(0,int(now-report["t"]))
            for src,rx,votes,dbm,size in report["links"]:
                peers.setdefault(src,{}).update(rx=rx,votes=votes,dbm=dbm or None,max_bytes=size)
        if peers or summary:
            result.append(dict(id=dest, peers=peers, report=summary))
    return dict(rows=sorted(result,key=lambda r:r["id"]),fresh=30)
