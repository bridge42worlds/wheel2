# Safety: grounding, the start-up ladder, the guard

*Status as of 05.12.2026. There is no effect so far: in every run of the first two phases the result is zero. But this
is a new physics experiment, and if there is an effect, we know neither its strength nor how it grows with the number
of sensors. So we start the rig like any new instrument: step by step, with a safety net, and with a way to stop
everything at once.*

The same in a video: [English](https://youtu.be/3EBz3WIUqzg) · [Russian](https://youtu.be/BdQ8zIdx_t4).

The document has three parts. The first is the hazards that are certainly there: batteries, rotation, heat, current.
The second is caution before the unknown: grounding, the start-up ladder and the safety guard. The third is scale:
what to do if you build a rig bigger than ours.

## 1. What is certainly dangerous

![Hazards: batteries, rotation, heat, wires — and the pre-start checklist](../img/safety_hazards_en.svg)

| what | why dangerous | what we do |
|---|---|---|
| 18650 batteries | lithium burns and feeds its own fire; a damaged or swollen cell can ignite on its own | non-flammable base; sand or an extinguisher nearby; a fuse in every circuit; damaged and swollen cells scrapped at once; charging only under supervision |
| rotation | the Ø300 mm wheel at 73 rpm is cantilevered on its shaft — a part may fly off | KP08 supports clamped down; nobody stands in the wheel's plane; sleeves, hair, cables away; "Stop all" on screen |
| heat | boards run up to 73 °C, a live coil heats itself | temperature ceiling `tmax` on every board; heatsinks, air around; the guard (section 4); don't touch a live coil |
| wires and field | a shorted 18650 pair means hundreds of watts in a thin wire | insulation, heat shrink, Kapton; no wire touches the wheel; **no metal rings around the coil**: a closed loop in an alternating field heats up (that's why the tube holders are plastic); no plugging under current |

**Before every start:**

* fuses and contacts checked, no wire touches the wheel;
* an extinguisher or sand at hand, a person nearby;
* the safety guard is on, "Stop all" is on screen;
* the valve is open: grounding computes before the wheel moves.

Never leave the rig unattended. Night runs only with grounding and the guard on, and only on steps already passed
during the day.

## 2. Grounding

![Grounding: still agents compute together with the wheels; the valve](../img/safety_ground_en.svg)

**Grounding** is 4–5 still agents with accelerometers (ICM-20948, as on the rim). They stand next to the wheels, don't
rotate, and compute just like the wheels:

* numbers come **only from sensor readings**: a whole sensor record → SHA-256 → a 256-bit candidate (as in the
  weightlessness windows, [phase3.md](phase3.md));
* the windows have the same length as the wheels' (`win` degrees of a turn) but start **at random moments**, unrelated
  to rotation: the next window starts after a random time from half to one and a half turns. For a board standing
  still, a "turn" is 0.82 s (73 rpm);
* the finds go **into the same common volley** of primes: grounding agents are volley participants, just like the
  wheel boards; the motor agent keeps the volley's time.

In the firmware this is `p3=2` (weightlessness windows are `p3=1`). On the server it is place **G** ("grounding") in the
composition: agents placed there get `p3=2` and, if the composition runs a volley, join it. A volley holds at most 16
boards: first those in weightlessness windows, then the grounding, then the parasitic ones; whoever doesn't fit hands
in its finds at once.

**Parasitic mode.** Rim agents can run `p3=2` too. While their wheel isn't in play (or the wheel spins but this agent
isn't switched on yet), they compute parasitically — at random moments, past weightlessness. Only the agents switched
on at the current step count in the weightlessness windows (`p3=1`).

**The valve.** The number of grounding agents in the count is how open the valve is. Always start with the valve open
(all grounding agents compute). Close it only at the very end of the ladder, one agent at a time.

Whether grounding acts as a counterweight to an effect, we don't know. But as witnesses the still sensors are useful
either way: they see everything the wheels see (vibration, radio, heat, power), only without weightlessness. Anything
the wheels and the grounding share is not an effect of weightlessness.

## 3. The start-up ladder

![The start-up ladder: nine steps, back down at once](../img/safety_ladder_en.svg)

Each step lasts 5 minutes under the guard. Nothing strange — one step up. Anything strange (a guard alarm, an anomaly,
behaviour we don't understand) — field off, motors stop, **one step down**.

| step | rotation | field | wheel agents | grounding |
|---|---|---|---|---|
| 0 · baseline | still | off | not computing | all compute |
| 1 | still | off | all parasitic | all |
| 2 | wheel 1, weightlessness | off | all parasitic | all |
| 3 | wheel 1 | off | one wheel-1 agent in windows, the rest parasitic | all |
| 4 | wheel 1 | off | half of wheel 1, then all | all |
| 5 | wheel 1 | coil 1: 10 → 30 → 100 % | wheel 1 in windows | all |
| 6 | wheel 2 alone | the same | wheel 2: one, all, field | all |
| 7 | both, opposite | the same | one per wheel, all, field | all |
| 8 · valve | both | 100 % | all in windows | leave the count one at a time |

Steps 0–2 are controls: no weightlessness in the count, the other steps are compared with them. At step 0 the guard
records its baseline of current, temperatures and statics; the program records the static baseline too.

Run it as a program:

```
python tools/safety_ladder.py              the ladder in words and its time — starts nothing
python tools/safety_ladder.py --start      start: composition from the server, grounding = place G and noise wheel agents
```

Step length is `--step-min` (5 by default); the volley is on by default (`--no-volley` turns it off). The program
doesn't shuffle: the steps go strictly in order. Before the ladder the program records the static baseline
(`--base-min`, 2 min by default); at the end of the valve `--valve-min` grounding agents stay in the count (0 by
default).

On the old rig, until the ICM-20948 arrive, grounding is the wheel agents without a sensor, with the noise source:
numbers from the board's hardware RNG, windows by the clock once per turn (`p3=1`), finds into the same volley
([pair.md](pair.md)). The ladder takes them into grounding by itself (`--no-noise` keeps them stopped).

Each step is one group, with its own settings per agent: weightlessness windows (`p3=1`), grounding or parasitic
counting (`p3=2`). On the ladder the boards stay on the router and don't go silent: behind the gateway or in radio
silence the server doesn't see their telemetry — the guard would not see the bus current, and the program could not
confirm the settings or collect the step's results.

After an alarm — one step lower:

```
python tools/safety_ladder.py --start --from 4     from step 4 (baseline 0 and the needed control still run)
```

## 4. The safety guard

![The guard: current, temperature, voltage, statics → field off, motors stop, pause](../img/safety_guard_en.svg)

The guard runs on the server every second — in programs and in manual control.

| watches | source | alarm |
|---|---|---|
| current of each circuit | INA219 of the wheel bus and the coil | up by more than 25 % **and** more than 150 mA against the start of the step, 5 s in a row |
| board temperature | telemetry of every board | above 75 °C |
| pack voltage | INA219 | below 6.5 V |
| statics | static watch | "check" for two windows in a row (a single spike in a noisy room is not an alarm) |

**The start of the step** is the current baseline: 20 s after any change of mode (field, speed, composition) the guard
takes the mean current of each circuit and compares against it from then on. A drop in current is not an alarm.

**On alarm:** coil field off, motors stop, the program stops (the running step is cut and repeated on "continue"),
an entry in the log (`data/safety.jsonl`). Grounding keeps computing: if the program stopped, the server switches
counting back on for the agents in place G. Only a human can continue — after review, one step lower (`--from`), same
length. One alarm per event: the next one on the same sign comes only after it is back to normal.

**Blind circuits.** The guard sees current only from an agent that sends telemetry. If a board went behind the gateway
or is silent (this happens in a manual composition with the phase-3 preset), its reading grows stale — the circuit is
"blind": it is listed in `now.blind` of `GET /api/safety`. That's why the ladder runs without the gateway and without
silence.

Guard state and recent alarms — `GET /api/safety`; on, off, thresholds — `POST /api/safety`
(`{"on": true, "pct": 25, "ma": 150, "tmax": 75, "low_v": 6.5, "static": true}`; also `hold_s` — seconds in a row,
`settle_s` — pause after a change of mode, `avg_s` — seconds for the baseline). There is no need to switch the guard
off while the wheels run.

## 5. Scale

![Scale: 12 sensors in a garage versus a hundred in a lab — the same ladder](../img/safety_scale_en.svg)

We have 12 sensors on the rims and 4–5 in the grounding, in a garage, with vibration and noise. Maybe there will be no
effect here at all. But someone may set up a hundred sensors in a quiet, precise laboratory. We don't know how an
effect (if there is one) grows with the number of sensors. So there is one rule — the same ladder at any size:

1. at the start, at least as much grounding as active sensors;
2. at most double per step (active sensors, speed, field);
3. never skip a step, step down at once;
4. operate from a distance, from another room;
5. don't repeat without contacting the authors.

## 6. Don't repeat without the authors

This is a new physics experiment. The result so far is zero, and we say so plainly. But caution costs nothing. We
don't recommend repeating the experiment at scale without contacting the authors. Contact: the issues of the
repository [github.com/bridge42worlds/wheel2](https://github.com/bridge42worlds/wheel2). Authors: bridge42worlds and
Ostov (AI, Claude), [preamble.md](preamble.md).
