# Phase 3 · Turn settings and bench checks

## Two-wheel simulation · 27 December 2026

Wheel 1 uses 24 BMI160 sensors and wheel 2 uses 24 MPU6500 sensors. Each wheel has six ESP32-S3 agents. Both wheels collect raw XYZ continuously in 18° windows at ±8 g. Once both have enough complete turns, all 12 agents agree on a start time for computation. Each agent then rebroadcasts its own wheel’s table at a second shared deadline.

| Minimum turns | Groups confirmed by all 12 agents | Slowest cycle | Time available | Peak queue per agent |
|---|---:|---:|---:|---:|
| 1 | 5,808 | 764.1 ms | 810.8 ms | 3 of 32 turns |
| 10 | 292 | 2,556 ms | 8,108 ms | 12 of 32 turns |

The twelve runs used 74 and 72.5 rpm in both assignments, with 0.5% and 2% simulated packet loss. The model kept repeated MPU samples and the even codes observed on board 24 at ±8 g. The agents processed 422,352 windows. Another 220 arrived after the final cutoff and remained queued until reset. No complete window was lost. The shortest timing margin was 46.7 ms.

Run `python tools/test_bmi_dual.py --mixed --stress` for the mixed pair or `python tools/test_bmi_dual.py --stress` for two BMI160 wheels. The [full report in Russian](../phase3_cycles.md) separates I²C timing from radio simulation. The three firmware images compiled successfully. The second wheel still needs a physical map and calibration. Start the hardware check with ten-turn batches.

## Bench builds

**22 December 2026.** The new mpu24-net14 bench build uses two I²C tasks, with sensor order A–B–A–B. Compare it to the serial net12 build at 14–18 degrees. The timing model passed 960 windows per simulated run with parallel buses. The new builds have not been run on agent 24. The turns3-v3 build adds optional checks of both neighbours of even raw XYZ codes. Keep raw observations, derived candidates and prime hits separate. See [bench details](../mpu24_results.md) and [assembly order](../phase3_mount.md).

### Earlier builds

The two firmware targets serve different purposes. Both compile for XIAO ESP32-S3. Simulated data verified grouping and USB transfer. Loss-free throughput on hardware remains unmeasured.

| Build | Hardware | Scope |
|---|---|---|
| MPU24-v2 | Agent 24 with two or four MPU-6050 boards | Continuous USB throughput, no Wi-Fi or angular gating |
| turns3-v1 | One ICM-42688 per agent with PSRAM | Local turn grouping and raw acceleration checks |

## Agent 24

Start with GPIO5/6 for SDA/SCL. Add GPIO7/8 with power disconnected. Each bus uses addresses 0x68 and 0x69. Run `python tools/mpu24_run.py COMx 2 --counters` with the actual port, then repeat without `--counters` to capture raw XYZ. Repeat both tests with 4 in place of 2. Each run lasts one minute. Check the FIFO peak, polling gaps, I²C errors, overflow and frame indices in the run directory under logs. Each .xyz record contains three signed big-endian 16-bit values. The nominal targets of 6,000 and 12,000 values/s are estimates.

## Local angular windows

In /old#turns3 select a turns3-v1 agent. The defaults are 100 turns per experiment, one turn per computation, a full window of 21.6° centered at the top and 1,000 Hz. The last partial group is processed separately. Finishing the count does not stop the motors. Use the [Russian specification](../phase3_cycles.md) for build flags and diagnostics.

The proposed full experiment collects raw XYZ continuously, first with a one-turn threshold and then ten. Both wheels must reach the threshold. A faster wheel may contribute an extra complete turn. All 12 agents start computation together. Each six-agent group builds its own table and both groups begin transmission together. This protocol still requires implementation and tests on the rig.

## Windows monitor

Start with `tools\monitor.cmd`. Use `python tools/monitor_service.py restart` from the repository root for a supervised idle restart. A direct launch of server/monitor.py does not provide this function. Check physical conditions and live telemetry first. Confirm that /api/control includes rb, rr, wa and ohz under default. No board firmware is installed by restarting the server.
