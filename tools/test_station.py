"""Station tests. No hardware, no worker threads of the installation."""
import http.client
from http.server import HTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"))
import monitor
import station


def tearDownModule():
    monitor.cmd_sock.close()


class Console(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name

    def test_rim_field(self):
        packet = dict(type="rmag", raw=[-20, 0, 10], ut=[-3, 0, 4], gain=7, addr=12,
                      temp=26.4, at=2**32-20, ms=30)
        boards = {}
        reg = {str(i): dict(id=i, label=str(i)) for i in (22, 25, 23, 26, 27, 28)}
        with patch.object(monitor, "REG", reg), patch.object(monitor, "agents", boards):
            for mac, info in reg.items():
                data = dict(packet, mac=mac, id=info["id"])
                monitor.ingest(100, "", json.dumps(data), live=True)
                monitor.ingest(98, "", json.dumps(dict(data, temp=99)))
                monitor.ingest(101, "", json.dumps(dict(data, id=10, temp=88)))
                self.assertIsNone(boards[mac]["last"])
            rows = station.snapshot(self.folder, boards, [], 101)["agents"]
            self.assertEqual(len(rows), 6)
            for row in rows:
                mag = row["magnetometer"]
                self.assertFalse(row["live"])
                self.assertTrue(mag["fresh"])
                self.assertAlmostEqual(mag["t"], 99.95)
                self.assertEqual(mag["temp"], 26.4)
                self.assertEqual(mag["magnitude"], 5)
            old = station.snapshot(self.folder, boards, [], 115)["agents"]
            self.assertFalse(any(row["magnetometer"]["fresh"] for row in old))
        for invalid in (dict(ut=[1,2]), dict(raw=[0,0,32768]), dict(gain=8),
                        dict(temp=float("nan")), dict(ms=5000)):
            self.assertIsNone(station.magnetic_sample(dict(packet, **invalid), 100))
        self.assertTrue(station.magnetic_sample(dict(packet, raw=[-32768,0,0]), 100)["clipped"])

    def test_field_archive_and_replay(self):
        packet = dict(type="rmag", id=22, mac="board", at=100, ms=132, addr=12, gain=7,
                      temp=25, raw=[-100, 0, 100], ut=[-15, 0, 24.2])
        boards = {}
        with patch.object(monitor, "REG", {"board": dict(id=22, label="22")}), \
                patch.object(monitor, "agents", boards), patch.object(monitor, "RAW_DIR", self.folder):
            monitor.handle_datagram(200, "127.0.0.1", json.dumps(packet))
            saved = json.loads(Path(monitor.raw_path(200)).read_text(encoding="utf8"))
            self.assertEqual(json.loads(saved["raw"]), packet)
            before = boards["board"]["rmag"]
            boards.clear()
            monitor.ingest(saved["rx"], saved["ip"], saved["raw"])
            self.assertEqual(boards["board"]["rmag"], before)

    def test_positions(self):
        initial = station.read_groups(self.folder)
        self.assertIsNone(initial[0]["agent"])
        for agent in [8, 22, 25, 28, -3, 0, True, 2.1]:
            with self.assertRaises(ValueError):
                station.save_groups(self.folder, [dict(initial[0], agent=agent)])
        fixed = dict(initial[0], agent=24)
        single = dict(agent=9, kind="single", names=["У стойки"])
        with self.assertRaises(ValueError):
            station.validate([fixed, fixed])
        station.save_groups(self.folder, [fixed, single])
        self.assertEqual(station.read_groups(self.folder), [fixed, single])
        self.assertEqual(station.read_groups(self.folder)[0]["names"], initial[0]["names"])

    def test_separate_cells_and_ages(self):
        now = time.time()
        station.save_groups(self.folder, [dict(station.DEFAULT[0], agent=24)])
        data = b"".join(station.bmi_cal.FRAME.pack(i, 0, 0, -4096-i) for i in range(4))
        packet = dict(t=now, bc=[15,0,0,0,0,data.hex()])
        boards = {n:dict(id=n, fw="bmi-cal2", registered=True, last=now, p3=packet) for n in [24,25]}
        primary = dict(id=8, age=0, last=dict(mean=[1000210,10], sd=[32,30], t1=now),
                       base=dict(fits=True, dc=[1000200,3]))
        s = station.snapshot(self.folder, boards, [primary], now)
        self.assertEqual([a["agent"] for a in s["agents"]], [22,25,23,26,27,28])
        layout=station.available_layouts()["1"]["from_supply"]
        self.assertEqual([(a["agent"],p["channel"],p["place"],p["name"]) for a in s["agents"] for p in a["places"]],
                         [(a,ch,pos,station.CHANNELS[ch-1]) for a,ch,pos in layout])
        self.assertEqual(s["cells"][0]["data"]["g"], [round(1+i/4096,6) for i in range(4)])
        self.assertEqual(s["primary"]["delta"],10)
        self.assertEqual(station.snapshot(self.folder,boards,[primary],now+21)["primary"]["g"], None)
        self.assertIsNone(station.snapshot(self.folder,boards,[],now+6)["cells"][0]["data"])
        packet["bc"][0]=7
        self.assertIsNone(station.four(packet))
        packet["bc"][-1]=""
        self.assertEqual(station.four(packet)["g"], [None]*4)

    def test_intersection(self):
        def agent(mask):
            return dict(bw=dict(rev=8, heard_bits=mask+"0"*56, sent_bits="00000007"+"0"*56,
                                air=dict(rev=8, rounds=3, sent=3, failed=0, total=125, hash=1)))
        boards = [agent("00000003") for _ in range(5)]+[agent("00000005")]
        self.assertEqual(station.exchange(boards), dict(turns=3,sample=3,sent=3,heard=1,total=125))
        boards[-1]["bw"]["air"]["hash"]=9
        self.assertIsNone(station.exchange(boards)["total"])
        boards[-1]["bw"]["rev"]=4
        self.assertIsNone(station.exchange(boards))
        boards[-1]=agent("00000005")
        for b in boards:
            b["bw"]["air"].update(sent=257,rounds=257)
        self.assertEqual(station.exchange(boards)["sample"],256)
        boards[-1]["bw"]["air"]["sent"]=256
        result = station.exchange(boards)
        self.assertEqual(result["sample"],255)
        self.assertEqual(result["heard"],0)

    def test_stop_without_profile(self):
        boards={n:dict(id=n, registered=True, last=time.time() if n!=25 else 0, ip="127.0.0.1",
                       fw="bmi-air3",gen=None) for n in [22,25,28]}
        with patch.multiple(monitor,agents=boards), patch.object(monitor,"cmd_sock") as sock, \
                patch.object(monitor,"motors") as motors, patch.object(monitor,"coils") as coils, \
                patch.object(monitor,"runner"), patch.object(monitor.bmi_cal,"session"):
            motors.set.side_effect=RuntimeError("test")
            result = monitor.station_stop()
            coils.all_off.assert_called_once()
            self.assertEqual(result["offline"], [25])
            self.assertEqual(result["sent"], [22,28])
            self.assertEqual(len(result["failed"]),1)
            self.assertEqual([c.args[0] for c in sock.sendto.call_args_list],[b"BW1 22 0",b"BW1 28 0"])

    def test_http(self):
        with patch.multiple(monitor, agents={}, DATA=self.folder), \
                HTTPServer(("127.0.0.1",0),monitor.Handler) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()

            def request(path, body=None, code=200):
                client=http.client.HTTPConnection(*srv.server_address,timeout=5)
                try:
                    client.request("POST" if body else "GET", path,json.dumps(body) if body else None)
                    resp=client.getresponse()
                    data=resp.read()
                    self.assertEqual(resp.status,code,data[:160])
                    return data
                finally:
                    client.close()
            try:
                for path in ("/","/plan","/pult"):
                    self.assertIn(b"station.js", request(path))
                self.assertIn(b"bHalt",request("/archive"))
                for path in ("/station.js","/station.css","/rim-field.js"):
                    self.assertGreater(len(request(path)),1000)
                self.assertEqual(len(json.loads(request("/api/station"))["agents"]),6)
                request("/api/station",dict(action="positions",groups=[{}]),400)
                request("/api/station",dict(action="positions",groups=[]))
                self.assertEqual(json.loads(request("/api/station"))["cells"],[])
            finally:
                srv.shutdown()
                thread.join(3)


if __name__ == "__main__":
    unittest.main()
