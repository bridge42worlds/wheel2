"""USB-only MPU24-v2. Store unmodified XYZ (big endian int16) and audit frame indices."""
import argparse
from contextlib import ExitStack
import json
import struct
import time
from pathlib import Path
import serial


class Capture:
    def __init__(self, count, files):
        self.count = count
        self.files = files
        self.frames = [0] * count
        self.results = {}
        self.last = [None] * count
        self.changes = [0] * count
        self.timeline = [0] * count

    def consume(self, line):
        if line.startswith(("FAIL", "STOP")):
            raise ValueError(line)
        if line.startswith("DATA,"):
            _, key, start, raw = line.split(",")
            index = int(key)-1
            chunk = bytes.fromhex(raw)
            if not self.files or not 0 <= index < self.count or int(key) in self.results:
                raise ValueError("Unexpected sensor data")
            if int(start) != self.frames[index] or not 0 < len(chunk) <= 96 or len(chunk)%6:
                raise ValueError(f"M{key}: gap, duplicate or incomplete XYZ")
            self.files[index].write(chunk)
            for sample in struct.iter_unpack(">hhh", chunk):
                if self.last[index] is not None and sample != self.last[index]:
                    self.changes[index] += 1
                self.last[index] = sample
            self.frames[index] += len(chunk)//6
            return
        if not line.startswith(("END,", "RUN,")):
            if line.startswith(("M", "state,")):
                return
            raise ValueError("Unexpected device output")
        state, *fields = line.split(",")
        i, us, frames, values, peak, gap, err, ovf, x, y, z = map(int, fields)
        if not (1 <= i <= self.count and i not in self.results and us > self.timeline[i-1]
                and frames and values == 3*frames and not err and not ovf and 0 < peak < 1024):
            raise ValueError(f"M{i}: invalid telemetry, I2C error or overflow")
        self.timeline[i-1] = us
        if self.files and (self.frames[i-1] != frames or self.last[i-1] != (x,y,z)):
            raise ValueError(f"M{i}: device and USB records differ")
        if state == "END":
            if not 60000000 <= us <= 61000000:
                raise ValueError(f"M{i}: unexpected duration")
            rate = frames*1e6/us
            warnings = []
            if abs(rate-1000) > 20:
                warnings.append("rate differs from 1 kHz by more than 2%")
            if self.files and not self.changes[i-1]:
                warnings.append("constant XYZ")
            self.results[i] = dict(us=us,frames=frames,values=values,hz=rate,values_s=3*rate,
                                   peak_pct=100*peak/1024,max_poll_ms=gap/1000,
                                   i2c_errors=err,overflow=ovf,usb_checked=bool(self.files),warnings=warnings)

    def summary(self):
        if len(self.results) != self.count:
            raise ValueError("Missing end record")
        return dict(sensors=self.results, total_values=sum(r["values"] for r in self.results.values()),
                    values_s=sum(r["values_s"] for r in self.results.values()))


def run(port, n, counters=False):
    dest = Path("logs") / time.strftime(f"mpu24_{n}_%Y%m%d_%H%M%S")
    dest.mkdir(parents=True)
    print(dest, flush=True)
    with ExitStack() as stack:
        files = [] if counters else [stack.enter_context((dest/f"M{i+1}.xyz").open("xb")) for i in range(n)]
        capture = Capture(n, files)
        log = stack.enter_context((dest/"status.csv").open("x"))
        dev = stack.enter_context(serial.Serial(port,115200,timeout=1))
        time.sleep(2)
        dev.reset_input_buffer()
        dev.write(b"?")
        if dev.readline().strip()!=b"MPU24-v2":
            raise ValueError("MPU24-v2 not detected")
        dev.write((("c" if counters else "r")+str(n)).encode())
        deadline=time.monotonic()+75
        pending=b""
        try:
            while time.monotonic()<deadline and len(capture.results)<n:
                pending += dev.read(max(1,dev.in_waiting))
                if len(pending)>262144:
                    raise ValueError("Malformed data stream")
                while b"\n" in pending:
                    raw,pending=pending.split(b"\n",1)
                    line=raw.decode("ascii").strip()
                    if not line:
                        continue
                    if not line.startswith("DATA,"):
                        print(line,file=log,flush=True)
                    capture.consume(line)
            report=capture.summary()
        finally:
            if len(capture.results)<n and dev.is_open:
                dev.write(b"s")
    (dest/"summary.json").write_text(json.dumps(report,indent=2),encoding="ascii")
    print(json.dumps(report))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("port")
    parser.add_argument("n",type=int,choices=(2,4))
    parser.add_argument("--counters",action="store_true",help="no raw USB transfer")
    run(**vars(parser.parse_args()))
