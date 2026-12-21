import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"server"))
import monitor as m
import radio_map as rm
import json
p=dict(type="links",mac="00:00:00:00:00:01",id=6,cid=12,vid=3,cycle=18,cycles=10,expected=90,
       age=1,espnow=2,rateErrors=0,links=[[14,88,10,-64,530],[3,0,0,0,0]])
rep=rm.parse(p,100)
assert rep and not rm.parse(dict(p,links=p["links"]*2),100)
assert not rm.parse(dict(p,links=[[14,91,0,-10,5]]),100)
assert not rm.parse(dict(p,links=[[14,0,2,-10,0]]),100)
d=rm.snapshot([dict(id=6,radio_links=rep,nbr=dict(t=85,nb=[[14,-69,2,10,1,39]]))],now=102)
row=d["rows"][0]
assert row["peers"][14]["age"]==19 and row["report"]["age"]==3
assert row["peers"][3]["rx"]==0 and row["peers"][3]["dbm"] is None
assert rm.snapshot([dict(id=6,radio_links=rep)],now=150)["rows"][0]["report"]["age"]>30
for er in [0,1,6,24]:
    c=m.validate_cfg(dict(m.DEFAULT_CFG,vl=1,gw=1,p3=1,ve=1,er=er))
    assert f" er={er} " in m.cfg_line(dict(c,cid=41))
for er in [2,5,24.5,True]:
    try:m.validate_cfg(dict(m.DEFAULT_CFG,vl=1,ve=1,er=er))
    except ValueError:continue
    raise AssertionError(er)
assert m.validate_cfg(m.DEFAULT_CFG)["er"]==0
print("PASS: directed map, stale observations, counters, rate settings")
