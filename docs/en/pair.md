# A pair of wheels on the old rig: windows, volley, witness, distance

*Status as of 09.12.2026: the experiment is prepared but has not run on the hardware. The new sensors (ICM-20948) have
not arrived yet, so the experiment uses what is already on the wheels. By known physics the expected answer is zero:
counting primes on the boards should neither change the reading of a still sensor nor couple the wheels.*

## 1. Why

The theorists' proposal: two wheels turning in opposite directions are already a pair (they call it a resonator). One
sensor per wheel gives two active agents; a still witness between the wheels is the third element; then the field and
the phase-3 cycle: pumping → volley → common table. What we test:

1. **the witness** — does gravity between the wheels change at the moment of a volley;
2. **coupling of the wheels** — do the sensors of the two wheels agree more at the moment of a volley, in a way that
   vibration does not explain;
3. **distance** — if there is an effect, it should depend on the distance between the wheels;
4. **the volley itself** — do frames arrive, do tables agree, does the timing match on the two wheels.

## 2. What is on the old rig

| where | board | sensor | role in the experiment |
|---|---|---|---|
| wheel 1 | №6 | ICM-42688: acceleration and rotation, 200 Hz | counts: numbers from weightlessness windows |
| wheel 1 | №20 | MLX90393 inside the coil tube | watches the coil field |
| wheel 1 | №3, №5, №11, №12 | none: noise source | grounding |
| wheel 2 | №14 | ICM-42688 | counts |
| wheel 2 | №18 | MLX90393 inside the coil tube | watches the field |
| wheel 2 | №15, №16, №17, №19 | none: noise source | grounding |
| between the wheels | №8 | ADXL355, 504 Hz | witness |
| nearby | phone №9 | accelerometer, magnetometer | second witness |
| frame | №10 | — | motor agent, volley leader |
| coils | №13 (C1), №21 (C2) | INA219 | field, pack current and voltage |

**How many numbers.** A 30° window at 73 rpm lasts 68 ms — 13–14 sensor records (200 Hz). Each whole record (six axes)
→ SHA-256 → a 256-bit candidate. That gives about 0.2 primes per second per wheel, of the order of one prime per volley
(pumping is 5 turns).

## 3. What is new in the firmware

* **Phase-3 windows from the rim ICM-42688.** Readings come from the same rim polling that counts the turns (200 Hz).
  The window follows the same rules as for the ICM-20948: with `p3=1` it opens on the acceleration threshold near the
  top of the wheel, with `p3=2` at a random moment. These boards have no magnetometer, so the field in the record is
  zero. In the `p3` packet such a sensor has `src: 1`.
* **A noise source on a board without a sensor.** A board with no sensor at all still counts: the window records come
  from the board's hardware random number generator (with Wi‑Fi on, physical noise is mixed into it), 200 per second,
  as with the ICM-42688. Windows follow the board's clock: with `p3=1` once per 0.82 s turn (73 rpm), always at the
  same phase, as if the board passed through weightlessness; with `p3=2` at random moments. The window length is the
  same (`win` degrees of a turn), 13–14 records per window. There is no field or acceleration in the record. In the
  `p3` packet such a source has `src: 2`.
* **Volley log** in the `vl` packet: `ev` — the last volleys: cycle number, start by the board's clock (ms), kind
  (0 — real, 1 — control), own finds, whether the tables agreed. Both the participants and the leader (№10) keep it:
  a board off the router sends no packets, so the report takes the volley moments from the leader.
* **The wheel axis through the leader.** One second after a volley starts, №6 and №14 take the along-axis component
  of the wheel (20 Hz): one second before the volley start and one second after, 40 samples by their own clock. They
  attach the samples to their status in the last takt of the next volley, and the leader passes them to the server
  (packet `vp`, key `ax`). Without the router this is the only way the report sees the wheels at the moment of a
  volley.

The firmware is built (09.12.2026) but not flashed. Flashing goes over Wi‑Fi, on the experimenter's word: №6, №14, №10 and, so that
there is one firmware, the other boards.

## 4. The experiment

