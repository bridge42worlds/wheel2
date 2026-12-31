"""Isolated monitor HTTP test. No receiver threads or installation traffic."""
import http.client
import http.server
from itertools import permutations
import json
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_bmi_cal import bc, wheel, Path
import bmi_layout
import monitor


def tearDownModule():
    monitor.cmd_sock.close()


class Layout(unittest.TestCase):
    def test_mixed_cells_keep_physical_slots(self):
        original=bmi_layout.december_layout()
        doc=json.loads(bmi_layout.DEC26_MAP.read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(bmi_layout,'MAP_FILE',Path(tmp)/'mixed.json'):
            for order in permutations(bmi_layout.CHANNELS):
                doc['cells'][2]['physical_channels']=order
                bmi_layout.MAP_FILE.write_text(json.dumps(doc),encoding="utf8")
                expected=original.copy()
                expected[8:12]=[[23,bmi_layout.CHANNELS.index(c)+1,n] for n,c in enumerate(order,9)]
                self.assertEqual(bmi_layout.wheel_layout('from_supply'),expected)
                self.assertEqual(bmi_layout.wheel_layout('to_supply'),expected[::-1])
                self.assertEqual(monitor.tablet.plan(dict(seconds=60))['layouts']['1'],expected)
                places=monitor.station.snapshot(tmp,{},[],0)['agents'][2]['places']
                self.assertEqual([p['name'] for p in places],list(order))
                self.assertEqual([p['place'] for p in places],[9,10,11,12])
            self.assertEqual(bmi_layout.december_layout(),original)

    def test_reject_corrupt_wiring(self):
        original = bmi_layout.MAP_FILE
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"wheel.json"
            with patch.object(bmi_layout, "MAP_FILE", path):
                for field, value in (("physical_channels", ["A68","A69","B68","B70"]),
                                     ("physical_channels", ["A68","B68","A69"]),
                                     ("physical_channels", ["A68","B68","A68","B69"]),
                                     ("confirmed_agent", 25), ("bus_A","D4/D5")):
                    data = json.loads(original.read_text())
                    data["cells"][0][field] = value
                    path.write_text(json.dumps(data))
                    with self.assertRaises(ValueError):
                        bmi_layout.wheel_layout("from_supply")

    def test_monitor(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sent, boards = [], {}
        session = bc.Session()
        with patch.object(monitor.prime_watch.observer, "start", return_value=None) as listener, \
                patch.object(bc, "session", session), patch.multiple(
                monitor, agents=boards, DATA=tmp.name,
                send_line=lambda line, ip:sent.append((line,ip))), \
                http.server.HTTPServer(("127.0.0.1",0),monitor.Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()

            def api(path="/api/bmi-cal", status=200, **body):
                client = http.client.HTTPConnection(*server.server_address, timeout=10)
                try:
                    client.request("POST" if body else "GET", path, json.dumps(body) if body else None)
                    resp = client.getresponse()
                    payload = resp.read().decode()
                    self.assertEqual(resp.status, status, payload[:120])
                    return payload if path=="/bmi-cal" else json.loads(payload)
                finally:
                    client.close()

            with patch.object(monitor.motors, "freeze") as freeze:
                self.assertFalse(api("/api/tablet-freeze",400,plan="x.plan")["ok"])
                prefix=Path(tmp.name)/"trial"
                monitor.tablet.save(prefix.with_suffix(".plan"),dict(autonomous=True,tach={"1":29},seconds=60))
                with patch.multiple(monitor,_threshold_log=str(prefix)+".log",
                                    _threshold_cancel=str(prefix)+".cancel"), patch.object(
                                    monitor,"_threshold_process") as process:
                    process.poll.return_value=None
                    self.assertFalse(api("/api/tablet-freeze",400,plan="other.plan")["ok"])
                    freeze.assert_not_called()
                    self.assertTrue(api("/api/tablet-freeze",plan="trial.plan")["ok"])
                    freeze.assert_called_once_with({"a":29},75,{"a":1})
                    freeze.reset_mock()
                    monitor.tablet.save(prefix.with_suffix(".plan"),dict(autonomous=True,seconds=120,
                                        tach={"1":29,"2":30},directions={"1":-1,"2":1}))
                    self.assertTrue(api("/api/tablet-freeze",plan="trial.plan")["ok"])
                    freeze.assert_called_once_with({"a":29,"b":30},135,{"a":-1,"b":1})

            def check_doc(path, mime=None):
                client = http.client.HTTPConnection(*server.server_address, timeout=10)
                try:
                    client.request("GET", path)
                    resp = client.getresponse()
                    data = resp.read()
                    if mime is None:
                        self.assertEqual(resp.status, 302, path)
                        self.assertEqual(resp.getheader("Location"), path + "/")
                    else:
                        self.assertEqual(resp.status, 200, path)
                        self.assertEqual(resp.headers.get_content_type(), mime, path)
                        self.assertTrue(data, path)
                finally:
                    client.close()

            try:
                page = api("/bmi-cal")
                self.assertIn('id="direction"', page)
                self.assertIn('/docs/img/wheel1_map.svg', page)
                for root in ("/docs", "/docs/en"):
                    check_doc(root)
                    check_doc(root + "/", "text/html")
                check_doc("/docs/bmi_windows.html", "text/html")
                check_doc("/docs/img/wheel1_map.svg", "image/svg+xml")
                check_doc("/docs/img/mpu24_20min.png", "image/png")
                maps = api()["wheel1"]
                self.assertEqual(maps["to_supply"], maps["from_supply"][::-1])
                self.assertEqual(api()["wheels"]["1"], maps)
                ids = [a for a,_,_ in maps["from_supply"][::4]]
                api(action="start",agents=ids,status=400)
                api(action="start",agents=ids,direction="to_supply",status=400)
                result = api(action="start",agents=ids,direction="from_supply")
                self.assertEqual(result["layout"],maps["from_supply"])
                codes = {a:''.join(str(c) for agent,c,_ in maps["from_supply"] if agent==a) for a in ids}
                offsets = [(j*4+code.index(str(ch)))*15
                           for j,code in enumerate(codes.values())
                           for ch in range(1,5)]
                for i, stream in wheel(ids,offsets=offsets).items():
                    session.data[i].extend(stream)
                    session.info[i] = {"mac":str(i)}
                fitted = api(action="stop")
                self.assertEqual(fitted["fitted"],24)
                self.assertEqual(fitted["wheel"],1)
                self.assertEqual(len(fitted["advice"]["edges"]),24)
                self.assertTrue(fitted["advice"]["ready"])
                self.assertAlmostEqual(fitted["advice"]["rpm"],74.07,delta=.4)
                name = api(action="save")["saved"]
                catalog = api("/api/bmi-windows")
                self.assertEqual(catalog["directions"][name],"from_supply")
                self.assertEqual(catalog["profile_wheels"][name],1)
                self.assertEqual(catalog["advice"][name],fitted["advice"])
                self.assertEqual(api("/api/station")["recommendations"]["1"]["profile"],name)
                api(action="apply",profile=name,wheel=2,direction="from_supply",status=400)
                for i in ids:
                    boards[str(i)] = dict(registered=True,id=i,fw="bmi-air3",ip=str(i),last=bc.time.time())
                api(action="apply",profile=name,direction="to_supply",status=400)
                self.assertFalse(sent)
                reply = api(action="apply",profile=name,direction="from_supply",turns=1)
                listener.assert_called_once()
                self.assertEqual([n for n,_,_ in listener.call_args.args[2]], ids)
                self.assertEqual(api("/api/bmi-primes"), {})
                self.assertEqual(reply["maps"],{str(a):code for a,code in codes.items()})
                self.assertEqual([ip for line,ip in sent],list(map(str,ids)))
                self.assertTrue(all(len(line)<1280 for line,ip in sent))
                # Only the new version accepts the mode suffix. No observer is
                # attached unless the operator asks for tables.
                for i in ids:
                    boards[str(i)].update(fw="bmi-air4",last=bc.time.time(),
                        p3=dict(t=bc.time.time(),bw=dict(radio_v=1,now_v=2)))
                for mode in ("N1","N2","U1","U2"):
                    sent.clear()
                    response=api(action="apply",profile=name,direction="from_supply",
                                 turns=3000,mode=mode,observe=False)
                    self.assertEqual(response["observation"],"off")
                    self.assertEqual(len(sent),6)
                    self.assertTrue(all(cmd.endswith(f" {slot} 3000 {mode}") and len(cmd)<1280
                                        for slot,(cmd,_) in enumerate(sent)))
                listener.assert_called_once()
                sent.clear()
                api(action="apply",profile=name,direction="from_supply",
                    mode="N1",observe=True,status=400)
                self.assertFalse(sent)
                for i in ids:
                    boards[str(i)]["fw"]="bmi-win2"
                sent.clear()
                api(action="apply",profile=name,direction="from_supply")
                self.assertEqual([len(line.split()) for line,ip in sent],[48]*6)
                api(action="disarm",profile=name,direction="to_supply")
                self.assertEqual([line for line,ip in sent[6:]],[f"BW1 {i} 0" for i in ids])
            finally:
                server.shutdown()
                worker.join()


if __name__=="__main__":
    unittest.main()
