"""Offline tests for the passive station receiver. No real network interface."""
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
import bmi_cal
from bmi_packets import AIR, DATA, HEADER, MAGIC
from prime_watch import Observer, Series
from station import exchange
from bmi_prime_report import summary

IDS = [28, 27, 26, 23, 25, 22]
AGENTS = [(n, f"ip{n}") for n in IDS]
TRACE = Path(__file__).resolve().parents[1]/"build"/"bridge-path.bin"


def packet(turn, slot, values, rev=91, kind=DATA):
    return (HEADER.pack(MAGIC, rev, turn, 0, kind, slot, 0,
                        len(values), 0, len(values)) + struct.pack(f"<{len(values)}H", *values))


class PrimeWatch(unittest.TestCase):
    def setUp(self):
        self.log = io.StringIO()
        self.run = Series(91, AGENTS, 240, self.log)

    def put(self, k, rows):
        for slot, values in enumerate(rows):
            msg = packet(k, slot, values)
            self.assertTrue(self.run.add(k, msg, AGENTS[slot][1]))

    def test_quality_and_duplicates(self):
        self.put(1, [[], [3,3], [3,7], [5], [11], [3]])
        self.put(1, [[], [3,3]])  # network retries
        self.put(2, [[5]]*5)
        self.assertFalse(self.run.add(2, packet(2,5,[5],rev=40), "ip22"))
        self.assertFalse(self.run.add(2, packet(2,5,[5]), "ip28"))
        self.assertTrue(self.run.add(2, packet(2,5,[5],kind=AIR), "ip22"))
        self.put(3, [[5]]*6)
        one = self.run.snapshot("receiving")
        self.assertEqual(one["last"]["total"], 7)
        self.assertEqual(one["last"]["examples"], [3])
        self.assertEqual(one["zeros"], [1,0,0,0,0,0])
        self.assertFalse(self.run.add(3,packet(1,0,[7]),"ip28"))
        self.run.close_through(3)
        st = self.run.snapshot("finished")
        self.assertEqual(st["complete"], 2)
        self.assertEqual(st["partial"], 1)
        self.assertIsNone(st["last"]["lag_pct"])
        self.assertEqual(st["late"], 1)
        records = [json.loads(s) for s in self.log.getvalue().splitlines()]
        self.assertEqual(records[0]["agents"], IDS)
        self.assertEqual(records[1]["local"][0:2], [[], [3,3]])
        self.assertIsNone(records[2]["local"][5])
        self.assertEqual(records[3]["shared6"], 1)

    def test_zero_conflict_and_gaps(self):
        self.put(1, [[]]*6)
        self.put(2, [[]]*6)
        self.put(2, [[7]])  # contradictory DATA
        self.put(4, [[7]]*6)
        self.run.close_through(4)
        s = self.run.snapshot("finished")
        self.assertEqual([s[k] for k in ("empty","conflicts","missed","complete")], [1,1,1,2])
        self.assertEqual(s["zeros"], [1]*6)
        self.assertIsNone(s["same_pct"])
        self.assertIsNone(self.run.recent[0]["overlap_pct"])
        self.assertIsNone(s["last"]["lag_pct"])

    def test_shifted_and_stationary(self):
        # Every cell has the same numbers. Synchrony changes, sizes do not.
        self.put(1, [[3,3]]*6)
        self.put(2, [[3,3]]*6)
        self.put(3, [[7,7]]*6)
        self.run.close_through(3)
        s = self.run.snapshot("finished")
        self.assertEqual((s["same_pct"], s["lag_pct"], s["paired"]), (100,50,2))
        self.assertEqual(s["peak"]["turn"], 3)
        json.dumps(s, allow_nan=False)

    def test_explicit_zero_on_console(self):
        air = [dict(sent=1, failed=0, rev=1, rounds=1, hash=123, total=0) for _ in AGENTS]
        agents = [dict(bw=dict(air=a, rev=1)) for a in air]
        for a in air:
            self.assertIsNone(exchange(agents)["total"])
            a["assembled"] = True
        self.assertEqual(exchange(agents)["total"], 0)

    def test_worker_stop_flush_and_busy_port(self):
        stop = threading.Event()
        sock = Mock()
        replies = [(packet(1,i,[7]), (ip,39724)) for i, (_,ip) in enumerate(AGENTS)]
        def recv(_):
            if len(replies)==1:
                stop.set()
            return replies.pop()
        sock.recvfrom.side_effect = recv
        obs = Observer()
        class Context:
            def __enter__(self):
                return sock
            def __exit__(self,*_):
                pass
            recvfrom=sock.recvfrom
        obs._run(self.run, Context(), stop)
        self.assertEqual(obs.snapshot(True)["recent"][0]["shared6"],1)
        self.assertEqual(obs.snapshot()["state"],"stopped")
        with tempfile.TemporaryDirectory() as folder, patch("prime_watch.socket.socket") as ctor:
            ctor.return_value.bind.side_effect = OSError("busy")
            warning = obs.start(folder,91,[],240,None,None)
            self.assertIn("39724",warning)
            self.assertEqual(obs.snapshot()["state"],"error")
            ctor.return_value.close.assert_called_once()

    def test_dispatch_opens_before_commands(self):
        events = []
        reg = {n:dict(registered=True, id=n, last=time.time(), ip=ip, fw="bmi-air3")
               for n,ip in AGENTS}
        obs = Mock()
        def start(_, rev, pending, turns, name, direction, **options):
            self.assertEqual([n for n,_,_ in pending], IDS)
            events.append("observe")
        obs.start.side_effect = start
        commands = [(n,n,f"BW2 {n} 1 1234") for n in IDS]
        with patch("bmi_cal.load_windows",return_value=commands):
            bmi_cal.dispatch(".", "1.json", reg, lambda cmd,ip:events.append(ip),
                             observer=obs, direction="to_supply")
        self.assertEqual(events, ["observe"]+[ip for _,ip in AGENTS])

    def test_full_length_on_bridge(self):
        s=Series(91, AGENTS, 1, self.log, mode="N1", bridge_ip="motor")
        for i in range(6):
            for part in (2,0,1):
                msg=HEADER.pack(MAGIC,91,1,0,DATA,i,part,2163,0,721)+struct.pack("<H",7)*721
                self.assertEqual(len(msg),1470)
                self.assertFalse(s.add(0,msg,AGENTS[i][1]))
                self.assertTrue(s.add(0,msg,"motor"))
        s.close_through(1)
        result=s.snapshot("finished")
        self.assertEqual(result["last"]["total"],12978)
        self.assertIsNone(result["verified"])  # relay does not forward six AIR copies
        self.assertIsNone(result["last"]["verified"])

    @unittest.skipUnless(TRACE.is_file(), "run test_bmi_bridge_path.cpp to generate trace")
    def test_firmware_to_bridge_to_station(self):
        words = (2,3,3,5,7,11,13,17)
        lengths = [[0]*6, [0,1,721,722,1443,2163], [2163]*6, [8]*6]
        for rev,mode in ((7001,"N1"),(7002,"N2")):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/"series.jsonl"
                with path.open("w",encoding="utf8") as log, TRACE.open("rb") as f:
                    series=Series(rev,AGENTS,4,log,mode=mode,bridge_ip="motor")
                    while h:=f.read(8):
                        ms,n=struct.unpack("<II",h)
                        data=f.read(n)
                        self.assertEqual(series.add(ms/1000,data,"motor"), HEADER.unpack_from(data)[1]==rev)
                    series.close_through(4)
                records=[json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
                self.assertEqual(len(records),5)
                for k,counts in enumerate(lengths,1):
                    self.assertEqual(records[k]["counts"],counts)
                    for i,row in enumerate(records[k]["local"]):
                        self.assertEqual(row,[words[(j+i+k)%8] for j in range(counts[i])])
                result=summary(path)
                self.assertEqual((result["complete"],result["zeros"],result["hits"]),(4,7,18076))

    def test_modes_observer_and_motor_handshake(self):
        commands=[(f"0200000000{n:02x}",n,f"BW2 {n} 1 1234") for n in IDS]
        reg={mac:dict(registered=True, id=n, last=time.time(), ip=f"ip{n}", fw="bmi-air4",
                      p3=dict(t=time.time(),bw=dict(radio_v=1,now_v=2))) for mac,n,_ in commands}
        obs=Mock()
        obs.start.return_value=None
        messages=[]
        def launch(mode=None,observe=None,ack=True):
            messages.clear()
            obs.reset_mock()
            with patch("bmi_cal.load_windows",return_value=commands):
                return bmi_cal.dispatch(".", "1.json",reg,lambda cmd,ip:messages.append((ip,cmd)),
                                        observer=obs, mode=mode, observe=observe,
                                        bridge_ack=lambda ip,revision:ack)
        self.assertEqual(launch()["mode"],"N1")
        obs.start.assert_not_called()
        for mode in ("U1","U2","N1","N2"):
            self.assertEqual(launch(mode,False)["observation"],"off")
            obs.start.assert_not_called()
            self.assertTrue(all(c.endswith(" "+mode) for _,c in messages))
            self.assertEqual(len(messages),6)
        with self.assertRaisesRegex(ValueError,"№10"):
            launch("N2",True)
        self.assertFalse(messages)
        reg["motor"]=dict(registered=True,id=10,kind="M",ip="motor",last=time.time(),mtel=dict(bwm=1))
        with self.assertRaisesRegex(ValueError,"подтверждения"):
            launch("N1", True,False)
        self.assertEqual([ip for ip,_ in messages],["motor"]*2)
        self.assertEqual(messages[-1][1],"BWM1 0")
        result=launch("N2", True)
        self.assertEqual(result["observation"],"bridge")
        self.assertEqual(obs.start.call_args.kwargs["bridge_ip"],"motor")
        self.assertEqual(messages[0],("motor",f"BWM1 {result['revision']} 1080 E "+
                                     " ".join(mac for mac,_,_ in commands)))
        self.assertEqual(len(messages),7)
        self.assertEqual(launch("U1",True)["observation"],"udp")
        self.assertIsNone(obs.start.call_args.kwargs["bridge_ip"])
        reg[commands[1][0]]["p3"]["bw"]["now_v"]=0
        with self.assertRaisesRegex(ValueError,"ESP-NOW"):
            launch("N1", False)
        self.assertFalse(messages)
        self.assertEqual(launch("U2",False)["mode"],"U2")


if __name__ == "__main__":
    unittest.main()