**A block** is one distance between the wheels. The wheels turn in opposite directions at weightlessness (73.2 rpm) all
the time, and the field is on in every step — both coils, 100 % (the rig's mode, the experimenter's decision of
09.12.2026). Before the block: a static baseline while rotating (2 min). Then eight steps of 3 minutes, two
conditions in ABBA BAAB order (C E E C E C C E or the other way round — by the block seed): C and E get the same
linear and the same quadratic drift of batteries and heat.

| condition | №6 and №14 count | role |
|---|---|---|
| C | at random moments (`p3=2`) | control for E |
| E | in weightlessness windows (`p3=1`) | experiment |

**The volley** runs in every step, over our own protocol, without the router (`gw 1`): the wheel boards in the volley
leave the router, and all their link to the server goes through the leader (№10). Before takt 1 there is the emission
takt (`ve 1`). The leader picks the kind of each cycle itself, at random (`vc 2`): real — primes from the windows,
control — composites from the same windows. Radio, current and frame size are the same for both kinds; only what was
found differs. This is the main control: whatever radio and power do at the moment of a volley is the same for both
kinds.

**The cycle in time** (10 boards in the volley, 3 ms slot):

| when | what | who hears whom |
|---|---|---|
| ~4.1 s (5 turns) | pumping: windows at the top of the wheel, counting primes; the radio is quiet | nobody |
| 0.1 s before the volley | the windows close | — |
| 0–12 ms | emission takt: the boards spread over channels 1, 6, 11 and send their finds at the same instant | nobody: all talk at once, 3–4 boards share a channel — frames collide |
| 12–42 ms | takt 1: each in its slot — its own finds | all the others and the leader |
| 42–72 ms | takt 2: the common table as the board has collected it | all — fill in what they missed |
| 72–102 ms | takt 3: the table checksum and the board's status | all — compare checksums; the leader takes the statuses |
| 102–182 ms | server window: the leader sends its report to the server and the mark for the next volley | — |

The leader sends its time mark (its own time and the moment of the next volley) at the start of the server window;
each board converts the volley moment into its own clock.

**Grounding** — the eight wheel agents without a sensor (№3, №5, №11, №12, №15–№17, №19) with the noise source.
The same in every step: windows by the clock once per turn (`p3=1`), finds go into the same common volley (real or
control, as the leader decides). There are 10 boards in the volley: first №6 and №14, then grounding. Agents in place
G also join grounding (with a sensor — windows at random moments, `p3=2`). `--no-noise` keeps the sensorless agents
stopped.

**The series:** distances 15, 30 and 45 cm in random order and again in reverse (ABC CBA) — 6 blocks of about 35 min
each. The field runs 24 min per block; the coil packs must be at least 7.4 V before a block (by estimate, one block per
charge). The wheels are moved only when stopped, with the motors off; the new distance goes into the "between the
wheels" window.

```
python tools/pair_run.py --plan --gaps 15,30,45     the series plan and its hash (once, before the first block)
python tools/pair_run.py --block 1                  block 1 in words and the checks — starts nothing
python tools/pair_run.py --block 1 --start          start block 1
python tools/pair_report.py                         the report
```

Without a recorded plan a block runs as a draft (`--gap 30`) — for a pilot; it does not count in the series.

## 5. What we compute

The plan is recorded and sealed with a hash before the first block (`data/pair/plan.json`); a block with a changed
script won't start.

1. **The witness.** |a| of №8 (and the phone) over 0.5 s after the volley start minus |a| over 1.5 s before it, µg. The
   volley moment comes from the leader's log. A volley with a knock (deviation above 8 MAD) is excluded; how many
   dropped out is shown per kind.
2. **Coupling of the wheels.** The along-axis component of №6 and №14 (20 Hz, through the leader) over 1 s after the
   volley start — the correlation coefficient through Fisher's arctanh. Over 1 s before the volley — the same, for
   comparison: the wheels stand on one frame, and there is coupling through the frame even without a volley.
3. **Comparison.** Mean response for real volleys minus control ones, and z. The main test is steps E; also by
   condition, by distance (whether distances differ — χ²) and by half of the series.
