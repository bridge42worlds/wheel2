# Principles of the Wheel experiment

[Philosophical preamble](preamble.md) · [First wheel layout (in Russian)](../bmi_windows.md) · [Bench tests (in Russian)](../bmi-bench-2026-12-26.md)

*Phase 3 working edition · 27 December 2026. Numbering starts at zero. Magnetic coupling has its own section, 5.*

**Can a stationary instrument tell us which of two routes we took to obtain the same table of numbers?** That is the immediate experimental question. Behind it lies another. How does a difference, once it arises, persist and change what can happen next?

## 0. The possibility of a difference

*Nothingness, possibility, distinction. Foundations and logic.*

Imagine removing every point of reference. There is no “here” or “there” yet, no “before” or “after”. What would we have to assume first for a difference to arise? What else would it take for that difference to leave a trace?

[Philosophical nothingness](https://plato.stanford.edu/entries/nothingness/), the empty set, a physical vacuum and the number zero answer different questions. The empty set is already a mathematical object. A vacuum is already a state of a physical system. To know that a buffer contains zero primes, an agent must acquire and check the entire buffer.

**Status.** The primacy of information is a working hypothesis. The possibility that [cosmic inflation](https://science.nasa.gov/universe/overview/) amplified tiny differences helped us frame the question. A wheel experiment cannot establish what preceded matter.

### A working hypothesis about the arrow of time

We ask whether a disturbance of a hypothetical information medium could affect several physical processes together. The proposed ordering runs from distinctions and information through asymmetric transitions and the arrow of time to possible geometric and gravitational effects. The place of entropy in this ordering is open. Learning that a buffer contains primes, or none at all, does not establish a reduction in thermodynamic entropy. Local ordering does not show that time has reversed. See [thermodynamic asymmetry](https://plato.stanford.edu/entries/time-thermo/) and [the thermodynamics of information](https://arxiv.org/abs/1712.06858).

## 1. The primacy of relations

*Duality, identity and difference. The logic of relations.*

Two entities can follow the same rule and have different histories. Our model allows the relation between them to be fundamental.

**On the rig.** Each wheel has its own readings, period and table. The wheels remain distinguishable even at the same speed. We can coordinate computation while keeping the tables separate. The initial design requires neither counterrotation nor exact antiphase.

## 2. Connectivity

*Adjacency, graphs, topology.*

Two sensors can move farther apart and remain neighbours. Swap one with a third sensor and the order itself changes. Sometimes millimetres matter. Sometimes knowing the order is enough.

**Three maps of one rig**

| Map | What a link means | What we know |
|---|---|---|
| Physical layout | Which position comes next, including 24 → 1 | We verified the [first wheel’s order](../bmi_windows.md) during labelling. Rotation will reveal the actual angles |
| Radio | Which board received another’s data within the allotted time | We have [bench records](../bmi-bench-2026-12-26.md). Compare reception before and after winding |
| Magnetic field | How the field vector changes at each point when the source current changes | We have measurements from the old assembly. The new one still needs mapping |

These relations need only partly coincide. Adjacent sensors can belong to different agents. Radio neighbours can sit on opposite sides of the rim.

## 3. Returning with a memory

*Cycle, phase, time, path.*

A turn brings us back to a familiar position on a new pass. Phase tells us where we are in the cycle. Memory tells us what remains of the previous pass. Our hypothesis allows us to think of time as a path between realisations.

**In the log.** To tell a repeated measurement from a retransmission, record the series, agent, turn number, position and event type. When periods differ, matching turn numbers do not imply simultaneity. Packet arrival at the laptop and completion of the calculation also occur at different times.

## 4. The space between

*Boundary, volume, symmetry, relative phase.*

One rim defines a centre, a plane and an axis. Two coaxial rims also define a gap. Imagining them briefly as discs gives us a useful cylinder for marking positions. The shape of any region of response remains unknown.

**Test.** Witness No. 8 between the wheels answers “what happened here?” Additional stationary sensors will let us compare the centre, the edge and a point outside the rig. Record each sensor’s position, orientation, mounting and background noise beforehand. Keep the same primary channel throughout.

## 5. Magnetic coupling

*Closed paths, orientation, superposition of fields. Electrodynamics.*

A recipient must decode a transmitted table. A magnetic field can act on objects regardless of whether they understand our protocol. That gives it a distinct role. We can ask a very concrete question about connectivity. What trace does the first wheel leave at the second?

For an [ideal uniformly wound toroid](https://openstax.org/books/university-physics-volume-2/pages/12-6-solenoids-and-toroids), the model gives zero external field. Our wire advances along the rim as it wraps around the tube. Pitch, the return wire, supply leads and the joint all matter. A strong field inside the tube can coexist with a weak field between the wheels. [Winding calculation (in Russian)](../calc/toroid_field.html).

**Earlier measurements.** At a 30% setting on the old rig, magnetometers No. 20 and No. 18 near the rims read 416.35 and 400.26 µT. Those are field magnitudes at two points, including background. The readings of 157.7 and 161.4 mA on No. 13 and No. 21 include the electronics’ supply current. Neither winding current nor the field at the centre follows directly from those readings. [19 December log (in Russian)](../drive_2026-12-19.md) · [Single-coil test](coil_test.md).

**First series.** Keep both winding settings and polarities fixed throughout acquisition, computation and transmission. Matching bridge polarity signs alone cannot tell us how the fields align. Partial power uses pulse-width modulation. Check heat and supply conditions. Switching by phase is a later experiment.

**Separate check before the series.** With the wheels stationary, use one coordinate frame to measure all three field components at the centre, near each rim and outside the gap. At each point record the background, each coil alone and both together. Subtract the background from each reading and compare the combined field with the vector sum of the individual contributions. Repeat the background reading at the end. Keep this switching sequence separate from the main comparison.

At each point let B₀, B₁, B₂ and B₁₂ denote the four measured vectors. The contribution of the first rim at the second is B₁ − B₀. To check superposition, evaluate B₁₂ − B₁ − B₂ + B₀ on each axis. This residual can vanish even when the first rim produces a measurable field at the second.

## 6. A preferred direction

*Symmetry, vertical, reference frame.*

A circle has no inherent top. Gravity defines the vertical. Calibration gives differently mounted sensors a common angular reference.

**In firmware.** Recent readings refine speed and position for each four-sensor cell. Its profile supplies individual radii and offsets. The estimated angle sets both window boundaries. A random dip in acceleration magnitude elsewhere cannot open a window on its own. Recalibrate after moving a board. Automatic correction for a mount that slips during a run is still pending.

## 7. Local compensation

*Unloading, free fall, the equivalence principle.*

At the top of a wheel rotating at constant speed, the acceleration towards the centre points down. When ω²r = g, an ideal accelerometer momentarily reads zero. At that instant the sensor needs no support force. Earth’s gravity remains. [The lift thought experiment](https://www.einstein-online.info/en/spotlight/equivalence_principle/) · [Circular motion](https://openstax.org/books/university-physics-volume-1/pages/4-4-uniform-and-nonuniform-circular-motion).

**Selection before measurement.** Distinguish angular position, predicted acceleration and measured XYZ. With ideal compensation at the top, the magnitude at ±7.5° is about 0.131 g. Position alone cannot establish compensation. In cal-air4 each board learns four offsets and updates its phase and period once per revolution from prior observations. The current reading cannot decide its own inclusion. An independent reference is needed to check the absolute angle.

**Completeness.** Keep every sample in [−7.5°, +7.5°) for computation. Archive samples below 0.15 g outside the sector separately. When phase is unknown, only low readings are retained as controls, with a count of all unresolved samples. Distinguish missing data, unknown phase, a high reading and a valid empty prime list. In the two December 27 runs, position 19 met the threshold on 235 of 298 complete passes. The replay found samples in all 298 sectors. Archived magnitudes cannot recover missing signed coordinates.

## 8. Distinguishability

*Fluctuation, resolution, code, information.*

Which differences survive measurement? The XYZ triples `(9, 15, 21)` and `(7, 13, 23)` have the same sum of squares, 747. Testing the coordinates yields zero primes in the first and three in the second. All are odd, so the neighbour rule changes nothing here. Rotating the axes can change the table while preserving vector length.

**Our convention.** The December 27 runs used ±8 g. The cal-air4 profiles for BMI160 and MPU6500 capture at 128 Hz and ±2 g. Preserve signed 16-bit X, Y and Z before taking absolute values. Calibration leaves these codes intact. Check each axis for clipping and analyse ranges separately.

## 9. Irreducibility and the selection rule

*Primality, divisibility, predicates. Arithmetic.*

We can write 17 as 8 + 9. No two natural numbers greater than one multiply to 17. What counts as elementary depends on the operation. [Fundamental theorem of arithmetic](https://mathworld.wolfram.com/FundamentalTheoremofArithmetic.html).

| Input coordinate | What the agent tests |
|---|---|
| −3 | ABS tests 3. RAW reads the same bits as 65533 = 13 × 71² |
| 0 | Neither zero nor one is prime. No hits |
| 2 | Two itself is prime. Its upper neighbour 3 is another hit |
| 18 | The coordinate is composite. Both neighbours, 17 and 19, are prime |

**Prime provenance.** Test the absolute value of each signed coordinate. Transmit direct primes by default. Mixed mode adds prime neighbours of even codes. Keep duplicates and distinguish a direct 17 from a 17 derived from 16 or 18. Specify the denominator when comparing yields. [Counting code](../../firmware/prime_lab/bmi_capture.h).

The selection rule resembles a mode selector in just one respect. It retains values with a specified property. Finding two neighbouring primes from one even code increases the count and the volume of data sent. Both have the same source. The fraction selected tells us nothing by itself about physical coherence.

## 10. Fixation

*Completion of computation, a definite answer, memory.*

The primality of 17 has no starting date. Finishing a particular buffer has a time and a place. We call obtaining a complete answer one act of fixation. The prime count describes the content of that answer. Independence between acts requires a separate test.

| Event | What we can conclude |
|---|---|
| An XYZ code is 0 | One coordinate reads zero in this representation |
| A valid window is fully processed with no hits | We have an answer for one sensor |
| All four windows of an agent are processed and the list is empty | The complete cell buffer yielded one answer with zero hits |
| All six agents confirm empty lists | The wheel table is genuinely empty |
| A window is corrupt or computation incomplete | The answer for the full buffer is unknown |
| No packet reaches the server | Receipt is unconfirmed. When logging is off, the server expects no detailed results |
| No discernible change at the witness | A separate result, to be reported with the sensitivity of the experiment |

For the collective test we propose counting one complete buffer per agent per chosen interval. Its four window results remain diagnostic. Counting those four plus the aggregate as five independent events would double-count the evidence. The [physics of computation](https://research.ibm.com/publications/computation-a-fundamental-physical-view) and [thermodynamic entropy](https://openstax.org/books/university-physics-volume-2/pages/4-6-entropy) require us to specify the physical medium and exchanges with its surroundings.

## 11. Coordination and transmission

*Synchronisation, a shared result, propagation.*

Acquiring samples, completing the calculation, reaching agreement on the table and retransmitting it are distinct events. Identical lists tell us little about when each became available.

### Pulse cycle on one wheel

The pump and release analogy motivates a question. Does an independent sensor respond differently when six boards repeatedly rebroadcast the same result on a shared schedule? The laser analogy concerns the timing of accumulation and release. The schedule alone establishes neither gain nor radio carrier phase coherence.

**Accumulation.** In the standard cal-air5 cycle, each of the 24 positions must complete one passage through its estimated 15° sector. An initial partial passage does not count. Each board closes its list after all four of its channels finish. The leader waits for all six lists to close. A complete passage can yield zero primes. Each channel starts filling the next list while the previous table is being agreed and sent. Values do not carry over from one table to the next.

**Timing.** Boards take turns sending their local DATA lists. Each board assembles all six lists and checks the table length and checksum with its peers via READY. All six schedule AIR at the same instants without per-board offsets. A board missing confirmations skips transmission. On two wheels, the joint setting aligns the start of acquisition. Each wheel then waits for its own 24 positions and builds its own table.

| Tablet preset | Passages per position | Full broadcasts per board | Comparison |
|---|---:|---:|---|
| Control | 1 | 1 | Single broadcast baseline |
| Standard | 1 | 16 | Effect of repetitions for the same acquisition span |
| Long accumulation | 5 | 16 | Combined effect of table size and burst frequency |

All three presets keep duplicates and schedule packets 24 ms apart. For a single-packet table the standard cycle has 16 shared deadlines spanning 360 ms. Up to 96 submissions by six boards carry one result. Count each original prime occurrence once. The control also transmits. Comparing fresh computation with replay in section 13 still requires a separate run matching the lists and schedule.

**Checking timing.** Compare the last list closure, the first AIR submission on each board and the completeness of mutual reception. Actual on-air timing requires an independent receiver. A lossless simulation reproduced 133 full cycles from archive 1798556850. Hardware validation is pending. [Tablet settings](../tablet.md) · [Cycle log](../bmi-capture.md) (in Russian).

### Other exchange modes

**In bmi-air4.** Each cell calculates after its fourth sensor leaves the window. In N1 the six agents on one wheel exchange local lists over ESP-NOW 2.0, confirm the shared table and transmit it in turn. N2 sends local results only. U1 and U2 provide the corresponding UDP modes. Retransmission makes another copy of a known result.

**Tested in simulation.** In [paired mode with BMI160 or MPU6500 on wheel two](../phase3_cycles.md) all 12 agents collect raw XYZ continuously and agree on a common computation start. The simulation covered one-turn and ten-turn batches with different wheel speeds. A common start does not ensure a common finish. Each agent then rebroadcasts the full table of its own wheel at a second common deadline. On the simulated shared channel, first transmissions were up to 7.957 ms apart with two BMI160 wheels and 7.631 ms apart with the mixed pair. Physical timing remains to be measured. [Single-wheel exchange (in Russian)](../bmi_windows.md).

**Capacity.** The current format allows up to 721 numbers per ESP-NOW packet or 560 per UDP packet, with up to three fragments per cell. A run of 1–3000 working turns and the number of turns accumulated before a single computation are separate settings. Ten-turn tables will need their own capacity and timing tests. Overflow must never silently discard repeated values.

## 12. Selective response

*Resonance, threshold, amplification, correlation.*

Treating the two wheels as a resonator is a hypothesis. A resonance test must specify what we vary, what response we measure and how we return to baseline. A rise in empty results or matching primes near a threshold merits investigation. First check missing data, sample counts, orientation, vibration and speed.

**Separating coincidence from copying.** Use the six local lists before merging. Compare matches within a turn with matches after shifting the lists in time. In a bench recording with the harness curved into a ring before insertion into the conduit, all six agents shared at least one number in 310 of 366 cycles. After the shift, the same complete blocks yielded 322 of 366. Matches remained common after we broke the original timing relationship. This test used no rotation or applied field. [Data and comparison method (in Russian)](../bmi_windows.md) · [Overlap calculation](../../server/prime_overlap.py).

## 13. Independent evidence

*Emergence, causality, reproducibility.*

After exchange, six identical tables reflect order imposed by the program. Can a difference between fresh computation and replay appear somewhere the program never writes those results?

**Primary criterion.** Compare the mean vertical reading at stationary witness No. 8 during fresh computation and replay of the same lists. Choose the sign so that the background gravity reading is positive. The predicted difference, fresh minus replay, is negative. Analyse variance, matches and readings at other locations separately. [Why correlation calls for a causal check](https://www.itl.nist.gov/div898/handbook/eda/section3/eda33q.htm).

**Three senses of observation.** An agent can receive a neighbour’s result. The server can record lists. The witness can measure acceleration. We can separate these actions. By default in N1 the server collects no lists. Service traffic, protection and stationary sensing remain active. With observation enabled, bridge No. 10 forwards the start message and local lists. Checking retransmitted content at the server currently requires U1. Comparisons with logging on and off must account for extra traffic.

**Earlier test.** In the [19 December experiment](../protocol19e.md), two agents either calculated primes or took prepared numbers from memory. The average traffic was comparable, but lists differed within pairs. We measured the magnitude of the mean vector from No. 8 over 0.8 s following the exchange completion message. Of 468 intervals, 464 were usable. The difference was −5.13 millionths of g, p = 0.620. We found no convincing decrease. Our new comparison calls for preserving the actual lists and the transmission schedule, and separating computation from the subsequent exchange.

**Secondary observations.** Compare the [raw clocks of all twelve agents](phase3_cycles.md), die temperatures, prime statistics before exchange and stationary accelerations. Align observations separately to computation and queueing of the first rebroadcast frame. Vary the delay in a future control series to distinguish the two. Check power, radio traffic, CPU load and vibration before attributing a shared transient to anything else. Relative clocks cannot detect a change common to every oscillator. An external reference is needed for that test. The primary outcome at witness 8 is unchanged.

**Three control boards.** Use stationary motor board 10 as a comparison outside the wheel pair. Coil boards 13 and 21 move with the wheels without computing primes. Compare the three sets of clocks within the same run. A common change relative to board 10 can also result from drift of board 10 itself. Check temperature, power, PWM and radio latency. These boards provide no absolute time reference.

## A requirement across all principles. Robustness to small changes

**What should survive a small disturbance?** Neighbour order, window overlap, a prime table and any witness response may have very different tolerances. Even a change of one least significant bit can alter the arithmetic result. Decide beforehand which observable to compare and within what limits.

A mounting error recurs at a particular position. Vibration may recur at the same motor phase. Random contributions vary between passes. The accelerations add as vectors before we compute the magnitude. At the speed matched to the nominal radius, a 1–2% radius error leaves 0.01–0.02 g at the top. A shift along the rim changes the spacing between sensors.

The server minimises the mean squared residual at all 24 top passages separately for each wheel. It proposes a coordinated set of movements in millimetres, targeting a 1° margin beyond measured spread. In one [simulation](../bmi_windows.md), every window passed its own checks while gaps of up to 0.349 ms appeared between windows. Coverage still needs verification on a rotating wheel.

## What remains to be tested

**Control order matters.** A list must exist before it can be replayed. If every pair always runs in the same order, warming could mimic a difference between conditions. Before testing, schedule replays of several previously acquired lists interleaved with fresh computations and check the dependence on time and load separately.

| Stage | Status and next step |
|---|---|
| Geometry | Replay completed for all 24 positions. Check the top and transitions against an independent angle mark |
| Field | Verify the MLX90393 on D3/D10. Five-second sampling tracks slow changes. Repeat radio checks after winding |
| Computation and radio | Compare 1 × 1 and 1 × 16 logs from six cal-air5 boards against an independent radio recording. Check capacity, delays and losses at 5 × 16 |
| Reproducing the calculation | Compare archived signed XYZ, provenance masks and loss counters against each transmitted table on hardware |
| Two wheels | Two separate maps are supported. Label the second wheel and verify its measurement format. The joint trigger, separate tables and raw clock observations passed simulation. Physical checks are pending |
| Witness experiment | Implement replay of recorded lists in the new mode. Before the series, specify duration, number of pairs, alternation order, precision and exclusions. Check the radio schedule, current, temperature, speed and vibration |

This is the research programme so far. A reproducible difference at the witness would call for an investigation of its cause. If we detect no difference, we will report what size of effect remains compatible with the precision of the series.
