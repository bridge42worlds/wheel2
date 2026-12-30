"""Passive, per-revision observer of local prime lists. No commands to agents."""
import json
import socket
import struct
import threading
import time
from collections import deque
from pathlib import Path

from bmi_packets import HEADER, DATA, PORT, Turn
from prime_overlap import Tracker


class Series:
    """Single writer. Keep only two radio turns open for delayed fragments."""

    def __init__(self, rev, agents, turns, log, profile=None, direction=None,
                 mode="U1", bridge_ip=None):
        self.rev, self.target = rev, turns
        self.idle_timeout = 150 if str(profile).startswith("pulse-") else 60
        self.mode, self.bridge_ip = mode, bridge_ip
        self.chunk = 721 if mode.startswith("N") else 560
        self.ids, self.ips = map(list, zip(*agents))
        self.pending, self.first = {}, {}
        self.tracker = Tracker()
        self.recent = deque(maxlen=60)
        self.closed = self.seen = self.complete = self.verified = 0
        self.late = self.conflicts = self.zero_turns = self.empty = 0
        self.zeros = [0] * 6
        self.paired = 0
        self.six = dict(turns=0, aligned=0, shifted=0)
        self.same = self.lag = 0.
        self.peak = self.last_event = None
        self.log = log
        self.write(dict(type="series", revision=rev, agents=self.ids, turns=turns,
                        profile=profile, direction=direction, started=time.time(),
                        mode=mode, via=10 if bridge_ip else None))

    def write(self, record):
        self.log.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")
        self.log.flush()

    def add(self, ts, message, ip):
        if len(message) < HEADER.size:
            return False
        _, rev, num, _, _, src, *_ = HEADER.unpack_from(message)
        if (rev != self.rev or not 1 <= num <= self.target or
                src >= 6 or ip != (self.bridge_ip or self.ips[src])):
            return False
        tr = self.pending.get(num) or Turn(max_turn=self.target, chunk=self.chunk)
        if not tr.add(ts, message):
            return False
        if num <= self.closed:
            self.late += 1
            return False
        self.pending[num] = tr
        self.first.setdefault(num, ts)
        self.close_through(num-2)
        return True

    def close_through(self, num):
        if num <= self.closed:
            return
        for k in sorted(i for i in self.pending if i <= num):
            tr = self.pending.pop(k)
            nxt = self.pending.get(k+1)
            report = tr.report(nxt.start if nxt else None)
            conflict = report["data_conflicts"]
            self.seen += 1
            self.conflicts += int(conflict)
            if self.mode == "U1":
                self.verified += int(report["verified"])
            else:
                # The bridge deliberately forwards no AIR. In the individual
                # modes there is no collective table to verify at all.
                report["verified"] = report["matching"] = None
            # A verified zero has a DATA header. Silence has no such header.
            blocks = [tr.table(DATA, i) for i in range(6)]
            lists = [None if b is None or conflict else
                     list(struct.unpack(f"<{len(b)//2}H", b)) for b in blocks]
            counts = [len(v) if v is not None else None for v in lists]
            zeros = [i for i, n in enumerate(counts) if n == 0]
            for i in zeros:
                self.zeros[i] += 1
            row = dict(turn=k, first_rx=self.first.pop(k), start_rx=tr.start,
                       counts=counts, zero=zeros, conflict=conflict,
                       verified=report["verified"], complete=None not in counts)
            if row["complete"]:
                self.complete += 1
                row.update(self.tracker.take(k, lists))
                if row["six"]:
                    self.six["turns"] += 6
                    for key, sizes in row["six"].items():
                        self.six[key] += sum(n > 0 for n in sizes)
                self.zero_turns += bool(zeros)
                self.empty += len(zeros) == 6
                same, lag = row["overlap_pct"], row["lag_pct"]
                if same is not None and lag is not None:
                    self.same += same
                    self.lag += lag
                    self.paired += 1
                    if self.peak is None or same-lag > self.peak["delta_pp"]:
                        self.peak = dict(turn=k, delta_pp=round(same-lag, 4))
            if zeros or row.get("low") or row.get("high"):
                self.last_event = row
            self.recent.append(row)
            self.write(dict(type="turn", **row, local=lists, radio=report))
        self.closed = num

    def snapshot(self, state):
        return dict(state=state, revision=self.rev, agents=self.ids, target=self.target,
                    mode=self.mode, via=10 if self.bridge_ip else None,
                    closed=self.closed, seen=self.seen, complete=self.complete,
                    missed=self.closed-self.seen, partial=self.seen-self.complete,
                    verified=self.verified if self.mode=="U1" else None,
                    conflicts=self.conflicts, late=self.late,
                    zeros=self.zeros.copy(), zero_turns=self.zero_turns, empty=self.empty,
                    last_event=self.last_event, last=self.recent[-1] if self.recent else None,
                    paired=self.paired, peak=self.peak, six=self.six.copy(),
                    same_pct=round(self.same/self.paired, 3) if self.paired else None,
                    lag_pct=round(self.lag/self.paired, 3) if self.paired else None)


