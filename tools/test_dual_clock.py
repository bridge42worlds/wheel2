"""Offline clock checks. Add --replay to build and run the 12-board mixed test."""
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"server"))
import dual_clock as dc


def packet(slot, rows, run=7, groups=1, done=False):
    return dict(type="p3", fw="bmi-dual2" if slot < 6 else "mpu-dual2",
                bw=dict(rev=run, clk=rows, dual=dict(slot=slot, groups=groups, done=done)))


def observation(seq, base, offset, kind=0, group=1):
    # Leader receives after 100 us, waits 3 ms and sends back via a symmetric path.
    ticks = [base+offset, base+100, base+3100, base+3200+offset]
    return [seq, kind, group, (ticks[-1]+150)&dc.MASK, 2000 if kind==1 else 0,
            430+seq, 25, *(x&dc.MASK for x in ticks)]


class TestClock(unittest.TestCase):
    def setUp(self):
        self.watch = dc.Watch()

    def test_rollover_offset_sign_and_temperature(self):
        for offset in (-45678, 13456):
            row = observation(1, dc.MASK-offset-3000, offset)
            self.assertEqual(dc.decode(row, 3, 0).measurement(), (offset, 200, 150))
        first = observation(1, dc.MASK-3500, 0, 1)
        air = observation(2, 100000, 4, 2)
        self.watch.take(31, packet(2,[air,first]), 10)
        b = self.watch.snapshot(now=10)["boards"][0]
        self.assertEqual(b["compute"]["end_us"],1849)
        self.assertEqual(b["air"]["temp_c"],43.2)
        self.assertEqual(b["change"],dict(group=1,delta_us=4,path_bound_us=200,temp_delta_c=0.1))
        self.assertIsNone(b["ppm"])

    def test_shared_echo_never_implies_zero_change(self):
        x = observation(1, 200, 50, 1)
        y = [2,2,1,x[3]+50,0,0,-1,*x[7:]]
        a,b = dc.decode(x,0,0), dc.decode(y,0,0)
        self.assertIsNone(dc.pair_change(a,b)["delta_us"])
        self.assertIsNone(dc.pair_change(a,b)["temp_delta_c"])
        self.assertIsNone(dc.pair_change(a,b._replace(group=2)))
        self.assertIsNone(dc.pair_change(a,b._replace(tick=b.tick+2000000))["delta_us"])

    def test_reordering_loss_duplicates_and_sessions(self):
        log = [observation(i, 10000*i, 10) for i in range(1,4)]
        self.watch.take(22,packet(0,log[2:]),0)
        self.assertEqual(self.watch.snapshot()["boards"][0]["gaps"],2)
        self.watch.take(22,packet(0,list(reversed(log))),1)
        self.watch.take(22,packet(0,list(reversed(log))),2)
        self.watch.take(22,packet(0,[observation(3, 11, 0)]),3)
        self.watch.take(22,packet(0,[log[0]],run=9),4)
        self.assertEqual(self.watch.snapshot()["run"],9)
        b = self.watch.snapshot(7)["boards"][0]
        self.assertEqual((b["gaps"], b["conflicts"], b["offset_us"]), (0,1,10))
        self.assertEqual(len(self.watch.export(7).splitlines()),4)
        with self.assertRaises(ValueError):
            self.watch.take(23,packet(0,[log[0]]),0)
        with self.assertRaises(ValueError):
            self.watch.take(22,packet(1,[log[0]]),0)

    def test_bad_packet_and_reference(self):
        row = observation(1,0,0)
        for x in ([True]+row[1:],row[:-1],row[:-1]+[10000000],row[:5]+[0,4000]):
            with self.assertRaises(ValueError):
                self.watch.take(25,packet(0,[x]),0)
        with self.assertRaises(ValueError):
            self.watch.take(25,packet(11,[row]),0)
        self.watch.take(25,packet(11,[row[:7]]),0)
        ref = self.watch.snapshot()["boards"][0]
        self.assertTrue(all(ref[k] is None for k in ("offset_us","ppm","rtt_us","median_ppm")))

    def test_monitor_ingest_and_download(self):
        from unittest.mock import Mock, patch
        import monitor
        f = packet(0,[observation(1, 100, 4)])
        f["mac"] = "test-clock"
        with patch.object(dc,"watch",self.watch), patch.object(monitor,"refresh_registry"), \
             patch.object(monitor,"agents",{}), patch.object(monitor,"recent",{}), \
             patch.object(monitor,"REG",{"test-clock":{"id":31}}):
            monitor.ingest(12,"local",json.dumps(f),live=False)
            handler = Mock(path="/api/dual-clock?run=7")
            monitor.Handler._get(handler)
            self.assertEqual(handler.send_json.call_args.args[0]["boards"][0]["agent"],31)
            handler.path += "&csv=1"
            monitor.Handler._get(handler)
            self.assertIn(b"7,0,31,1,sample",handler.wfile.write.call_args.args[0])
            handler.path = "/api/dual-clock?run=oops"
            monitor.Handler._get(handler)
            self.assertEqual(handler.send_json.call_args.args[1],400)

    def test_passive_receivers_and_reboot(self):
        plan = dict(rev=7,boot=8,marks=[[1,0,0,20,200,0,-1]])
        self.watch.take_ref(10,"motor",plan,12)
        self.watch.take_ref(10,"motor",plan,18)
        self.assertIsNone(self.watch.snapshot()["run"])
        r=self.watch.snapshot(7,now=19)["references"][0]
        self.assertEqual((r["records"],r["age_s"],r["temp_c"]),(1,7,None))
        for bad in (dict(plan,marks=[[True,1,0,0,0,0,-1]]),dict(plan,boot=None),dict(plan,marks=[])):
            with self.assertRaises(ValueError):
                self.watch.take_ref(10,"motor",bad,19)
        self.watch.take_ref(10,"motor",dict(plan,boot=9),20)
        self.assertEqual(self.watch.snapshot(7)["references"][0]["conflicts"],1)

    def test_motor_comparison_expiry_and_different_beacons(self):
        for i in range(61):
            tx=(dc.MASK-10000000+i*1000000)&dc.MASK
            self.watch.take(32,packet(1,[observation(i+1,tx,500+i*10)]),i)
            for agent,role in ((10,"motor"),(13,"coil1")):
                row=[i+1,1,2,(tx+agent)&dc.MASK,(tx+100+i*3)&dc.MASK,410,5]
                self.watch.take_ref(agent,role,dict(rev=7,boot=1,marks=[row]),i)
        d=self.watch.snapshot(7,now=60)
        self.assertEqual(d["boards"][0]["motor_ppm"],7)
        self.assertEqual(d["references"][1]["matches"],0)
        self.assertIsNone(d["references"][1]["motor_ppm"])
        self.assertIsNone(self.watch.snapshot(7,now=66)["boards"][0]["motor_ppm"])

    def test_monitor_controllers(self):
        from unittest.mock import Mock, patch
        import monitor
        reg={str(i):{"id":i} for i in (10,13,21,20)}
        cfg={"slot":{"13":"coil","21":"coil"},"wheels":{"13":"1","21":"2"}}
        with patch.object(dc,"watch",self.watch), patch.object(monitor,"refresh_registry"), \
             patch.object(monitor,"agents",{}), patch.object(monitor,"recent",{}), \
             patch.object(monitor,"REG",reg), patch.object(monitor,"control",{"desired":{},"compose":cfg}), \
             patch.object(monitor,"ratings",None),patch.object(monitor,"series",{}):
            for mac in reg:
                tel=dict(type="tel",mac=mac,fw="bmi-bridge2",role=3,seq=1,up=30,
                         rclock=dict(rev=7,boot=1,marks=[[1,1,2,100,200,450,12]]))
                monitor.ingest(12,"local",json.dumps(tel),live=False)
            self.assertEqual([r["role"] for r in self.watch.snapshot(7)["references"]],["motor","coil1","coil2"])
            handler=Mock(path="/api/dual-clock?run=7&csv=refs")
            monitor.Handler._get(handler)
            self.assertIn(b"7,13,coil1",handler.wfile.write.call_args.args[0])

    def test_known_rate_does_not_depend_on_server_arrival_or_temperature(self):
        for i in range(121):
            row = observation(1+i, dc.MASK - 25000000 + 1000000*i, (1<<31)-600+12*i)
            self.watch.take(31,packet(0,[row]),2000+i*1.01)
        b = self.watch.snapshot()["boards"][0]
        self.assertEqual(b["ppm"],12)
        self.assertEqual(b["warming_c"],12)