4. **The volley as a device.** Share of volleys with agreed tables (by the leader), share of volleys with the emission
   takt, whether the leader heard all participants in takts 1–3, how many boards were off the router.

**Decision rule:** significant — |z| ≥ 4 and the same sign in both halves of the series (|z| ≥ 2 in each); a hint —
|z| ≥ 3; otherwise zero. Distance matters only if the difference between distances is significant by the same rule.
Until the series is over, the report doesn't show which volley kind is which: "A" and "B" instead of "real" and
"control".

## 6. What this experiment cannot do

* **A collective effect of 12 agents per wheel.** Here there is one sensor per wheel.
* **Field in step with the volley.** The field is on all the time — that is the rig's mode; field timing is not tested.
* **Separate the frame.** The wheels stand on one frame, so we compare two kinds of volley, not "volley versus quiet".
* **Use the magnetometers as a detector.** №20 and №18 sit inside the coil tubes and see the coil field (1.2–1.3 mT):
  they watch the field, they don't look for an effect.

## 7. Safety

Before a block the program checks:

* the safety guard is on;
* the start-up ladder was passed today ([safety.md](safety.md)): without it the block won't start;
* the distance in the "between the wheels" window matches the block's plan;
* the coil packs are at least 7.4 V.

**Grounding.** By [safety.md](safety.md) there should be at least as much grounding at the start as there are counting
agents (here 2). The old rig has no still boards with a sensor, so grounding runs on the wheel agents without a
sensor, with the noise source (the experimenter's decision of 07.12.2026): there are eight of them, and they count from
the very start of both the ladder and the block. The ladder takes them the same way ([safety.md](safety.md), § 3); the
valve at its end takes them out of counting one by one — `--valve-min 8` keeps all of them. Without the new firmware
there is no noise source: neither the ladder nor a block will start (otherwise — agents in place G or the
experimenter's decision `--ground-min 0`).

This is not the grounding of [safety.md](safety.md): there still sensors see everything the wheels see except
weightlessness. Here the boards sit on the wheels themselves and take numbers from noise, not from a sensor. What they
share is that they count and hand their finds to the same volley.

**Without the router** a wheel board does not write to the server itself: the server takes its temperature, the
applied setting and the prime count from its status in the leader's report (once per volley, ~4 s). From these the
guard watches the temperature (limit 73 °C), and the program confirms the step setting, sees that the board is alive
and takes the totals. The coil pack current is measured by the coil agents — they stay on the router. The power-up
ladder still runs through the router (`gw 0`).

## 8. Checked

**On the simulators** (09.12.2026, a separate server, `tools/sim_agents.py --pair --mot --gens 4`): two wheels with an
ICM-42688 (№1 and №4), four boards without a sensor with the noise source as grounding, three static witnesses, the
leader is the motor agent №30. The block is a draft at 30 cm, eight steps of 0.5 min (C E E C E C C E), the field on in
every step.

* The composition assembled by itself: №1 and №4 count, grounding is the four noise boards, 6 boards in the volley.
  All six left the router; they received the step settings through the leader, and the program confirmed them from
  the leader's report.
* Without an injected effect — zero: witnesses z = −1.4…+1.7, the wheel pair z = −0.2. Tables agreed in 56 volleys
  out of 56; the volley moments come from the leader's log; the wheel axis arrived through the leader for 53 volleys
  out of 56.
* With an injected one (`--pair-effect 300`: witnesses +300 µg for 0.5 s and a common wheel signal of 10 mg for 1 s
  after real volleys) the report finds it: witnesses z = +5.9…+9.1, the wheel pair z = +12.7. The verdict is "a hint",
  not "significant": one block has no second half of the series, and the rule is meant to work this way.
* The emission takt was done in every volley; the leader heard all participants in takts 1–3 in every volley.
* The static guard rejected steps with the knocks from the simulator's schedule, and the program repeated them; a
  step spoiled twice doesn't go into the report.
* The ladder with noise grounding assembles and runs on the simulators (07.12.2026).

**On the boards — not yet:** the firmware hasn't been flashed. Not checked on the hardware: the noise source, the
ICM-42688 windows, the wheel axis through the leader, the emission takt on 10 boards (3–4 boards per channel).
