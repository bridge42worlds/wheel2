# Calibrating the window sensors and testing the GY-521 on the old rig

Phase 3 windows find the top of the wheel from the accelerometer itself. Near the top, with k = ω²r/g ≈ 1, the
magnitude of acceleration drops to zero in a "V" (17.5 mg per degree). A window starts when |a| falls below `ea`
for two records in a row. How the sensor is turned does not matter. What does matter is the accelerometer's
**zero offset**. On the MPU-6050 it reaches ±50 mg per axis. Then |a + b| reaches its minimum not at the top but
off to one side, by an angle ≈ tangential offset / g, up to ±3°. In the model
([tools/top_sim.py](../../tools/top_sim.py), 12 sensors, 74 rpm):

| | top error, median | 95 % | largest |
|---|---|---|---|
| zero offset up to ±50 mg, uncorrected | 1.24° | 3.27° | 5.4° |
| after calibration (offset error ±3 mg) | 0.18° | 0.48° | 0.74° |
| no offset at all | 0.17° | 0.45° | 0.70° |

The window is ±4° when the wheels alternate (pp=15). Without correction the top can fall outside it.

## Slow-rotation calibration

The wheel turns at a steady speed. In the sensor's axes a reading is the sum of three parts:

- the offset;
- the centripetal acceleration, which is constant and points to the axle;
- gravity, 1 g, which traces an exact circle in the wheel's plane once per revolution.

So **the points of one revolution lie on a circle of radius 1 g**, and its centre = offset + ω²·(r/g) towards the
axle. You need neither the sensor's orientation nor a gyroscope. The MPU-6050 gyro zero drifts by up to ±20 °/s,
which at 30 rpm is 10 % of the speed. So gyro-from-gravity calibration ([sensors.md](sensors.md)) does not work here.

1. **Agent** (pc=1): windows are off. Each window sensor collects readings in 6 s segments (200 per second) and fits
   a circle:
   - the plane is the direction of least spread;
   - the circle in it is a least-squares fit;
   - the speed comes from the point's angle on the circle over time.

   In the `p3` packet each sensor has a `cal` field with: segment number, points, turns, ω, centre (µg), plane
   axis, radius, deviation from the circle and angle spread.
2. **Server** ([server/p3cal.py](../../server/p3cal.py)): from the centres at 2–3 speeds it fits a line per axis,
   centre = offset + ω²·v.
   - The intercept is the zero offset.
   - The slope gives the radius and the direction to the axle.

   One speed is not enough, because there the offset and the centripetal term sit at one point. ω² must differ
   by at least 1.5×.
3. **Correction**: the server sends the offset to the agent as the agent's own parameters, in 0.1 mg:
   - `c0x c0y c0z` for sensor 0 (D4/D5);
   - `c1x c1y c1z` for sensor 1 (D8/D9).

   It applies on the fly, and the setting number stays the same. The firmware subtracts the offset before taking
   the magnitude of acceleration, which is used for window entry, the top fit and the window's "floor".
   **The records that go into the number stay raw.**

The offset along the wheel axle cannot be told apart from axle tilt (gravity adds a constant sin(tilt) there). It
does not move the top either, because the "V" is symmetric. The tangential part is what matters.

The model ([tools/test_p3cal.py](../../tools/test_p3cal.py)) ran 20 randomly turned sensors with 8–20 mg noise,
vibration and wandering speed. It recovered:

- the in-plane offset within 1.2 mg;
- the radius within 0.5 mm;
- the top shift within 0.07°.

Two speeds (30 and 45 rpm) do as well as three (30·45·60). The on-board code was checked against the reference by
a line-by-line Python translation; they agree to 0.001 mg.

The server remembers the offset (`control.json`, `cb`), and it rides on top of any later settings and compositions.
Collection (`pc`) lasts only until the next setting.

### Running it

```
python tools/p3cal_run.py --ids 6,14 --rpm 30,45,60 --sec 40 --apply
```

What the tool does:

1. Switches collection on. It sets only `pc` and leaves everything else on the agent as it is.
2. Spins the wheels with the motors in rpm mode, step by step: 15 s to settle, then 40 s of collection (6 segments).
3. At the end it stops the wheels and switches collection off. It does this on an error and on Ctrl+C too.

The result goes to `data/p3cal/` and to the screen for each sensor:

- the zero offset (mg): tangential, towards the axle and along the axle, plus how far the top would move uncorrected;
- the sensor radius in mm, to compare with a ruler;
- the circle radius in g, which is the accelerometer scale (≈ 1.000; 2 % off means the scale is wrong);
- the spread of the centres, which shows how cleanly the steps lined up.

Other options:

- `--no-motors`: you spin the wheels from the panel, and the tool only collects;
- `--show`: show what has already been collected;
- without `--apply` the offsets are only shown.

Speed is capped at 90 rpm (the PWM ceiling).

By hand:

- `GET /api/p3cal` returns the segments and the fit;
- `POST /api/p3cal {"clear": true}` forgets the collected segments;
- `POST /api/p3cal {"set": {"<mac>": {"pc": 1}}}` or `{"c0x": 123, …}` sets keys on one agent.

## Testing the GY-521 on the old rig

Each wheel still carries one ICM-42688 (D4/D5, 200 records per second, windows from it: `fed`). On agents №6
(wheel 1) and №14 (wheel 2) we add a GY-521 on D8/D9 as window sensor 1. That gives two sensors on one agent in the
same revolution. The difference between their tops shows the method's real precision on hardware, with no model.

### Wiring

| GY-521 | old-rig agent |
|---|---|
| VCC | the agent's 3V3 (the agent is on the 5.1 V bus via a diode; the XIAO's own regulator gives 3.3 V; the module needs ~4 mA) |
| GND | agent GND |
| SCL | D9 (GPIO8) |
| SDA | D8 (GPIO7) |
| AD0 | to the module's GND (address 0x68) |
| XDA, XCL, INT | not connected |

Mount the module rigidly next to the ICM-42688. At the same radius the two tops coincide. If the radii differ, there
is a constant difference, and the watcher shows it. Orientation does not matter. D8/D9 are free on №6 and №14: the
firmware looks for an INA219 there at 0x40–0x4F and releases the bus if there is none. Soldering and continuity
checks are as in [wiring.md](wiring.md) (GY-521 section).

### Steps

1. **Firmware**: the new build (MPU-6050, `ea`/`wd`, calibration), by USB or Wi‑Fi.
   - The boot log shows `P3 ICM-42688 (rim, D4/D5): windows from rim samples, 200 Hz` and
     `P3 MPU-6050 bus 1 at 0x68 who=0x68 …`.
   - The `p3` packet lists two sensors: `"src":1` (rim) and `"src":0, "chip":1` (MPU-6050).
2. **Rest, 10 minutes**, wheel still: `python tools/p3_watch.py --ids 6,14 --min 10`.
   - `err`, `recov` and `ovf` do not grow.
   - The magnitude of acceleration is ≈ 1.00 g on both.
3. **Calibration**: `python tools/p3cal_run.py --ids 6,14 --apply`. Expect:
   - circle ≈ 1.000 g on both sensors;
   - ICM-42688 and MPU-6050 radii on one agent as measured with a ruler (any difference shows how far apart their
     radii are);
   - ICM-42688 offset a few mg, MPU-6050 up to 50 mg.
4. **Windows at weightlessness**, 30 minutes.
   - Set the wheels to "weightlessness" (74 rpm) and switch phase 3 on (p3=1, run=1).
   - Give №6 and №14 their own `ea=250 wd=50`.
     - Why wd=50: the ICM-42688 gives only 200 records per second. With wd=18 it has 3–4 records per window, too
       few to find the top. With wd=50 it has 10 records and the MPU-6050 has 50.
     - Why ea=250: entry then comes ~14° before the top, which leaves enough time when polling every 5 ms.
   - Watch: `python tools/p3_watch.py --ids 6,14 --min 30`.
5. **Bus endurance**: run overnight while spinning, `python tools/p3_watch.py --ids 6,14 --min 600`.

### What counts as success

| what | normal |
|---|---|
| `err`, `recov` | do not grow (a few per night is tolerable if no windows are lost) |
| `ovf`, `trunc` | 0 (wd=50 < the 81 ms buffer) |
| `nohit` | ≈ 0 at steady speed |
| top found (`ntop`/`wins`) | > 95 % |
| `pav` | 300–700 ‰ (threshold and read time fit) |
| MPU-6050 top minus ICM-42688 top | a constant (how they sit) and a spread ≤ 0.5° after calibration; uncorrected the constant is up to ±3° |
| agent temperature | as without the module (the module heats by milliwatts) |

The spread of the top difference holds both errors together: the ICM-42688 fits 10 records, the MPU-6050 fits 50.
So ≤ 0.5° leaves margin for a ±4° window.

If something grows:

- `recov` while spinning but not at rest: wires or soldering;
- `nohit`: zero offset or wrong speed (check the calibration and k ≈ 1).

Tools:

- [tools/p3cal_run.py](../../tools/p3cal_run.py): calibration;
- [tools/p3_watch.py](../../tools/p3_watch.py): watcher (packet CSV in `data/`, summary every minute);
- [tools/top_sim.py](../../tools/top_sim.py) and [tools/test_p3cal.py](../../tools/test_p3cal.py): models.