class Observer:
    """One optional receiver per station. A busy port never blocks acquisition."""

    def __init__(self):
        self.lock = threading.Lock()
        self.worker = None
        self.cancel = threading.Event()
        self.latest = None
        self.history = []

    def snapshot(self, history=False):
        with self.lock:
            if not self.latest:
                return None
            return dict(self.latest, recent=self.history) if history else self.latest

    def _publish(self, status, history=()):
        with self.lock:
            self.latest, self.history = status, list(history)

    def stop(self):
        self.cancel.set()

    def start(self, directory, revision, pending, turns, profile, direction,
              *, mode="U1", bridge_ip=None, port=PORT):
        self.stop()
        if self.worker and self.worker.is_alive():
            self.worker.join(.6)
            if self.worker.is_alive():
                return "Ещё завершается запись предыдущей серии"
        self.cancel = threading.Event()
        sock = log = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024*1024)
            sock.bind(("", port))
            sock.settimeout(.2)
            folder = Path(directory)/"bmi-primes"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder/f"{time.time_ns()}-{revision}.jsonl"
            log = path.open("x", encoding="utf8")
            series = Series(revision, [(a, ip) for a, ip, _ in pending],
                            turns, log, profile, direction, mode, bridge_ip)
            self._publish(series.snapshot("waiting"))
            self.worker = threading.Thread(target=self._run, args=(series, sock, self.cancel),
                                           name="bmi-primes", daemon=True)
            self.worker.start()
        except (OSError, RuntimeError) as exc:
            if sock is not None:
                sock.close()
            if log is not None:
                log.close()
            msg = f"Статистика простых недоступна (UDP {PORT} или журнал) · {exc}"
            self._publish(dict(revision=revision, state="error", error=msg))
            return msg
        return None

    def _run(self, series, sock, cancel):
        state = "waiting"
        idle = time.monotonic()+600
        end = last = None
        try:
            with sock, series.log:
                while not cancel.is_set():
                    try:
                        msg, addr = sock.recvfrom(2048)
                    except socket.timeout:
                        msg = None
                    now = time.monotonic()
                    before = series.closed
                    if msg and series.add(time.time(), msg, addr[0]):
                        idle, last = now+series.idle_timeout, now
                        if series.target in series.pending and end is None:
                            end = now+2
                    if last and now-last >= 2 and series.pending:
                        series.close_through(max(series.pending))
                    if now >= idle or (end is not None and now >= end):
                        state = "finished" if end is not None else "timeout"
                        break
                    if before != series.closed or (state == "waiting" and last):
                        state = "receiving"
                        self._publish(series.snapshot(state), series.recent)
                else:
                    state = "stopped"
                series.close_through(max(series.pending, default=series.closed))
                result = series.snapshot(state)
                result["remaining"] = series.target-series.closed
                series.write(dict(type="summary", **result))
                self._publish(result, series.recent)
        except (OSError, ValueError, struct.error) as exc:
            self._publish(dict(series.snapshot("error"), error=str(exc)), series.recent)


observer = Observer()
