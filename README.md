# wheel2 — Wheel-2 («Колесо-2»)

[English](#english) · [Русский](#русский)

## English

## Project status · December 2026

**31 December · Wheel 1 rewired.** All six boards, 24 BMI160 sensors and the magnetometer on board 28 responded on the bench. The [wiring map](docs/img/wheel1_map.svg) and 3D model now follow the new harness. Passage order and geometry still need to be checked in motion. The assembly plan reserves 5–7 January for wheel 2, including a full day for winding its coil. Joint tests are proposed for 9 January. [Schedule and checklist (RU, PDF)](https://github.com/bridge42worlds/wheel2/blob/main/docs/wheel-dec30-jan10.pdf)

**31 December · Tablet controls.** Each wheel has independent settings for rotation, coil polarity and duty cycle. Forward and reverse runs use separate calibration profiles. A read-only guide uses the rim magnetometer to compare stand orientations. These controls passed simulation and browser tests. A physical two-wheel run is still pending. [Operator guide (RU)](docs/tablet.md)

**27 December · Wheel 1.** Six XIAO ESP32-S3 boards read 24 BMI160 accelerometers. The first wheel is being assembled. [Wiring and calibration (RU)](docs/bmi_windows.md) · [Bench log (RU)](docs/bmi-bench-2026-12-26.md) · [Physical map](docs/img/wheel1_map.svg) · [Project audit (RU)](docs/audit-2026-12-27.md)

**Two-wheel simulation · 27 December.** Six agents per wheel shared and rebroadcast separate prime tables for 24 BMI160 and 24 MPU6500 sensors. All 12 agents confirmed all 6,100 groups. The slowest one-turn cycle took 764.1 ms out of 810.8 ms. The slowest ten-turn cycle took 2.556 s out of 8.108 s. A physical test is still pending. [Results and reproduction steps](docs/en/phase3_cycles.md)

[Explore the rig in 3D (RU)](docs/calc/phase3-rig.html) · [Preview](docs/img/phase3-inspector.jpg). Save the HTML file and open it in a browser. Click a part to inspect its wiring and specifications. The model runs offline and sends no commands to the rig.

With the harness in its sleeve, all 1800 timed windows were accepted in each one-minute run. All six boards completed the exchange on time in 74/74 cycles at rest and 57/74 during manual shaking. Both directions passed 240/240 cycles in a separate lossless simulation. Verification on the rotating wheel is pending.

The two December 19 runs yielded 464 usable intervals out of 468 cycles. The central accelerometer reading differed by −5.13 parts per million of g between fresh prime computation and replay (p = 0.620). No statistically significant decrease was detected. An accelerometer on a support alone cannot establish a change in gravity.

[Protocol and results in Russian](docs/protocol19e.md) · [Turn settings and bench tests](docs/en/phase3_cycles.md) · [Mounting plan in Russian](docs/phase3_mount.md)

The two-wheel protocol remains a Phase 3 goal. [Earlier agent 24 tests (RU)](docs/mpu24_results.md)


**An experimental rig that looks for information anomalies in the generation of prime numbers.**
Seeed XIAO ESP32-S3 boards ("agents") ride on two rotating wheels that face each other; each wheel's
rim is a tube wound with a coil, and six agents inside it run on their own battery bus. The agents
continuously search for primes in physical noise — the chip's hardware random generator, the Wi-Fi
radio channel (CSI), ADC noise on a floating pin, jitter of the internal RC oscillator, the rim
sensors — either each on its own (selfish) or cooperatively over ESP-NOW (group: cascade, relay, one
number for all). One wheel can generate while the other absorbs its primes and scatters them back into
the air. Static accelerometers (and a phone) stand between the wheels. The question is whether *how
and where* the numbers are born — selfish or group generation, emission and absorption, rotation, the
coil field — changes the statistics of the numbers or the readings of the static sensors.

Every mode is compared with control steps under a criterion named before the run (Student's t with
a Bonferroni correction over pre-registered metrics, randomised order, rest to a stable chip
temperature, temperature and work fraction as covariates). **No anomaly has been found so far**:
null programs are clean, and 511,000 primes in the run of 2026-10-07 are within chance.

**What is here**

| folder | contents |
|---|---|
| `firmware/prime_lab/` | agent firmware (Arduino, ESP32 core 3.3.7): noise sources, trial division + Miller–Rabin, group protocols, absorption, thermal regulator, watchdogs, OTA updates with rollback, static-sensor role, motor and coil role |
| `firmware/libraries/` | shared agent code, sensor drivers (ICM-42688-P, ADXL355, MLX90393) |
| `server/` | `monitor.py` — server on the Python 3 standard library (numpy for the static sensors): telemetry, commands, experiments (programs), statistics, motors and coils, web pages; `static/` — the pages |
| `phone/` | Android app that turns a phone into a static sensor (accelerometer ~500 Hz, magnetometer), runs as a foreground service |
| `tools/` | build and flashing, OTA, simulators, test runs, statistics of the prime stream, documentation |
| `docs/` | documentation in Russian with wiring diagrams; the English translation of every document — `docs/en/`, starting from the [overview](docs/en/how_it_works.md) and the [preamble](docs/en/preamble.md) |
| `registry/devices.csv` | board numbers and MACs |

The server's main screen is `http://<server>:8090/` ("Installation"): a large live diagram of the rig —
agents on both wheels with what each does and its temperature, flashes when primes are found, rim rpm
and direction, coil field and |B|, batteries, primes flowing to the absorbers — the static sensors with
live Gaussian/spectrum, the experiment (parameters of a run in nested loops → the list of runs) and the
run controls; everything detailed opens as windows on top (experiment, static sensors in depth, results
"what matters", console, live view, the animated model "how it works", the old panel). Documentation in HTML — `/docs/`, in English — `/docs/en/`.

**Quick start**

1. Copy `secrets.example/` to `secrets/` and put your Wi-Fi network into `secrets/wifi.ini`
   (`secrets/` is never committed; the OTA signing key is created there on the first build).
2. Build and flash the first time over USB: `tools/build.sh prime_lab COM5` (Git Bash; set the path to
   `arduino-cli` in `CLI=` at the top of the script; board `esp32:esp32:XIAO_ESP32S3`, ESP32 core
   3.3.7). Later updates go over Wi-Fi: `tools/build.sh prime_lab`, then `python tools/ota.py all`.
3. Start the server: `python server/monitor.py` (on Windows `tools/monitor.cmd`) and open
   `http://localhost:8090/`. Agents find the server by its UDP beacon (ports: 5005 telemetry,
   5006 beacon, 5007 commands, HTTP 8090).
4. No boards at hand? Simulated agents:
   `python server/monitor.py --http 8092 --udp 5016 --data data/test/gen --no-beacon` and
   `python tools/sim_gen.py 6 --port 5016`, then `http://localhost:8092/`.

**Wiring notes** ([docs/en/wiring.md](docs/en/wiring.md)). Leave pin D0 unconnected — it is the ADC noise
source. Rim sensors go on I²C (D4 SDA, D5 SCL). On a common 5 V bus put a Schottky diode (1N5819)
in series with +5 V of every board (stripe towards the board): the XIAO's 5V pin is tied to USB VBUS.
The coil is driven by a DRV8871 bridge from 5.1 V (below its 6.5 V rating, but our modules work; a DRV8833
is the in-spec spare); the wheel motors
by two DRV8871 from a 12 V supply.

**Network.** A dedicated 2.4 GHz router (GL.iNet GL-MT300N-V2 "Mango") on a fixed channel 6, WPA2 with
its own password; agents use 802.11b/g only with radio sleep off; the laptop server is on the LAN port by
cable, the WAN port is empty. A fallback network (`ssid2`) keeps a board reachable if the main one refuses it.

**[Preamble](docs/en/preamble.md)** · **[14 principles of the Wheel](docs/en/principles.md)**.
Can a stationary witness distinguish fresh computation from replay of the same table?
The principles connect the original question to the rig, magnetic field, controls and outstanding tests.

**Bill of materials** ([docs/en/spec.md](docs/en/spec.md); Russian original — [docs/spec.md](docs/spec.md)): every part with AliExpress links and prices —
about 277 KWD (≈ 900 USD) for the whole rig without tools.

Licence: MIT ([LICENSE](LICENSE)).

## Русский

## Состояние проекта · декабрь 2026

**31 декабря · новая шина первого колеса.** На стенде ответили все 6 плат, 24 BMI160 и магнитометр №28. Обновили [карту 24 мест](docs/img/wheel1_map.svg) и [3D-макет](docs/calc/phase3-rig.html). Проверка порядка и геометрии при вращении ещё предстоит. До вечера 4 января планируем закончить статику. С 5 по 7 января занимаемся только вторым колесом, включая полный день на намотку. Совместный опыт предложен на 9 января. [План и контрольный список, PDF](https://github.com/bridge42worlds/wheel2/blob/main/docs/wheel-dec30-jan10.pdf)

**31 декабря · пульт.** Для каждого колеса отдельно задаются вращение, полярность обмотки и уровень ШИМ поля. Прямой и обратный ход используют разные паспорта. По магнитометру на ободе можно вручную сравнить положения стойки. Новые функции проверены в эмуляции и браузере. Совместный опыт на двух физических колёсах ещё предстоит. [Инструкция](docs/tablet.md)

**27 декабря · первое колесо.** Шесть XIAO ESP32-S3, 24 акселерометра BMI160. Шина уложена в гофру. Идёт монтаж на обод. [Карта и калибровка](docs/bmi_windows.md) · [Результаты стенда](docs/bmi-bench-2026-12-26.md) · [Схема 24 мест](docs/img/wheel1_map.svg) · [Аудит проекта](docs/audit-2026-12-27.md)

**27 декабря · эмуляция двух колёс.** Первое колесо на 24 BMI160, второе на 24 MPU6500. Все 12 агентов подтвердили 6100 групп, каждое колесо переизлучало свою таблицу. Худшее время за один оборот составило 764,1 мс при бюджете 810,8 мс, за десять оборотов — 2,556 с при бюджете 8,108 с. Испытание на двух физических колёсах ещё предстоит. [Результаты и порядок проверки](docs/phase3_cycles.md)

[Интерактивная 3D-модель](docs/calc/phase3-rig.html) · [Пример карточки](docs/img/phase3-inspector.jpg). Сохраните HTML-файл и откройте его в браузере. Нажмите на деталь, чтобы увидеть схему и характеристики. Модель работает без сети и не отправляет команд на установку.

В двух минутных сериях приняты все 1800 окон в каждой. Полный обмен в срок между шестью платами прошёл в 74 из 74 циклов в покое и в 57 из 74 при ручной тряске. В отдельной эмуляции без потерь проверены оба направления по 240 оборотов. Реальное прохождение верхней точки и обмен при вращении ещё предстоит измерить.

В двух контрольных сериях 19 декабря из 468 циклов для основного сравнения пригодны 464 интервала. Средняя разность показаний центрального акселерометра между вычислением простых и передачей подготовленных чисел составила −5,13 миллионных долей g (p = 0,620). Статистически значимого снижения не обнаружено. Датчик измеряет ускорение опоры, сам по себе он не подтверждает изменение гравитации.

[Протокол и результаты](docs/protocol19e.md) · [Сбор по оборотам и проверка №24](docs/phase3_cycles.md) · [План монтажа](docs/phase3_mount.md)

Работа двух независимых таблиц на вращающейся установке остаётся целью третьей фазы. [Архив стенда №24](docs/mpu24_results.md)


Экспериментальная установка: платы Seeed XIAO ESP32-S3 («агенты») на двух вращающихся колёсах,
стоящих друг напротив друга; обод каждого — труба с обмоткой катушки, внутри — шесть агентов на шине
от своих аккумуляторов. Агенты непрерывно ищут простые числа в физическом шуме — аппаратном генераторе
чипа, радиоканале Wi-Fi (CSI), шуме АЦП, дрожании внутреннего генератора, датчиках обода — каждый сам
(эгоистичный) или группой по ESP-NOW (каскад, эстафета, одно число на всех). Одно колесо может
генерировать, а другое — поглощать его простые и рассеивать их обратно в эфир. Между колёсами —
неподвижные акселерометры и телефон. Вопрос опыта — влияет ли то, как и где рождаются числа
(эгоистично или группой, излучение и поглощение, вращение, поле катушек), на статистику самих чисел
или на показания неподвижных датчиков. Каждый режим сравнивается с контрольным шагом по заранее
названному критерию (Стьюдент с поправкой Бонферрони). Пока аномалий не найдено: нулевые программы
чисты, 511 тыс. простых в прогоне 07.10.2026 — в пределах случайного.

| папка | что внутри |
|---|---|
| `firmware/` | прошивки агентов (`prime_lab` — общая), библиотеки датчиков |
| `server/` | сервер `monitor.py`, эксперименты (программы), статика, моторы, катушки; `static/` — страницы |
| `phone/` | приложение Android: телефон — статический датчик, меряет службой |
| `tools/` | сборка, заливка, OTA, имитаторы, прогоны, документация, публикация |
| `docs/` | документация, схемы подключения (`docs/img/`), HTML (`docs/html/`) |
| `registry/devices.csv` | номера и MAC плат |

Плата: Seeed XIAO ESP32-S3 (`esp32:esp32:XIAO_ESP32S3`), ядро ESP32 3.3.7. Каждая прошивка несёт
номер коммита git и сообщает его при старте.

**Основной экран** — `http://<сервер>:8090/` («Установка», запуск — `tools/monitor.cmd`): оба колеса с
агентами — **схема установки вживую**: дело и температура каждого агента, вспышки найденных простых,
обороты и направление по датчику обода, поле и |B|, аккумуляторы, простые к поглотителям; статика с живыми
Гауссом и спектром, **эксперимент** (параметры опыта вложенными циклами → список опытов), лента опытов,
запуск; подробное — окнами поверх (эксперимент, статика подробно, результаты «что влияет», пульт,
наблюдение, живая схема «как работает», прежняя панель). Меню — «Установка» и «Документы» (`/docs/`).

Документация:

* [Философская преамбула](docs/preamble.md) — от вопроса о происхождении жизни к опыту с неподвижным свидетелем.
* [14 принципов «Колеса»](docs/principles.md) — три карты установки, магнитное поле, фиксация, проверка замысла и открытые задачи.
* [Как всё работает](docs/how_it_works.md) — установка целиком, агент, шум, групповой режим,
  поглощение, температура, основной экран, эксперимент и результаты, параметры, данные, прошивка, инструменты.
* [Режимы](docs/modes.md) · [Схемы подключения](docs/wiring.md) · [Датчики, телефон, моторы и
  катушки](docs/sensors.md) · [Статика: эталон и слежение](docs/static_watch.md) · [Эксперимент и
  программа](docs/program.md) · [Групповой режим](docs/group_protocol.md) · [Поглощение](docs/scatter.md) ·
  [Откуда берётся случайность](docs/randomness.md) · [Температура агентов](docs/thermal.md) ·
  [Спецификация и смета](docs/spec.md).
* По-английски — перевод каждого документа в `docs/en/`; в HTML — переключатель RU / EN на каждой странице
  (`/docs/en/`). Источник правды — русский: правите документ — поправьте и перевод.

Новая плата: подключить по USB — на основном экране «⋯ ещё → ⇪ прошивка» → «прошить по USB» (или
двойной щелчок по `tools/new_board.cmd`); прошивается по USB один раз, дальше — по Wi-Fi.

Секреты (`secrets/wifi.ini` — сеть, `secrets/ota.key` — ключ подписи прошивок) в git не попадают:
скопируйте `secrets.example/` в `secrets/` и впишите свою сеть; ключ создаётся сам при первой сборке
(`tools/gen_secrets.py`). Открытая копия обновляется `python tools/publish.py` — одним коммитом, с
проверкой на утечки (имя и пароль сети, ключ, адреса).

Лицензия — MIT ([LICENSE](LICENSE)).