def analyze(lines):
    watch = dc.Watch()
    for line in lines:
        if line.startswith("observer "):
            _,i,t,payload=line.split(" ",3)
            i=int(i)
            r=json.loads("{"+payload[1:]+"}")["rclock"]
            watch.take_ref((10,13,21)[i],("motor","coil1","coil2")[i],r,int(t)/1e6)
            continue
        if not line.startswith("clock "):
            continue
        _,run,slot,t,g,done,payload=line.split(" ",6)
        slot=int(slot)
        rows=json.loads("{"+payload[1:]+"}")["clk"]
        watch.take(31+slot, packet(slot,rows,int(run),int(g),bool(int(done))), int(t)/1e6)
    for run,n,groups in [(482,1,726),(491,10,73)]:
        snap=watch.snapshot(run,now=604)
        boards=snap["boards"]
        refs=snap["references"]
        print("observers",[(r["agent"],r["records"],r["gaps"],r["ppm"],r["motor_ppm"],r["matches"]) for r in refs])
        assert [r["agent"] for r in refs] == [10,13,21]
        assert all(not r["gaps"] and not r["conflicts"] and r["records"]>=1200 for r in refs)
        assert all(abs(r["ppm"]-v)<3 for r,v in zip(refs,[11,-7,5]))
        assert all(r["matches"]>200 and abs(r["motor_ppm"]-v)<1 for r,v in zip(refs[1:],[-18,-6]))
        expected=[4*i-20-11 for i in range(11)]+[-11]
        motor_errors=[abs(b["motor_ppm"]-v) for b,v in zip(boards,expected)]
        assert max(motor_errors)<4
        print(f"Max final error vs #10: {max(motor_errors):.3f} ppm")
        raw=list(csv.DictReader(io.StringIO(watch.export_refs(run).decode())))
        assert len(raw)==sum(r["records"] for r in refs)
        assert any(r["leader_compute_us"] and r["leader_air_queue_us"] and r["motor_rx_us"]
                   and r["temp_c"] and r["role"]=="coil2" for r in raw)
        assert len(boards)==12
        assert all(b["done"] and not b["gaps"] and not b["conflicts"] and b["computes"]==b["airs"]==groups
                   and b["groups"]==groups and b["median_ppm"] is not None for b in boards)
        errors=[abs(b["ppm"]-(4*b["slot"]-20)) for b in boards[:-1]]
        assert max(errors)<4
        assert boards[-1]["ppm"] is None
        events=set()
        for row in csv.DictReader(io.StringIO(watch.export(run).decode())):
            if row["event"]=="sample":
                continue
            key=int(row["slot"]),int(row["group"]),row["event"]
            assert key not in events and 1<=key[1]<=groups
            assert row["temp_c"] and row["temp_age_ms"]
            assert bool(row["a_local_us"])==(key[0]!=dc.LEADER)
            events.add(key)
        assert len(events)==groups*24
        print(f"N={n}, events={len(events)}, gaps=0, max final rate error={max(errors):.3f} ppm")


if __name__=="__main__":
    if "--replay" in sys.argv:
        import test_bmi_dual as runner
        runner.BUILD.mkdir(exist_ok=True)
        exe=runner.BUILD/("clock-replay"+runner.EXE)
        subprocess.run([*runner.compiler(),"-std=c++17","-O2","-UNDEBUG","-DMPU_DUAL",
                        "tools/test_bmi_dual.cpp","-o",str(exe)],cwd=ROOT,check=True)
        with subprocess.Popen([str(exe),"--mixed","--clock-test"], stdout=subprocess.PIPE,
                              text=True,encoding="utf8") as replay:
            analyze(replay.stdout)
            assert replay.wait()==0
    else:
        unittest.main()
