// prime_lab — генератор простых чисел с управлением с сервера.
//
// Два режима (настройка mode):
//   каждый сам за себя — ядро 1 само берёт шум, собирает кандидата, отсеивает
//     делителями и проверяет Миллером — Рабином по первым nb базам;
//   сообща — агенты группы делают одно число на всех (group.h): кусочки шума
//     от каждого, мастер складывает и отсеивает, каждый проверяет своими базами,
//     нашедший свидетеля становится мастером, простое — эстафета по порядку.
//     Протокол — задача на ядре 0, ядро 1 считает по его заданиям.
// Ядро 0 (связь): Wi-Fi, поиск сервера по маяку "W2SRV <порт>" (UDP 5006),
// приём настроек строкой "CFG cid=.. src=.. bits=.. ..." на UDP 5007,
// подтверждение, телеметрия раз в секунду, пинг роутера для CSI, ESP-NOW группы,
// предел температуры кристалла (thermal.h).
//
// Роль S (статический акселерометр, static_role.h): та же прошивка, но агент
// только меряет и шлёт оси — счёта, группы, ESP-NOW и пинга нет. Роль S агент
// помнит в своей памяти (NVS) и стартует сразу с неё; смена S ↔ A/B — перезапуск.
//
// Счётчики в телеметрии накопительные с момента применения настроек (cid);
// темп сервер считает сам по разности пакетов — потеря пакета ничего не теряет.
// Пакет не длиннее 1460 байт (буфер NetworkUDP); статистика группы — отдельным
// пакетом "grp".

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <esp_wifi.h>
#include <Preferences.h>
#include <errno.h>
#include "esp_timer.h"
#include <agent_common.h>
#include "number_light.h"
#include "config.h"
#include "static_role.h"
#include "motor.h"
#include "entropy.h"
#include "primes.h"
#include "axis_candidates.h"
#include "thermal.h"
#include "group.h"
#ifdef BMI_MOTOR_BRIDGE
#include "wheel_bridge.h"
#endif
#include "jsonout.h"
#include "rim_sensors.h"
#ifdef BMI_CAL_AIR
#include "rim_mlx.h"
#endif
#include "p3_windows.h"
#include "volley.h"
#include "mbedtls/sha256.h"
#include "battery.h"
#include "prime_log.h"
#include "psram.h"
#include "ota.h"
#if __has_include("version.h")
#include "version.h"
#else
#define FW_VERSION "unversioned"
#define FW_SKETCH  "prime_lab"
#endif

#if defined(COIL_BMI) || defined(RIM_TACH)
#include "coil_bmi.h"
#undef FW_VERSION
#ifdef RIM_TACH
#define FW_VERSION "rim-tach1"
#else
#define FW_VERSION "coil-bmi1"
#endif
#endif
#ifdef BMI_MOTOR_BRIDGE
#undef FW_VERSION
#define FW_VERSION "bmi-bridge4"
#endif
#ifdef BMI160_PROBE
#undef FW_VERSION
#ifdef BMI_CAL
#if defined(STATIC_MPU_PAIR)
#define FW_VERSION "mpu-static2"
#elif defined(STATIC_ICM_PAIR)
#define FW_VERSION "icm-static2"
#elif defined(BMI_STATIC4)
#define FW_VERSION "bmi-static4"
#elif defined(MPU_DUAL) && defined(BMI_CAL_AIR)
#define FW_VERSION "mpu-cal-air5"
#elif defined(MPU_DUAL)
#define FW_VERSION "mpu-cal1"
#elif defined(BMI_BUS_DIAG)
#define FW_VERSION "bmi-bus1"
#elif defined(BMI_CAL_AIR)
#define FW_VERSION "bmi-cal-air5"
#elif defined(BMI_CAL_FAST)
#define FW_VERSION "bmi-cal3"
#else
#define FW_VERSION "bmi-cal2"
#endif
#elif defined(BMI25_TEST)
#ifdef BMI_WINDOWS
#ifdef BMI_RADIO
#ifdef BMI_DUAL
#ifdef MPU_DUAL
#define FW_VERSION "mpu-dual2"
#else
#define FW_VERSION "bmi-dual2"
#endif
#elif defined(BMI_SIM)
#define FW_VERSION "bmi-sim12"
#else
#define FW_VERSION "bmi-air4"
#endif
#else
#define FW_VERSION "bmi-win2"
#endif
#elif defined(BMI25_FOUR)
#define FW_VERSION "bmi25-four1"
#elif defined(BMI25_CADENCE)
#define FW_VERSION "bmi25-test2"
#else
#define FW_VERSION "bmi25-test1"
#endif
#else
#define FW_VERSION "bmi25-probe1"
#endif
#endif
#ifdef WHEEL_BATCH_HZ
#undef FW_VERSION
#define WHEEL_STR_1(x) #x
#define WHEEL_STR(x) WHEEL_STR_1(x)
#if WHEEL_BATCH_HZ == 1000
#define FW_VERSION "batch19-1000e"
#else
#define FW_VERSION "batch19-" WHEEL_STR(WHEEL_BATCH_HZ) "e"
#endif
#endif

#ifdef WHEEL_TURNS
#include "turns.h"
#undef FW_VERSION
#define FW_VERSION "turns3-v3"
#endif
#ifdef MPU_BOOT_TEST
#undef FW_VERSION
#if defined(MPU_TUNE18)
#ifdef MPU_FAST_CLOCK
#define FW_VERSION "mpu24-net21"
#elif defined(MPU_TEMP24)
#define FW_VERSION "mpu24-net20"
#else
#define FW_VERSION "mpu24-net19"
#endif
#elif defined(MPU_PARALLEL24)
#define FW_VERSION "mpu24-net14"
#elif defined(MPU_OVERLAP24)
#define FW_VERSION "mpu24-net12"
#elif defined(MPU_TIGHT24)
#define FW_VERSION "mpu24-net11"
#elif defined(MPU_SIM24)
#define FW_VERSION "mpu24-net10"
#elif defined(MPU_BURST)
#define FW_VERSION "mpu24-net9"
#elif defined(MPU_GUARD)
#define FW_VERSION "mpu24-net8"
#elif defined(MPU_SIM16)
#define FW_VERSION "mpu24-net7"
#elif defined(MPU_RAW_PROBE)
#define FW_VERSION "mpu24-net6"
#elif defined(MPU_BIT_AUDIT)
#define FW_VERSION "mpu24-net5"
#else
#define FW_VERSION "mpu24-net4"
#endif
#endif

const uint16_t BEACON_PORT = 5006;
const uint16_t CMD_PORT    = 5007;
const int      HIST_N      = 28;    // время поиска простого: корзины [2^k, 2^(k+1)) мкс

struct GenStats {
  GenConfig    cfg;
  PrimeStats   p;
  EntropyStats e;
  int64_t  t_apply_us = 0;          // когда применены настройки
  uint64_t tp_n = 0, tp_sum_us = 0; // найдено простых и суммарное время поиска
  uint32_t tp_min_us = 0, tp_max_us = 0;
  uint32_t tp_hist[HIST_N] = {};
  uint64_t stall = 0;               // ожиданий энтропии, прерванных новыми настройками
  uint64_t jobs = 0;                // заданий группы выполнено
  uint64_t cwait = 0, pwait = 0;    // два ядра: ядро счёта ждало кандидата / ядро связи ждало места в очереди
  char     last_hex[68] = "";       // последнее простое (для длины до 256 бит)
};

static GenStats          s_st;       // пишет только ядро 1
static GenStats          g_pub;      // снимок для ядра 0, под замком
static GenConfig         g_new;      // новые настройки от ядра 0, под замком
static volatile bool     g_pending = false;
static portMUX_TYPE      g_mux = portMUX_INITIALIZER_UNLOCKED;
static volatile bool     g_sig_done = false;
#ifdef BMI_SIM
static uint32_t g_number_epoch=0;  // zero stops the marking cycle
#endif
static volatile int      g_selftest = -1;   // -1 не было, 0 ошибка, 1 норма
static volatile uint32_t g_udp_fail = 0;    // пакетов телеметрии, которые стек не отправил
static volatile int      g_udp_err = 0;     // errno последней неудачной отправки (12 ENOMEM — нет буферов передачи)
static volatile uint32_t g_udp_ok = 0;      // отправленных — сторожу Wi-Fi
static volatile uint32_t g_cmd_rx = 0, g_cmd_rej = 0;   // команд принято / отброшено (не с адреса сервера)
static volatile uint32_t g_ident_until = 0;             // «найти плату»: до этого момента (мс) светодиод мигает 5 раз в секунду
// Шаг на агенте (настройка dur): счёт с новой настройкой начался в s_step_t0; через dur секунд агент сам
// останавливает счёт (run 0 — счётчики замирают, как по команде), возвращает радио и телеметрию и сдаёт итоги:
// в tel "done" = номер законченного шага. Радио на шаге (ro 1): если эфир шагу не нужен — каждый сам, без сета B,
// шум не из эфира, — Wi-Fi выключается на всё время шага (ни кадра от платы; команды в это время не слышны,
// шаг кончится сам). ГСЧ чипа без радио слабее: в него не подмешивается шум приёмника.
static uint32_t          s_step_cid = 0;      // шаг с какой настройкой идёт (0 — никакого)
static uint32_t          s_step_t0 = 0;       // когда начался, мс
static uint32_t          s_done_cid = 0;      // последний шаг, законченный самим агентом
static volatile bool     s_radio_off = false; // Wi-Fi выключен на время шага
static uint32_t          s_radio_t0 = 0;      // когда выключен, мс
static uint32_t          s_radio_off_s = 0;   // сколько секунд радио было выключено на последнем шаге
// Через посредника (настройка gw): агент обода, поймав время ведущего, уходит с роутера — в эфире только ESP-NOW.
static volatile bool     s_gw_off = false;    // сейчас без роутера
static uint32_t          s_gw_t0 = 0;         // когда ушёл, мс
static uint32_t          s_gw_n = 0;          // сколько раз уходил
static uint32_t          s_gw_s = 0;          // сколько секунд был без роутера в последний раз
static uint8_t           s_gw_why = 0;        // почему вернулся: 1 — метки ведущего пропали, 2 — настройка, 3 — прошивка/шаг без радио
static uint8_t           s_gw_ch = 0;         // канал, на котором остался (канал роутера)
static uint32_t          g_last_try = 0;      // когда последний раз пробовали переподключить Wi-Fi
// Запасная сеть (ssid2 в secrets/wifi.ini): основная не пускает 40 с — плата уходит на запасную и остаётся на
// связи (опечатка в пароле новой сети не отрезает плату — её не надо перешивать по USB). На запасной через 2 мин,
// потом раз в 10 мин, когда стоит, пробует основную. В телеметрии "net": 0 — основная, 1 — запасная.
static uint8_t           g_net = 0;
static uint32_t          g_net_down = 0;      // с какого момента нет связи (мс); 0 — связь есть
static uint32_t          g_net_try = 0;       // когда последний раз пробовали вернуться на основную
static uint32_t          g_bcn_n = 0, g_bcn_t = 0;      // маяков сервера принято, когда последний (мс)
static uint32_t          g_bcn_rst = 0;                 // переподключений из-за тишины маяка
static volatile uint32_t g_pending_t = 0;   // когда ядру 1 отданы новые настройки (мс): в телеметрии — сколько не принимает
static volatile uint32_t g_wifi_rst = 0;    // переподключений сторожем: связь «есть», а пакеты не уходят
static volatile uint32_t g_wifi_disc = 0;   // разрывов связи с роутером
static volatile int      g_wifi_reason = 0; // причина последнего разрыва (код IEEE 802.11)
// Перезапуск сторожем радио (radio_watchdog): причина переживает перезапуск в памяти RTC.
RTC_NOINIT_ATTR static uint32_t g_rbt_magic, g_rbt_why, g_rbt_n;
static const uint32_t RBT_MAGIC = 0x52425431;
enum { RBT_NONE = 0, RBT_RADIO = 1, RBT_WIFI = 2, RBT_ZOMBIE = 3, RBT_HEAP = 4 };   // радио не передаёт / Wi-Fi нет долго / «зомби» не лечится / мало памяти
// Самоочистка памяти (07.10.2026: у №5 и №3 свободная память за часы работы и «зомби» сползала с 61 до
// 54 КБ, в худший момент 2,5 КБ — прошивка по Wi-Fi не могла даже начаться). Перезапуск — только когда
// агент стоит (run 0, между шагами), память ниже порога и прошло больше минуты с запуска.
// С PSRAM (28.10.2026) свободной внутренней ~100 КБ и больше; ниже 48 КБ — уже не прошиться по Wi-Fi: чистимся
// после опыта, когда журнал простых отправлен. Без PSRAM — прежние 30 КБ (иначе агент с датчиками ходил бы по кругу).
static const uint32_t HEAP_RESTART_BELOW = 30000, HEAP_RESTART_BELOW_PSRAM = 48000;
static uint32_t          g_boot_why = RBT_NONE;      // почему перезапустились в этот раз (сторож)
static int               g_boot_rst = 0;             // причина сброса чипа (esp_reset_reason)
static IPAddress         g_srv_ip;
static uint16_t          g_srv_port = 0;
// Откуда приходили маяки за последние секунды: сервер с несколькими адресами (Wi-Fi + виртуальный
// адаптер) шлёт маяк с каждого, а команды — с одного; команды принимаем от любого недавнего.
struct SrvSeen { IPAddress ip; uint32_t t; };
static SrvSeen           g_srv_seen[4];

static void srv_note(IPAddress ip, uint32_t now) {
  int k = 0;
  for (int i = 0; i < 4; ++i) {
    if (g_srv_seen[i].ip == ip) { k = i; break; }
    if (g_srv_seen[i].t < g_srv_seen[k].t) k = i;   // самый старый — на замену
  }
  g_srv_seen[k].ip = ip;
  g_srv_seen[k].t = now;
}

static bool srv_known(IPAddress ip, uint32_t now) {
  if (ip == g_srv_ip) return true;
  for (int i = 0; i < 4; ++i)
    if (g_srv_seen[i].t && g_srv_seen[i].ip == ip && now - g_srv_seen[i].t < 10000) return true;
  return false;
}
static uint8_t           g_boot_role = ROLE_A;   // роль, с которой агент стартовал (из NVS)

static uint8_t tl_now();   // уровень телеметрии сейчас (молчание кончается само) — ниже

// Роль S хранится в памяти платы: после перезапуска агент сразу меряет, даже без сервера.
static uint8_t nvs_role() {
  Preferences p;
  uint8_t r = ROLE_A;
  if (p.begin("agent", true)) {
    r = p.getUChar("role", ROLE_A);
    p.end();
  }
  return r <= ROLE_M ? r : ROLE_A;
}

// Роли без счёта: статический акселерометр (S) и агент моторов (M) — свой короткий tel, с другой ролью — перезапуск.
static bool fixed_role(uint8_t r) { return r == ROLE_S || r == ROLE_M; }

static void nvs_set_role(uint8_t r) {
  Preferences p;
  if (p.begin("agent", false)) {
    p.putUChar("role", r);
    p.end();
  }
}

// ---------- ядро 1: счёт ----------
static uint32_t s_last_pub = 0;

// Два ядра (настройка dc, режим «каждый сам»): ядро связи в свободное от связи время
// набирает шум и отсеивает кандидатов делителями (задача prod_task, низший приоритет —
// связь её вытесняет), ядро счёта только проверяет Миллером — Рабином. Шум берёт одно
// ядро: пауза между словами генератора считается по тактам своего ядра, два ядра её
// собьют (randomness.md); аппаратный умножитель тоже один. Кандидаты идут через очередь,
// счётчики производителя сливаются в телеметрию при публикации.
struct Cand { uint32_t epoch; uint8_t b[256]; };
static QueueHandle_t     g_candq = nullptr;
static GenConfig         g_prod_cfg;                 // настройка для производителя (под g_mux)
static volatile uint32_t g_prod_gen = 0;             // растёт при каждой новой настройке
static volatile uint32_t g_epoch = 0;                // растёт при каждом сбросе счёта
static volatile bool     g_prod_idle = true;         // производитель стоит — шум не трогает
static volatile bool     g_prod_abort = false;       // производителю: бросить текущий кандидат
static volatile bool     g_prod_pause = false;       // производителю: стоять (таблица делителей перестраивается)
static PrimeStats        s_pp;                       // счётчики производителя: его рабочая копия…
static EntropyStats      s_pe;
static uint64_t          s_pwait = 0;
static PrimeStats        s_pp_pub;                   // …и опубликованная (под g_mux)
static EntropyStats      s_pe_pub;
static uint64_t          s_pwait_pub = 0;
static uint32_t          s_prod_last_pub = 0;
volatile int16_t         g_ns_override = -1;         // источник шума по команде NS (config.h, noise_mask)
// ---------- ядро 0: второй проверяльщик (07.11, tc) ----------
// Кандидаты из той же очереди проверяет и ядро связи: ядро счёта было узким местом (производитель ждал его
// ~1,2 млн раз за опыт). Счётчики свои, публикуются под g_mux, как у производителя; промежутки между простыми
// (tp_*) второй проверяльщик не ведёт — чередование двух ядер их обессмыслило бы. Только «каждый сам», два ядра,
// без журнала простых, рассеяния и проверки счёта: там буферы и очереди ждут одного ядра.
static PrimeStats        s_w2, s_w2_pub;
static uint32_t          s_w2_epoch = 0;
static volatile bool     s_w2_busy = false;

static bool w2_on(const GenConfig& c) {
  // только своя 64/32-битная проверка (mr64): путь через mbedtls (128+ бит) на двух ядрах падает (07.11: 256 бит — перезапуск)
  return c.run && c.dc && c.tc && c.bits <= 64 && c.role == ROLE_A && c.mode == MODE_SOLO && !c.nbg && !c.pl && !c.ss && !c.det;
}

static void w2_task(void*) {
  static char hex[68];
  uint32_t last_pub = 0, last_yield = millis();
  for (;;) {
    GenConfig c;
    portENTER_CRITICAL(&g_mux);
    c = g_prod_cfg;
    portEXIT_CRITICAL(&g_mux);
    if (s_w2_epoch != g_epoch) {                      // новая настройка: свои счётчики с нуля
      s_w2 = PrimeStats();
      s_w2_epoch = g_epoch;
    }
    if (!w2_on(c) || g_prod_pause || thermal::state() == thermal::PAUSED) {
      s_w2_busy = false;
      vTaskDelay(pdMS_TO_TICKS(20));
      continue;
    }
    Cand it;
    if (xQueueReceive(g_candq, &it, pdMS_TO_TICKS(20)) != pdTRUE) continue;
    if (it.epoch != g_epoch) continue;
    s_w2_busy = true;
    const int64_t w0 = esp_timer_get_time();
    test_sieved(it.b, c, s_w2, c.bits <= 256 ? hex : nullptr, sizeof hex, nullptr);
    const uint32_t now = millis();
    if (now - last_pub >= 100) {
      last_pub = now;
      portENTER_CRITICAL(&g_mux);
      s_w2_pub = s_w2;
      portEXIT_CRITICAL(&g_mux);
    }
    if (thermal::work() < 1.0f) {                     // предел температуры: та же доля работы, что у ядра счёта
      const uint32_t busy = (uint32_t)(esp_timer_get_time() - w0);
      vTaskDelay(pdMS_TO_TICKS(1 + busy * (1.0f - thermal::work()) / (thermal::work() * 1000.0f)));
    }
    if (now - last_yield >= 100) {                    // связи и производителю — их время
      vTaskDelay(1);
      last_yield = now;
    }
  }
}

static void add_prime_stats(PrimeStats& d, const PrimeStats& s) {
  d.cand += s.cand; d.td_rej += s.td_rej; d.mr_in += s.mr_in; d.primes += s.primes; d.fp += s.fp; d.dis += s.dis; d.err += s.err;
  for (int i = 0; i < MAX_BASES; ++i) { d.bt[i] += s.bt[i]; d.br[i] += s.br[i]; d.bcyc[i] += s.bcyc[i]; }
  d.td_cyc += s.td_cyc; d.mr_cyc += s.mr_cyc;
  d.qn += s.qn; d.qo += s.qo; d.qp += s.qp; d.qs += s.qs;
}

static void prod_pub(bool force) {
  const uint32_t now = millis();
  if (!force && now - s_prod_last_pub < 10) return;
  s_prod_last_pub = now;
  portENTER_CRITICAL(&g_mux);
  s_pp_pub = s_pp;
  s_pe_pub = s_pe;
  s_pwait_pub = s_pwait;
  portEXIT_CRITICAL(&g_mux);
}

static void prod_tick() { prod_pub(false); }

// Шум набирает ядро связи (производитель): «каждый сам» с двумя ядрами — кандидатов,
// эстафета и каскад с двумя ядрами — кусочки для группы. Иначе шум берёт ядро счёта.
static bool noise_on_core0(const GenConfig& c) {
  return c.run && c.dc && c.role == ROLE_A && (c.mode == MODE_SOLO || (c.mode == MODE_GROUP && c.gv));
}

static void publish(bool force) {
  uint32_t now = millis();
  if (!force && now - s_last_pub < 100) return;
  s_last_pub = now;
  portENTER_CRITICAL(&g_mux);
  g_pub = s_st;
  if (s_st.cfg.dc) {                                 // два ядра: прибавить сделанное производителем
    g_pub.p.cand += s_pp_pub.cand;
    g_pub.p.td_rej += s_pp_pub.td_rej;
    g_pub.p.td_cyc += s_pp_pub.td_cyc;
    for (int i = 0; i < SI_N; ++i) {
      SourceStats& d = g_pub.e.s[i];
      const SourceStats& s = s_pe_pub.s[i];
      d.units += s.units;
      d.bits += s.bits;
      d.us += s.us;
      d.ones += s.ones;
      d.total += s.total;
      d.same += s.same;
      d.pairs += s.pairs;
    }
    g_pub.e.sha_blocks += s_pe_pub.sha_blocks;
    g_pub.pwait += s_pwait_pub;
    add_prime_stats(g_pub.p, s_w2_pub);              // второй проверяльщик (tc)
  }
  portEXIT_CRITICAL(&g_mux);
}

static void publish_tick() { publish(false); }

static void take_pending() {
  GenConfig c;
  portENTER_CRITICAL(&g_mux);
  c = g_new;
  g_pending = false;
  portEXIT_CRITICAL(&g_mux);
  if (keep_stats(c, s_st.cfg) && s_st.t_apply_us) {   // предел температуры или остановка: счёт не обнулять
    s_st.cfg = c;
    portENTER_CRITICAL(&g_mux);
    g_prod_cfg = c;                                    // производителю — та же настройка (run мог смениться)
    ++g_prod_gen;
    portEXIT_CRITICAL(&g_mux);
    publish(true);
    return;
  }
  const bool was_dc = noise_on_core0(s_st.cfg) && s_st.t_apply_us;
  g_ns_override = -1;                                  // новая настройка — источник снова из неё
  s_st = GenStats();
  s_st.cfg = c;
  s_st.t_apply_us = esp_timer_get_time();
  // Производителя — на паузу, пока перестраивается таблица делителей: иначе он отсеивал бы по
  // полуперестроенной таблице (пропуск делимого поймает МР, но ложный отсев — нет).
  g_prod_pause = true;
  g_prod_abort = true;                                 // производитель бросает кандидата и встаёт
  for (int i = 0; was_dc && i < 400 && !g_prod_idle; ++i) vTaskDelay(pdMS_TO_TICKS(5));
  primes_configure(c);
  portENTER_CRITICAL(&g_mux);
  g_prod_cfg = c;
  ++g_prod_gen;
  ++g_epoch;
  s_pp_pub = PrimeStats();                             // его прошлые счётчики в новую настройку не попадают:
  s_pe_pub = EntropyStats();                           // иначе один пакет телеметрии выходил с кандидатами
  s_pwait_pub = 0;                                     // прошлого прогона и нулём простых
  s_w2_pub = PrimeStats();                             // второй проверяльщик: свои обнулит сам по эпохе
  portEXIT_CRITICAL(&g_mux);
  if (!noise_on_core0(c)) entropy_reset();             // шум берёт это ядро; иначе его сбросит производитель, увидев новую эпоху
  g_prod_pause = false;
  publish(true);
}

// Сам рассеивает (ss): шум на рассеяние набирает тот, кто набирает шум счёта — по блоку, когда задача
// группы просит. Счётчики источников — свои (st), чтобы шум рассеяния не мешался со статистикой счёта.
static void ss_feed(const GenConfig& c, EntropyStats& st, volatile bool* abort, void (*tick)()) {
  static uint8_t nb[256];
  uint32_t gs = 0;
  const int n = group::ss_want(&gs);
  if (n <= 0 || n > (int)sizeof nb || gs != c.cid) return;
  if (entropy_fill(nb, n, noise_mask(c), st, abort, tick)) group::ss_put(nb, n, gs);
}

// ---------- ядро 0: производитель кандидатов (два ядра) ----------
static void prod_task(void*) {
  static uint8_t buf[640];                             // кандидат (до 256 байт) или набор кусочков группы (до 600)
  GenConfig c;
  uint32_t gen = 0, epoch = 0, last_yield = millis();
  for (;;) {
    if (g_prod_pause) {                                // новая настройка применяется: стоять
      g_prod_idle = true;
      vTaskDelay(pdMS_TO_TICKS(5));
      continue;
    }
    portENTER_CRITICAL(&g_mux);
    if (g_prod_gen != gen) {
      c = g_prod_cfg;
      gen = g_prod_gen;
    }
    const uint32_t e = g_epoch;
    portEXIT_CRITICAL(&g_mux);
    if (e != epoch) {                                  // счёт начат заново
      epoch = e;
      s_pp = PrimeStats();
      s_pe = EntropyStats();
      s_pwait = 0;
      prod_pub(true);
      g_prod_abort = false;
      if (noise_on_core0(c)) entropy_reset();          // шум теперь берёт это ядро
    }
    if (!noise_on_core0(c)) {
      g_prod_idle = true;
      vTaskDelay(pdMS_TO_TICKS(50));
      continue;
    }
    g_prod_idle = false;
    if (c.ss) {                                        // своё рассеяние: шум берёт это ядро — и на него
      static EntropyStats se;
      ss_feed(c, se, &g_prod_abort, prod_tick);
    }
    // Долг тепла — только за счёт (шум, отсев): ожидание места в очереди в него не входит,
    // иначе после затора производитель спал бы лишнее и темп колебался.
    if (c.mode == MODE_GROUP) {                        // эстафета, каскад: наборы кусочков шума для группы
      uint32_t gs = 0;
      const int n = group::prod_len(&gs);
      if (n <= 0 || n > (int)sizeof buf) {             // группа ещё не настроилась
        vTaskDelay(pdMS_TO_TICKS(2));
        continue;
      }
      const int64_t w0 = esp_timer_get_time();
      if (!entropy_fill(buf, n, noise_mask(c), s_pe, &g_prod_abort, prod_tick)) {
        vTaskDelay(1);
        continue;
      }
      const uint32_t busy = (uint32_t)(esp_timer_get_time() - w0);
      if (!group::prod_put(buf, n, gs, &g_prod_abort)) ++s_pwait;   // набор не взяли: настройка сменилась
      thermal::pace(busy, &g_prod_abort);
      prod_pub(false);
      if (millis() - last_yield >= 50) {
        vTaskDelay(1);
        last_yield = millis();
      }
      continue;
    }
    const int64_t w0 = esp_timer_get_time();
    if (!entropy_fill(buf, c.bits / 8, noise_mask(c), s_pe, &g_prod_abort, prod_tick)) {
      vTaskDelay(1);
      continue;
    }
    const bool keep = sieve_candidate(buf, c, s_pp);
    const uint32_t busy = (uint32_t)(esp_timer_get_time() - w0);
    if (keep) {
      Cand it;
      it.epoch = epoch;
      memcpy(it.b, buf, c.bits / 8);
      if (xQueueSend(g_candq, &it, 0) != pdTRUE) {     // очередь полна: ядро счёта не успевает
        ++s_pwait;
        while (!g_prod_abort && xQueueSend(g_candq, &it, pdMS_TO_TICKS(20)) != pdTRUE) {}
      }
    }
    thermal::pace(busy, &g_prod_abort);                // предел температуры — для обоих ядер
    prod_pub(false);
    if (millis() - last_yield >= 50) {                 // задача простоя ядра 0 должна дышать (её сторож)
      vTaskDelay(1);
      last_yield = millis();
    }
  }
}

// Задание группы: набрать шум, отсеять кандидатов или проверить своими базами.
static void run_job(const group::Job& j) {
  group::JobResult r = {};
  r.type = j.type;
  r.gs = j.gs;
  r.cycle = j.cycle;
  r.round = j.round;
  r.ok = true;
  r.value = -1;
  const GenConfig& c = s_st.cfg;
  uint8_t* d = group::job_data();
  int64_t t0 = esp_timer_get_time();
  if (g_pending) {                   // новые настройки ещё не приняты — задание повторят
    r.ok = false;
    group::job_done(r);
    return;
  }
  switch (j.type) {
    case group::JOB_PIECES:
      r.ok = entropy_fill(d, j.nbytes, noise_mask(c), s_st.e, &g_pending, publish_tick);
      break;
    case group::JOB_SIEVE: {         // все кандидаты; уцелевшие — подряд в начало буфера
      int n = 0;
      for (int k = 0; k < j.count; ++k) {
        uint8_t* b = d + k * j.nbytes;
        if (!sieve_candidate(b, c, s_st.p)) continue;
        if (n != k) memmove(d + n * j.nbytes, b, j.nbytes);
        ++n;
      }
      r.value = n;
      break;
    }
    case group::JOB_TEST: {
      int passed = 0;
      r.value = mr_bases(d, c, j.idx, j.nidx, true, s_st.p, &passed);
      r.tests = passed + (r.value >= 0 ? 1 : 0);
      break;
    }
    case group::JOB_RTEST: {         // эстафета, каскад: кандидаты подряд всеми базами, до первого простого
      int k = 0;
      while (k < j.count) {
        int passed = 0;
        const int w = mr_bases(d + k * j.nbytes, c, j.idx, j.nidx, !c.all, s_st.p, &passed);
        ++k;
        if (w == -2) { r.value = -2; break; }
        if (w == -1) {                // простое
          r.value = (int16_t)(k - 1);
          ++s_st.p.primes;
          break;
        }
        if (passed) ++s_st.p.dis;    // все базы: одни сказали «простое», другие «составное»
        if (g_pending) break;        // новые настройки — остальное не нужно
      }
      r.tests = (uint8_t)k;
      break;
    }
    case group::JOB_AUDIT: {         // сверка чужого простого одной базой
      int passed = 0;
      r.value = mr_bases(d, c, j.idx, j.nidx, true, s_st.p, &passed);
      r.tests = 1;
      break;
    }
  }
  r.us = esp_timer_get_time() - t0;
  ++s_st.jobs;
  group::job_done(r);
  thermal::pace(r.us, &g_pending);
}

// Проверка счёта (det): кандидат номер k — 2^(bits-1) + 1 + 2·(det·2^32 + k). Те же числа при каждом запуске:
// какие из них простые, сервер знает сам (nullmodel.py) — пропуск или лишнее простое было бы ошибкой счёта.
static void det_candidate(uint8_t* b, const GenConfig& c, uint64_t k) {
  const int nb = c.bits / 8;
  memset(b, 0, nb);
  b[0] = 0x80;
  const uint64_t v = ((uint64_t)c.det << 33) + (k << 1) + 1;
  for (int i = 0; i < 8; ++i) b[nb - 1 - i] |= (uint8_t)(v >> (8 * i));
}

static void gen_task(void*) {
  primes_init();
  g_selftest = primes_selftest() && entropy_selftest() ? 1 : 0;   // и экстрактор Тёплица против эталона
  Serial.printf("SELFTEST %s\n", g_selftest ? "ok" : "FAIL");
  static uint8_t buf[256], prime[256], sham[32];
  static char hex[68];
  int64_t t_last = esp_timer_get_time();
  uint32_t last_yield = millis();
  for (;;) {
    if (g_pending) {
      take_pending();
      t_last = s_st.t_apply_us;
    }
    const GenConfig& c = s_st.cfg;
    if (!c.run) {                                    // стоим: ждём сессию, счётчики не трогаем
      vTaskDelay(pdMS_TO_TICKS(50));
      publish(false);
      continue;
    }
#ifdef WHEEL_TURNS
    if (c.rb) {
      turns::consume(c,s_st.p,g_pending);
      publish(false);
      continue;
    }
#endif
    if (c.p3) {                                      // фаза 3: числа — из окон невесомости датчиков
      p3::Window* w = nullptr;
      if (p3::take(w, pdMS_TO_TICKS(20))) {
#ifdef WHEEL_BATCH_HZ
        vl::BatchSlot slot{};
        const bool deferred = c.p3 == 1 && !c.hs && c.nx == 1 && c.ea && c.vl == 1;
        if (w->batch_cid != c.cid || (deferred && (!w->centered || !vl::await_batch(c.cid, *w, g_pending, slot)))) {
          p3::release(w);
          publish(false);
          continue;
        }
#endif
        const int64_t w0 = esp_timer_get_time();
        const uint64_t c0 = s_st.p.cand, p0 = s_st.p.primes;
        // находка: в таблицу окна, в журнал, в счётчики промежутков между простыми
        auto on_prime = [&](int i, const uint8_t* num, const uint8_t* logn, uint16_t logl, uint8_t src, uint8_t ax) {
          p3::found(*w, i, num, sham, ax);
          // журнал: 2, 3 — датчик окна (4, 5 — без хеша, показание оси). Через посредника (gw) находки идут серверу
          // залпом, в журнал не кладём — иначе дважды
          if (c.pl && !(c.gw && c.vl)) plog::push(logn, logl, src);
          const int64_t now = esp_timer_get_time();
          const uint64_t dt = now - t_last;
          t_last = now;
          ++s_st.tp_n;
          s_st.tp_sum_us += dt;
          const uint32_t d32 = dt > UINT32_MAX ? UINT32_MAX : (uint32_t)dt;
          if (s_st.tp_n == 1 || d32 < s_st.tp_min_us) s_st.tp_min_us = d32;
          if (d32 > s_st.tp_max_us) s_st.tp_max_us = d32;
          const int k = dt ? 63 - __builtin_clzll(dt) : 0;
          ++s_st.tp_hist[k < HIST_N ? k : HIST_N - 1];
          strlcpy(s_st.last_hex, hex, sizeof s_st.last_hex);
        };
        if (!c.hs) {
          // 17.12: без хеша — каждое показание оси отдельное число, как его выдал датчик: 20-битное слово без
          // постоянных нулей снизу (ускорение 18 бит, вращение 19; у 16-битных записей — 16), знак — как лежит в битах
          // (дополнительный код этой ширины). nx: 1 — ускорение, 2 — вращение, 4 — модуль ускорения в отсчётах.
          // В слот находки (32 байта) — вправо, старшим первым: слева нули, значение то же
          int sha = 0, shg = 0;
          uint32_t hrn = 0;
          if (w->hr) p3::hires_shift(sha, shg, hrn);
          const int wa = w->hr ? 20 - sha : 16, wg = w->hr ? 20 - shg : 16;
          uint32_t checks = 0;
#ifdef WHEEL_BATCH_HZ
          const bool replay_only = deferred && slot.replay;
#else
          const bool replay_only = false;
#endif
          for (int i = 0; !replay_only && i < w->n && !g_pending; ++i) {
            const int32_t* r = w->h20[i];
            uint32_t v[7];
            int32_t e[3];
            for (int k = 0; k < 3; ++k) {
              e[k] = r[k] >> sha;                    // со знаком: для модуля
              v[k] = (uint32_t)e[k] & ((1u << wa) - 1);
              v[3 + k] = (uint32_t)(r[3 + k] >> shg) & ((1u << wg) - 1);
            }
            v[6] = (uint32_t)llround(sqrt((double)e[0] * e[0] + (double)e[1] * e[1] + (double)e[2] * e[2]));
            for (int ax = 0; ax < 7; ++ax) {
              if (!(c.nx & (ax < 3 ? 1 : ax < 6 ? 2 : 4))) continue;
              axisCandidates(v[ax],c.nbh && ax<3,[&](uint32_t candidate){
                uint8_t num[32] = {};
                num[28] = (uint8_t)(candidate >> 24);
                num[29] = (uint8_t)(candidate >> 16);
                num[30] = (uint8_t)(candidate >> 8);
                num[31] = (uint8_t)candidate;
                ++checks;
                if (!prime_small(candidate, s_st.p)) {
                  if (candidate & 1) memcpy(sham, num, 32);   // нечётное составное — про запас, для контрольного залпа
                  return;
                }
                snprintf(hex, sizeof hex, "%lu", (unsigned long)candidate);
                on_prime(i, num, num + 28, 4, (uint8_t)(4 + w->sensor), (uint8_t)ax);
              });
            }
          }
#ifdef WHEEL_BATCH_HZ
          const int64_t finish = esp_timer_get_time();
          if (deferred && !g_pending)
            vl::commit_batch(slot, *w, w0, finish, (uint32_t)(s_st.p.primes - p0), checks);
          if (w->centered && c.pl && !(c.gw && c.vl) && !g_pending) {
            // src=18: complete raw windows, including zero hits, fragmented within the 256-byte plog limit.
            for (int first = 0; first < w->n; first += 12) {
              uint8_t packet[24 + 12 * 18] = {};
              const uint16_t meta[] = {(uint16_t)first, w->n, WHEEL_BATCH_HZ,
                                       (uint16_t)lroundf(w->a_min * 1000), (uint16_t)(s_st.p.primes - p0),
                                       (uint16_t)w->top_pos};
              memcpy(packet, &w->seq, 4);
              memcpy(packet + 4, &w->t_top_us, 8);
              memcpy(packet + 12, meta, sizeof meta);
              const int n = w->n - first > 12 ? 12 : w->n - first;
              for (int j = 0; j < n; ++j)
                for (int k = 0; k < 6; ++k)
                  memcpy(packet + 24 + 18*j + 3*k, &w->h20[first+j][k], 3);
              plog::push(packet, 24 + 18*n, replay_only ? 19 : 18);
            }
          } else
#endif
          if (c.pl && !(c.gw && c.vl) && !g_pending) {
            // журнал окон: все показания окна — 16, 17 — датчик окна: номер окна (2 байта), дно окна мg (2), nx (1),
            // сдвиги (1: ускорение | вращение << 4 | 20 бит << 7), записи — 6 слов по 3 байта (20 бит со знаком,
            // младшим вперёд), не больше WLOG_MAX; числа и простоту сервер считает сам
            static uint8_t wl[6 + p3::WLOG_MAX * 18];
            const int n = w->n < p3::WLOG_MAX ? w->n : p3::WLOG_MAX;
            const uint16_t sq = (uint16_t)w->seq;
            const uint16_t am = (uint16_t)lroundf(w->a_min * 1000.0f > 65535.0f ? 65535.0f : w->a_min * 1000.0f);
            memcpy(wl, &sq, 2);
            memcpy(wl + 2, &am, 2);
            wl[4] = c.nx;
            wl[5] = (uint8_t)(sha | shg << 4 | (w->hr ? 0x80 : 0));
            for (int i = 0; i < n; ++i)
              for (int k = 0; k < 6; ++k) {
                const uint32_t u = (uint32_t)w->h20[i][k] & 0xFFFFFu;
                uint8_t* q = wl + 6 + i * 18 + k * 3;
                q[0] = (uint8_t)u;
                q[1] = (uint8_t)(u >> 8);
                q[2] = (uint8_t)(u >> 16);
              }
            plog::push(wl, (uint16_t)(6 + n * 18), (uint8_t)(16 + w->sensor));
          }
        } else {
          for (int i = 0; i < w->n && !g_pending; ++i) {
            uint8_t rec[p3::RECMAX];
            const int rl = p3::record(*w, i, rec);   // 6 чисел или 9 (с полем, mg=1)
            mbedtls_sha256(rec, rl, buf, 0);         // запись датчика целиком → 256 бит
            if (!test_candidate(buf, c, s_st.p, hex, sizeof hex, prime)) {
              memcpy(sham, buf, 32);                 // составное — про запас, для контрольного залпа
              sham[0] |= 0x80;
              sham[31] |= 1;
              continue;
            }
            on_prime(i, prime, prime, 32, (uint8_t)(2 + w->sensor), 0);
          }
        }
        const uint32_t us = (uint32_t)(esp_timer_get_time() - w0);
        p3::done(*w, (uint32_t)(s_st.p.cand - c0), (uint32_t)(s_st.p.primes - p0), us);
        vl::window_done(*w);                         // по попаданиям: находки окна — в щель
        p3::release(w);
        thermal::pace(us, &g_pending);               // предел температуры
      }
      publish(false);
      continue;
    }
    if (c.mode == MODE_GROUP || c.role == ROLE_B) {  // сообща или рассеяние: по заданиям протокола
      group::Job j;
      if (group::take_job(j, pdMS_TO_TICKS(20))) run_job(j);
      if (c.ss && !noise_on_core0(c)) {              // своё рассеяние: шум берёт это ядро
        static EntropyStats se;
        ss_feed(c, se, &g_pending, publish_tick);
      }
      publish(false);
      continue;
    }
    int64_t w0 = esp_timer_get_time();
    bool found;
    if (c.dc) {                                      // два ядра: кандидаты уже отсеяны ядром связи
      Cand it;
      if (xQueueReceive(g_candq, &it, pdMS_TO_TICKS(20)) != pdTRUE) {
        ++s_st.cwait;                                // ядро счёта ждало кандидата
        publish(false);
        continue;
      }
      if (it.epoch != g_epoch) continue;             // кандидат прошлой настройки
      w0 = esp_timer_get_time();
      found = test_sieved(it.b, c, s_st.p, c.bits <= 256 ? hex : nullptr, sizeof hex, (c.nbg || c.pl || c.ss) ? prime : nullptr);
    } else {
      if (c.det) det_candidate(buf, c, s_st.p.cand);   // проверка счёта: номер кандидата — его счётчик
      else if (!entropy_fill(buf, c.bits / 8, noise_mask(c), s_st.e, &g_pending, publish_tick)) {
        ++s_st.stall;
        continue;
      }
      found = test_candidate(buf, c, s_st.p, c.bits <= 256 ? hex : nullptr, sizeof hex, (c.nbg || c.pl || c.ss) ? prime : nullptr);
    }
    if (found) {
      if (c.nbg || c.ss) group::announce_prime(prime, c.bits / 8);   // сету B — рассеивать; ss — рассеять самому
      if (c.pl) plog::push(prime, c.bits / 8, 0);             // журнал простых
      int64_t now = esp_timer_get_time();
      uint64_t dt = now - t_last;            // от прошлого простого (или от новых настроек)
      t_last = now;
      ++s_st.tp_n;
      s_st.tp_sum_us += dt;
      uint32_t d32 = dt > UINT32_MAX ? UINT32_MAX : (uint32_t)dt;
      if (s_st.tp_n == 1 || d32 < s_st.tp_min_us) s_st.tp_min_us = d32;
      if (d32 > s_st.tp_max_us) s_st.tp_max_us = d32;
      int k = dt ? 63 - __builtin_clzll(dt) : 0;
      ++s_st.tp_hist[k < HIST_N ? k : HIST_N - 1];
      if (c.bits <= 256) strlcpy(s_st.last_hex, hex, sizeof s_st.last_hex);
    }
    if (c.ss && !c.dc) {                             // своё рассеяние: шум берёт это ядро
      static EntropyStats se;
      ss_feed(c, se, &g_pending, publish_tick);
    }
    publish(false);
    thermal::pace((uint32_t)(esp_timer_get_time() - w0), &g_pending);   // предел температуры
    if (millis() - last_yield >= 200) {      // дать поработать задаче простоя ядра 1
      vTaskDelay(1);
      last_yield = millis();
    }
  }
}

// ---------- заставка: отдельная задача, чтобы не задерживать связь ----------
static void sig_task(void*) {
#if defined(BMI_WINDOWS) || defined(BMI_CAL)
  const unsigned id=agent::device_id();
#ifdef BMI_SIM
  bool owned=false;
  for(;;){
    uint32_t start=__atomic_load_n(&g_number_epoch,__ATOMIC_ACQUIRE);
    int32_t elapsed=int32_t(millis()-start);
    if(start && elapsed>=int32_t(number_light::hour)){
      __atomic_compare_exchange_n(&g_number_epoch,&start,0,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
      continue;
    }
    if(start && !g_ident_until){
      g_sig_done=false;
      owned=true;
      agent::led_quiet(elapsed>=0 && number_light::on(id,uint32_t(elapsed)));
    }else{
      if(owned && !g_ident_until)agent::led_quiet(false);
      owned=false;
      g_sig_done=true;
    }
    delay(10);
  }
#else
  const uint32_t start=millis();
  while(millis()-start<number_light::cycle && !g_ident_until){
    agent::led_quiet(number_light::on(id,millis()-start));
    delay(10);
  }
  agent::led_quiet(false);
#endif
#else
  agent::boot_signature();
#endif
  g_sig_done = true;
  vTaskDelete(nullptr);
}

// ---------- ядро 0: связь ----------
// 1 — радио включено постоянно (шум приёмника идёт в генератор), 2 — радио со
// сном, 0 — Wi-Fi не запущен.
static int rf_state() {
  wifi_mode_t m = WIFI_MODE_NULL;
  if (esp_wifi_get_mode(&m) != ESP_OK || m == WIFI_MODE_NULL) return 0;
  wifi_ps_type_t ps = WIFI_PS_NONE;
  esp_wifi_get_ps(&ps);
  return ps == WIFI_PS_NONE ? 1 : 2;
}

// Температура в JSON: датчик отказал — null, а не «nan» (это не JSON, сервер отбросил бы пакет).
static const char* temp_json(float t) {
  static char b[16];
  if (isnan(t)) return "null";
  snprintf(b, sizeof b, "%.1f", t);
  return b;
}

static void add_head(Out& o, const char* type, uint32_t seq, uint32_t now) {
  add(o, "{\"v\":2,\"type\":\"%s\",\"mac\":\"%s\",\"id\":%d,\"fw\":\"%s\",\"sk\":\"%s\","
         "\"seq\":%lu,\"up\":%lu,\"ms\":%lu",
      type, agent::mac_str(), agent::device_id(), FW_VERSION, FW_SKETCH,
      (unsigned long)seq, (unsigned long)(now / 1000), (unsigned long)now);
}

// Счётчики источников шума: [единиц, бит, мкс, единиц мл. бита, всего, совпало, пар] по каждому источнику.
// 08.11: за долгий шаг они набирают цифры, и даже краткий tel переставал влезать в 1460 байт — плата замолкала
// для сервера (этап A опыта №66 с 17:05). Тогда tel уходит без них (слой -1), а они — пакетом «ent».
static void add_e(Out& o, const GenStats& g) {
  add(o, ",\"e\":[");
  const int ne = g.e.s[SI_RRG].units ? SI_N : SI_RRG;   // регистр ГСЧ — только если брали
  for (int i = 0; i < ne; ++i) {
    const SourceStats& s = g.e.s[i];
    add(o, "%s[%llu,%llu,%llu,%llu,%llu,%llu,%llu]", i ? "," : "",
        s.units, s.bits, s.us, s.ones, s.total, s.same, s.pairs);
  }
  add(o, "]");
}

static void build_tel(Out& o, const GenStats& g, const group::Stats& gs, uint32_t seq, uint32_t now,
                      float temp, const agent::CoreLoad& load, int lvl) {   // lvl: 2 всё, 1 без гистограммы, 0 кратко, -1 кратко без счётчиков источников
  const uint32_t mhz = ESP.getCpuFreqMHz();
  const GenConfig& c = g.cfg;
  const PrimeStats& p = g.p;
  add_head(o, "tel", seq, now);
#ifdef BMI_CAL_AIR
  add(o,",\"memrev\":1,\"pulse\":1,\"pulrev\":4,\"geo\":1,\"journal\":1,\"archive\":1,\"iso\":%u",p3::isolationRevision());
  if(!c.run)p3::isolationLog(o);
#endif
#ifdef RIM_TACH
  add(o,",\"cid\":%u,\"role\":0,\"run\":0,\"mode\":0,\"temp\":%s,\"rssi\":%d",c.cid,temp_json(temp),WiFi.RSSI());
  coilBmi::telemetry(o);
  bat::add_tel(o);
  add(o,",\"ota\":[%d,%d,\"%s\"]", ota::state(), ota::pending_verify() ? 1 : 0, ota::slot());
  add(o,"}");
  return;
#endif
  add(o, ",\"rssi\":%d,\"temp\":%s,\"heap\":%lu,\"cpu0\":%.1f,\"cpu1\":%.1f,\"rf\":%d,\"st\":%d",
      WiFi.RSSI(), temp_json(temp), (unsigned long)ESP.getFreeHeap(), load.busy0, load.busy1,
      rf_state(), (int)g_selftest);
  add(o, ",\"tmax\":%u,\"work\":%.1f,\"ts\":%d", c.tmax, thermal::work() * 100.0f, thermal::state());
  add(o, ",\"udpf\":%lu,\"wdisc\":%lu,\"wrsn\":%d,\"wrst\":%lu,\"nr\":%u", (unsigned long)g_udp_fail,
      (unsigned long)g_wifi_disc, g_wifi_reason, (unsigned long)g_wifi_rst, c.nrate);
  add(o, ",\"rbt\":[%d,%lu,%lu]", g_boot_rst, (unsigned long)g_boot_why, (unsigned long)g_rbt_n);
  // самодиагностика: errno последней неудачной отправки, команд принято/отброшено, сколько мс ядро 1
  // не принимает новые настройки, наименьшая свободная память с запуска
  add(o, ",\"udpe\":%d,\"cmd\":[%lu,%lu],\"pend\":%lu,\"heapmin\":%lu", g_udp_err, (unsigned long)g_cmd_rx,
      (unsigned long)g_cmd_rej, (unsigned long)(g_pending ? now - g_pending_t : 0), (unsigned long)ESP.getMinFreeHeap());
  // память: наибольший свободный кусок внутренней (загрузке прошивки нужен цельный кусок на задачу), свободной PSRAM, КБ
  if (lvl >= 1)
    add(o, ",\"hblk\":%lu,\"ps\":%lu", (unsigned long)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
        (unsigned long)(ESP.getFreePsram() / 1024));
  add(o, ",\"net\":%u", g_net);                    // 0 — основная сеть, 1 — запасная
  add(o, ",\"bcn\":[%lu,%lu,%lu]", (unsigned long)g_bcn_n, (unsigned long)(g_bcn_t ? (now - g_bcn_t) / 1000 : 0),
      (unsigned long)g_bcn_rst);                       // маяков сервера, с давности последнего, переподключений из-за тишины
  int8_t txq = 0;
  esp_wifi_get_max_tx_power(&txq);
  add(o, ",\"k\":%u,\"pre\":%u,\"cpu\":%u,\"txp\":%u,\"txr\":%.2f,\"ping\":%u,\"led\":%u,\"tp\":%u",
      c.kmax, c.pre, c.cpu, c.txp, txq / 4.0f, c.ping, c.led, c.tp);
  add(o, ",\"tl\":%u,\"tq\":%u,\"tls\":%u,\"rmm\":%u,\"hb\":%u", c.tl, c.tq, tl_now(), c.rmm, c.hb);
  // шаг на агенте: длительность, радио на шаге, сколько секунд радио было выключено, какой шаг закончен сам
  add(o, ",\"seg\":%u", c.seg);                         // шаг с отрезками
  add(o, ",\"dur\":%u,\"ro\":%u,\"roff\":%lu,\"done\":%lu", c.dur, c.ro, (unsigned long)s_radio_off_s,
      (unsigned long)s_done_cid);
  if (c.gw)                                          // через посредника: уходов с роутера, секунд в последний раз, причина возврата
    add(o, ",\"gwi\":[%u,%lu,%lu,%u,%u]", c.gt, (unsigned long)s_gw_n, (unsigned long)s_gw_s, s_gw_why, s_gw_ch);
  rim::add_tel(o);                                   // датчики на ободе: что найдено, режимы из регистров
  bat::add_tel(o);                                   // аккумуляторы контура (INA219), если подключён
  // рассеяние: роль, режим, функция, фильтр CSI; счётчики A (объявлено) и B (получено, выпущено…)
  add(o, ",\"role\":%u,\"sm\":%u,\"sf\":%u,\"cf\":%u,\"sh\":%u,\"bgr\":%u,\"ann\":%lu,\"adrop\":%lu,"
         "\"heard\":%lu,\"bclost\":%lu,\"rxdrop\":%lu,\"slost\":[%lu,%lu]",
      c.role, c.sm, c.sf, c.cf, c.sh, c.bgr, (unsigned long)gs.ann, (unsigned long)gs.ann_drop,
      (unsigned long)gs.heard, (unsigned long)bcast_lost(), (unsigned long)gs.rx_drop,
      (unsigned long)sensor_lost(SI_ACC), (unsigned long)sensor_lost(SI_MAG));   // показания датчиков, не взятые в шум (запас полон)
  // ESP-NOW этого агента: кадров в очередь, выброшено (очередь полна), не принято радио, без подтверждения
  add(o, ",\"etx\":[%lu,%lu,%lu,%lu]", (unsigned long)gs.tx, (unsigned long)gs.tx_drop, (unsigned long)gs.tx_err,
      (unsigned long)gs.tx_fail);
  add(o, ",\"pl\":%u,\"pln\":%lu,\"pll\":%lu", c.pl, (unsigned long)plog::total(), (unsigned long)plog::lost());   // журнал простых
  add(o, ",\"dc\":%u,\"dcq\":[%llu,%llu]", c.dc, g.cwait, g.pwait);   // два ядра: кто кого ждал
  add(o, ",\"ss\":%u", c.ss);                                       // сам рассеивает свои простые
  add(o, ",\"gv\":%u,\"rk\":%u,\"pw\":%u,\"raw\":%u,\"xf\":%u,\"rw\":%u,\"sq\":%u,\"det\":%u,\"tc\":%u", c.gv, c.rk, c.pw, c.raw,
      c.xf, c.rw, c.sq, c.det, c.tc);   // вариант группы: эстафета, каскад; tc — два проверяльщика
  add(o, ",\"ns\":%d", (int)g_ns_override);   // источник по команде NS (−1 — из настройки)
  if (group::share_tag() || group::share_sel()) {   // шум колеса (WS): колесо, кадров отдано / принято / пропущено,
    uint32_t w[7];                             // байт принято (акс., магн.), не влезло, кадров чужого колеса, что в шуме
    group::share_stats(w);
    add(o, ",\"ws\":[%u,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%u]", group::share_tag(), (unsigned long)w[0], (unsigned long)w[1],
        (unsigned long)w[2], (unsigned long)w[3], (unsigned long)w[4], (unsigned long)w[5], (unsigned long)w[6], group::share_sel());
  }
  // прошивка по Wi-Fi: состояние (0 нет, 1 загрузка, 2 записано, -1 ошибка), «ждёт подтверждения», раздел
  add(o, ",\"ota\":[%d,%d,\"%s\"]", ota::state(), ota::pending_verify() ? 1 : 0, ota::slot());
  if (c.role == ROLE_B || c.ss)
    add(o, ",\"prx\":%lu,\"stx\":%lu,\"sdrop\":%lu,\"swait\":%lu,\"chs\":%lu,\"chf\":%lu,\"chd\":%lu,"
           "\"slat\":%llu,\"sn\":%lu,\"sbg\":%lu",
        (unsigned long)gs.prx, (unsigned long)gs.stx, (unsigned long)gs.sdrop, (unsigned long)gs.swait,
        (unsigned long)gs.chs, (unsigned long)gs.chf, (unsigned long)gs.chd, gs.slat, (unsigned long)gs.sn,
        (unsigned long)gs.sbg);
  add(o, ",\"cid\":%lu,\"run\":%u,\"src\":%u,\"bits\":%u,\"nb\":%u,\"all\":%d,\"td\":%u,\"mode\":%u,\"age\":%.1f",
      (unsigned long)c.cid, c.run, c.src, c.bits, c.nb, c.all ? 1 : 0, c.td, c.mode,
      (esp_timer_get_time() - g.t_apply_us) / 1e6);
  if (c.mode == MODE_GROUP) {
    add(o, ",\"grp\":[");
    for (int i = 0; i < c.ng; ++i) add(o, "%s%u", i ? "," : "", c.grp[i]);
    add(o, "]");
  }
  // отсев ядром связи в эстафете и каскаде (два ядра) — в общие счётчики кандидатов
  add(o, ",\"cand\":%llu,\"tdr\":%llu,\"mri\":%llu,\"pr\":%llu,\"fp\":%llu,\"dis\":%llu,"
         "\"err\":%llu,\"stall\":%llu,\"jobs\":%llu",
      p.cand + gs.sv_cand, p.td_rej + gs.sv_tdr, p.mr_in, p.primes, p.fp, p.dis, p.err, g.stall, g.jobs);
  if (lvl >= 1) {                                  // по базам — для разбора; в кратком пакете их нет
    add_arr(o, "bt", p.bt, c.nb, 1);
    add_arr(o, "br", p.br, c.nb, 1);
    add_arr(o, "bus", p.bcyc, c.nb, mhz);
  }
  add(o, ",\"tdus\":%llu,\"mrus\":%llu", (p.td_cyc + gs.sv_tdcyc) / mhz, p.mr_cyc / mhz);
  add(o, ",\"tpn\":%llu,\"tps\":%llu,\"tpmin\":%lu,\"tpmax\":%lu",
      g.tp_n, g.tp_sum_us, (unsigned long)g.tp_min_us, (unsigned long)g.tp_max_us);
  if (lvl >= 2) {
    int last = HIST_N - 1;
    while (last > 0 && !g.tp_hist[last]) --last;
    add(o, ",\"tph\":[");
    for (int i = 0; i <= last; ++i) add(o, "%s%lu", i ? "," : "", (unsigned long)g.tp_hist[i]);
    add(o, "]");
  }
  if (lvl >= 0) add_e(o, g);                         // слой -1: счётчики источников — отдельным пакетом «ent» (08.11)
  uint32_t cd[4];
  csi_detail(cd);
  add(o, ",\"sha\":%llu,\"csi\":[%lu,%lu,%lu,%lu,%lu,%lu,%lu]", g.e.sha_blocks,
      (unsigned long)csi_received(), (unsigned long)csi_dropped(), (unsigned long)ping_replies(),
      (unsigned long)cd[0], (unsigned long)cd[1], (unsigned long)cd[2], (unsigned long)cd[3]);
  if (lvl >= 2 && g.last_hex[0]) add(o, ",\"lp\":\"%s\"", g.last_hex);
  add(o, "}");
}

// Статистика группы — отдельный пакет: в основной не помещается.
static void build_grp(Out& o, const group::Stats& s, uint32_t cid, int ng, uint32_t seq, uint32_t now) {
  add_head(o, "grp", seq, now);
  add(o, ",\"cid\":%lu,\"on\":%u,\"role\":%u,\"master\":%u,\"phase\":%u,\"cycle\":%lu",
      (unsigned long)cid, s.active, s.role, s.master, s.phase, (unsigned long)s.cycle);
  add(o, ",\"cycles\":%lu,\"cycles_m\":%lu,\"primes_m\":%lu,\"regathers\":%lu,\"found\":%lu",
      (unsigned long)s.cycles, (unsigned long)s.cycles_m, (unsigned long)s.primes_m,
      (unsigned long)s.regathers, (unsigned long)s.found);
  add(o, ",\"gath\":%lu,\"cands\":%lu,\"surv\":%lu,\"rdrop\":%lu,\"starts\":%lu,\"fillw\":%lu,"
         "\"pre\":[%lu,%lu],\"early\":%lu,\"hop\":%lu",
      (unsigned long)s.gathers, (unsigned long)s.cands, (unsigned long)s.survivors,
      (unsigned long)s.rsv_drop, (unsigned long)s.starts, (unsigned long)s.fill_waits,
      (unsigned long)s.pre_hit, (unsigned long)s.pre_miss, (unsigned long)s.early, (unsigned long)s.hop_us);
  add(o, ",\"asks_tx\":%lu,\"asks_rx\":%lu,\"brk_pcs\":%lu,\"brk_res\":%lu,\"brk_hand\":%lu,"
         "\"resyncs\":%lu,\"conflicts\":%lu,\"stale\":%lu",
      (unsigned long)s.asks_tx, (unsigned long)s.asks_rx, (unsigned long)s.brk_pcs,
      (unsigned long)s.brk_res, (unsigned long)s.brk_hand, (unsigned long)s.resyncs,
      (unsigned long)s.conflicts, (unsigned long)s.stale);
  add(o, ",\"streak\":%lu,\"streak_max\":%lu,\"streak_ms\":%lu,\"streak_ms_max\":%lu,\"clean_ms\":%llu",
      (unsigned long)s.streak, (unsigned long)s.streak_max, (unsigned long)s.streak_ms,
      (unsigned long)s.streak_ms_max, s.clean_ms);
  add(o, ",\"t\":[%llu,%llu,%llu,%llu,%llu],\"c\":[%llu,%llu,%llu]",
      s.t_gather, s.t_sieve, s.t_test, s.t_hand, s.t_cycle, s.c_pieces, s.c_sieve, s.c_test);
  add(o, ",\"tx\":%lu,\"rx\":%lu,\"tx_fail\":%lu,\"espnow\":%lu",
      (unsigned long)s.tx, (unsigned long)s.rx, (unsigned long)s.tx_fail, (unsigned long)s.espnow_ver);
  add(o, ",\"tx_cb\":%lu,\"tx_drop\":%lu,\"txq_max\":%lu,\"tx_stuck\":%lu,\"jlost\":%lu",
      (unsigned long)s.tx_cb, (unsigned long)s.tx_drop, (unsigned long)s.txq_max, (unsigned long)s.tx_stuck,
      (unsigned long)s.job_lost);
  add(o, ",\"ok_to\":[");
  for (int i = 0; i < ng; ++i) add(o, "%s%lu", i ? "," : "", (unsigned long)s.ok_to[i]);
  add(o, "],\"fail_to\":[");
  for (int i = 0; i < ng; ++i) add(o, "%s%lu", i ? "," : "", (unsigned long)s.fail_to[i]);
  add(o, "],\"rssi_from\":[");
  for (int i = 0; i < ng; ++i) add(o, "%s%d", i ? "," : "", s.rssi_from[i]);
  add(o, "]");
  add(o, ",\"agr\":%lu,\"split\":%lu,\"dis\":%lu", (unsigned long)s.agree, (unsigned long)s.split,
      (unsigned long)s.disagree);
  // вариант группы; эстафета, каскад: кругов с заменой кусочков своим шумом и замен, запас сейчас
  add(o, ",\"gv\":%u,\"tr\":[%lu,%lu],\"rr\":%u", s.gv, (unsigned long)s.truncs, (unsigned long)s.trunc_pcs, s.rr);
  // замолкали участники / кто молчит (бит — место) / сколько; три числа — маска (в a957d37, 82b5b35 было [раз, сколько])
  add(o, ",\"mute\":[%lu,%u,%d]", (unsigned long)s.mute, s.mute_mask, __builtin_popcount(s.mute_mask));
  add(o, ",\"rest\":[%u,%u,%lu]", s.resting, s.rest_left, (unsigned long)s.rests);   // отдых: сейчас, осталось с, всего
  if (s.last_split[0]) add(o, ",\"gls\":\"%s\"", s.last_split);
  if (s.last_prime[0]) add(o, ",\"glp\":\"%s\"", s.last_prime);
  add(o, "}");
}

static bool send_out(WiFiUDP& udp, const Out& o) {
  if (!udp.beginPacket(g_srv_ip, g_srv_port)) { g_udp_err = errno; ++g_udp_fail; return false; }
  udp.write((const uint8_t*)o.b, o.n);
  if (!udp.endPacket()) { g_udp_err = errno; ++g_udp_fail; return false; }   // 12 ENOMEM — нет буферов передачи
  ++g_udp_ok;
  return true;
}

static void reboot_for(uint32_t why, const char* text);

// Сторож Wi-Fi. Замечено 04.10.2026: плата считает, что подключена (разрывов нет), а
// стек не отправляет ни одного пакета — так на десятки минут (№5) или полторы минуты (№2);
// команды тоже почти не доходят. Само проходит не всегда. Десять секунд подряд «ни одного
// ушедшего при наличии неушедших» — переподключаемся и считаем событие (wrst в телеметрии).
// По журналу 04–07.10.2026 так бывает только с CSI (пинг роутера 100/с). Три переподключения
// подряд без единого ушедшего пакета — перезапуск (rbt: 3): переподключение застрявшие буферы
// передачи не освобождает, а плата в таком виде бесполезна.
static void wifi_watchdog() {
  static uint32_t ok_prev = 0, fail_prev = 0, bad_s = 0, streak = 0;
  const uint32_t ok = g_udp_ok, fail = g_udp_fail;
  const bool stuck = fail != fail_prev && ok == ok_prev;
  if (ok != ok_prev) streak = 0;                       // хоть один пакет ушёл — зомби кончился
  ok_prev = ok;
  fail_prev = fail;
  bad_s = stuck ? bad_s + 1 : 0;
  if (bad_s < 10 || WiFi.status() != WL_CONNECTED) return;
  bad_s = 0;
  ++g_wifi_rst;
  ++streak;
  Serial.printf("WIFI stuck: 10 s without a sent packet (udpf=%lu errno=%d heap=%lu) -> reconnect #%lu, streak %lu\n",
                (unsigned long)fail, g_udp_err, (unsigned long)ESP.getFreeHeap(), (unsigned long)g_wifi_rst,
                (unsigned long)streak);
  if (streak >= 3) reboot_for(RBT_ZOMBIE, "wifi zombie: 3 reconnects, still no packet leaves");
  WiFi.disconnect();
  delay(200);
  WiFi.reconnect();
}

// Вторая форма «зомби» (07.10.2026, №4 после CSI): плата считает, что подключена, пакеты «уходят»
// без ошибок (udpf не растёт), а до сервера ничего не доходит и от него ничего не приходит — точка
// доступа уже забыла плату (последний разрыв — reason 8, ASSOC_LEAVE), а плата об этом не знает. Так
// №4 молчала 23 минуты, пока её не перезапустили по USB. Признак — тишина маяка: сервер шлёт его раз
// в 2 с, и пока связь есть, он приходит. 45 с без маяка при «подключённом» Wi-Fi — переподключение
// (bcn_rst в телеметрии); три подряд без единого маяка между ними — перезапуск (rbt 3). Когда сервер
// выключен, плата будет переподключаться каждые 45 с и перезапускаться раз в ~2,5 мин — это
// безвредно: без сервера опытов нет.
static void beacon_watchdog(uint32_t now) {
  static uint32_t streak = 0, bcn_prev = 0;
  if (g_bcn_n != bcn_prev) streak = 0;                 // маяк был — связь настоящая
  bcn_prev = g_bcn_n;
  if (!g_bcn_t || WiFi.status() != WL_CONNECTED || now - g_bcn_t < 45000) return;
  g_bcn_t = now;                                       // следующий отсчёт — ещё через 45 с
  ++g_bcn_rst;
  ++streak;
  Serial.printf("WIFI beacon silence 45 s (bcn=%lu udpf=%lu) -> reconnect #%lu, streak %lu\n", (unsigned long)g_bcn_n,
                (unsigned long)g_udp_fail, (unsigned long)g_bcn_rst, (unsigned long)streak);
  if (streak >= 3) reboot_for(RBT_ZOMBIE, "wifi zombie: no server beacon after 3 reconnects");
  WiFi.disconnect();
  delay(200);
  WiFi.reconnect();
}

static void reboot_for(uint32_t why, const char* text) {
  if (g_rbt_magic != RBT_MAGIC) {
    g_rbt_magic = RBT_MAGIC;
    g_rbt_n = 0;
  }
  g_rbt_why = why;
  ++g_rbt_n;
  Serial.printf("REBOOT %s (#%lu)\n", text, (unsigned long)g_rbt_n);
  Serial.flush();
  delay(100);
  esp_restart();
}

// Сторож радио. 05.10.2026, №6 в эстафете: в 19:42:26 разом перестали приходить отчёты радио
// об отправке кадров ESP-NOW и уходить пакеты на сервер; Wi-Fi вскоре разорвался и больше не
// поднялся — 150 попыток за 7 минут, «4-way handshake timeout»: радио не передаёт вовсе, сторож
// Wi-Fi (переподключение) не помогает. Ожило только после перезапуска. Поэтому: кадры ESP-NOW
// отправляются, а отчётов радио о них нет 15 с подряд — или Wi-Fi нет 90 с подряд — перезапуск.
// Причина — в телеметрии после него: "rbt":[причина сброса чипа, 1 радио / 2 Wi-Fi, раз всего].
static void radio_watchdog(bool up) {
  static uint32_t tx_prev = 0, cb_prev = 0, mute_s = 0, down_s = 0;
  static group::Stats gs;
  group::snapshot(gs);
  const bool sending = gs.tx != tx_prev, reported = gs.tx_cb != cb_prev;
  tx_prev = gs.tx;
  cb_prev = gs.tx_cb;
  // отчёты радио хоть раз уже были: без ESP-NOW (не поднялся) перезапуск не поможет
  mute_s = sending && !reported && gs.tx_cb > 0 ? mute_s + 1 : 0;
  down_s = up ? 0 : down_s + 1;
  if (mute_s >= 15) reboot_for(RBT_RADIO, "radio: ESP-NOW frames sent, no reports for 15 s");
  if (down_s >= 90) reboot_for(RBT_WIFI, "wifi: no connection for 90 s");
}

static bool g_relay_cmd = false;      // команда пришла через посредника: подтверждение — ему (в кадре залпа), не серверу
static bool g_relay_ok = false;

static void send_ack(WiFiUDP& udp, unsigned long cid, bool ok, const char* err) {
  if (g_relay_cmd) { g_relay_ok = ok; return; }
  if (!g_srv_port) return;
  char b[220];
  int n = snprintf(b, sizeof b,
                   "{\"v\":2,\"type\":\"ack\",\"mac\":\"%s\",\"id\":%d,\"cid\":%lu,\"ok\":%d,\"err\":\"%s\"}",
                   agent::mac_str(), agent::device_id(), cid, ok ? 1 : 0, err);
  udp.beginPacket(g_srv_ip, g_srv_port);
  udp.write((const uint8_t*)b, n);
  udp.endPacket();
}

static GenConfig s_cur;   // последние принятые настройки (ядро 0)
static uint32_t  s_quiet_t0 = 0;   // когда пришла команда молчать, мс

// Статический акселерометр: короткий tel — связь, настройки, датчик; счёта нет.
static void build_tel_static(Out& o, uint32_t seq, uint32_t now, float temp, const agent::CoreLoad& load) {
  const GenConfig& c = s_cur;
  int8_t txq = 0;
  esp_wifi_get_max_tx_power(&txq);
  add_head(o, "tel", seq, now);
  add(o, ",\"rssi\":%d,\"temp\":%s,\"heap\":%lu,\"cpu0\":%.1f,\"cpu1\":%.1f,\"udpf\":%lu,\"wdisc\":%lu,\"wrsn\":%d,"
         "\"wrst\":%lu,\"sx\":%d",
      WiFi.RSSI(), temp_json(temp), (unsigned long)ESP.getFreeHeap(), load.busy0, load.busy1, (unsigned long)g_udp_fail,
      (unsigned long)g_wifi_disc, g_wifi_reason, (unsigned long)g_wifi_rst, sacc::paused() ? 1 : 0);
  add(o, ",\"rbt\":[%d,%lu,%lu],\"net\":%u", g_boot_rst, (unsigned long)g_boot_why, (unsigned long)g_rbt_n, g_net);
  add(o, ",\"udpe\":%d,\"cmd\":[%lu,%lu],\"heapmin\":%lu,\"hblk\":%lu,\"ps\":%lu,\"bcn\":[%lu,%lu,%lu]", g_udp_err,
      (unsigned long)g_cmd_rx, (unsigned long)g_cmd_rej, (unsigned long)ESP.getMinFreeHeap(),
      (unsigned long)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
      (unsigned long)(ESP.getFreePsram() / 1024), (unsigned long)g_bcn_n,
      (unsigned long)(g_bcn_t ? (now - g_bcn_t) / 1000 : 0), (unsigned long)g_bcn_rst);
  add(o, ",\"role\":%u,\"cid\":%lu,\"run\":%u,\"cpu\":%u,\"txp\":%u,\"txr\":%.2f,\"led\":%u,\"tp\":%u,\"tl\":%u,"
         "\"tq\":%u,\"tls\":%u,\"afs\":%u,\"avg\":%u",
      g_boot_role, (unsigned long)c.cid, c.run, c.cpu, c.txp, txq / 4.0f, c.led, c.tp, c.tl, c.tq, tl_now(), c.afs, c.avg);
  add(o, ",\"ota\":[%d,%d,\"%s\"]", ota::state(), ota::pending_verify() ? 1 : 0, ota::slot());
  if (g_boot_role == ROLE_M) {
    motor::add_tel(o);
#ifdef COIL_BMI
    coilBmi::telemetry(o);
#endif
#ifdef BMI_MOTOR_BRIDGE
    if (agent::device_id() == 10) {
      wheelBridge::telemetry(o);
      vl::clockStatus(o);
    }
#endif
  }
  else {
    sacc::add_tel(o);
    uint8_t run, sgc;                        // датчик-участник: [считает, номер настройки, простых, кандидатов, с с настройки, работа %]
    uint32_t cid;
    uint64_t pr, cand;
    int64_t ta;
    portENTER_CRITICAL(&g_mux);
    run = g_pub.cfg.run;
    cid = g_pub.cfg.cid;
    pr = g_pub.p.primes;
    cand = g_pub.p.cand;
    ta = g_pub.t_apply_us;
    portEXIT_CRITICAL(&g_mux);
    sgc = c.sg;
    add(o, ",\"sg\":[%u,%u,%lu,%llu,%llu,%.1f,%.1f]", sgc, run, (unsigned long)cid, pr, cand,
        ta ? (esp_timer_get_time() - ta) / 1e6 : 0.0, thermal::work() * 100.0f);
  }
  bat::add_tel(o);                                   // агент катушки: аккумуляторы катушки (INA219)
#ifdef BMI_MOTOR_BRIDGE
  if (g_boot_role == ROLE_M) wheelBridge::clockTelemetry(o);
#endif
  add(o, "}");
}

// Сейчас молчим? Молчание на tq секунд кончается само.
static uint8_t tl_now() {
  if (s_cur.tl != TL_QUIET) return s_cur.tl;
  if (s_cur.tq && millis() - s_quiet_t0 >= (uint32_t)s_cur.tq * 1000) return TL_NORMAL;
  return TL_QUIET;
}

// Мощность передатчика (Wi-Fi и ESP-NOW — одно радио), единица — 0,25 дБм.
static void apply_txp(uint8_t dbm) {
  int8_t want = (int8_t)(dbm * 4), have = 0;
  if (esp_wifi_get_max_tx_power(&have) == ESP_OK && have == want) return;
  esp_wifi_set_max_tx_power(want);
}

static void apply_config(const GenConfig& c) {
#ifdef RIM_TACH
  s_cur=c;
  g_pub.cfg=c;
  return;
#endif
  if (c.cpu != getCpuFrequencyMhz()) {         // до счёта по новым настройкам: замеры времени — уже на новой частоте
    setCpuFrequencyMhz(c.cpu);
    Serial.printf("CPU %lu MHz\n", (unsigned long)getCpuFrequencyMhz());
  }
  if (fixed_role(g_boot_role)) {               // статический или моторы: только мощность, телеметрия, режим датчика
    apply_txp(c.txp);
    if (g_boot_role == ROLE_S) {
      sacc::set(c.afs, c.avg);
      sacc::pause(c.sx);                       // опыт без наблюдения
      GenConfig gc = c;                        // датчик-участник: «каждый сам» из ГСЧ, без групп, журнала и рассеяния
      gc.role = ROLE_A;
      gc.mode = MODE_SOLO;
      gc.dc = 0;
      gc.src = SRC_RNG;
      gc.raw = 0;
      gc.det = 0;
      gc.nbg = 0;
      gc.ss = 0;
      gc.pl = 0;
      gc.run = c.run && c.sg ? 1 : 0;
      thermal::set_limit(c.tmax);
      portENTER_CRITICAL(&g_mux);
      g_new = gc;
      g_pending = true;
      g_pending_t = millis();
      portEXIT_CRITICAL(&g_mux);
    }
    if (g_boot_role == ROLE_M && c.vl && c.vm && !group::started()) group::begin();   // ведущий залпа: нужен ESP-NOW
    vl::configure(c, agent::device_id());      // фаза 3: общее время раздаёт ведущий (vm)
    if (c.tl == TL_QUIET && (s_cur.tl != TL_QUIET || c.tq != s_cur.tq)) s_quiet_t0 = millis();
    s_cur = c;
    s_cur.role = g_boot_role;
    return;
  }
  portENTER_CRITICAL(&g_mux);
  g_new = c;
  g_pending = true;
  g_pending_t = millis();
  portEXIT_CRITICAL(&g_mux);
  thermal::set_limit(c.tmax);
  apply_txp(c.txp);
  entropy_set_ping(c.ping);
  entropy_set_csi_filter(c.cf, c.bmac, c.has_bmac ? c.nbg : 0);
#ifdef WHEEL_TURNS
  turns::request(c);
#endif
  rim::set_radius(c.rmm);
  p3::configure(c);                            // окна невесомости: вкл/выкл, ширина, сдвиг, как читать датчик
  vl::configure(c, agent::device_id());        // цикл «лазер»: накачка, залп, баланс
  entropy_select(c.run && !c.p3 ? c.src : 0);           // стоим — CSI и пинг роутера 100/с не нужны (грели и шумели в эфире)
  group::set_alive_rate(c.hb);
  plog::configure(c.pl, c.cid);
  group::configure(c);
  if (c.tl == TL_QUIET && (s_cur.tl != TL_QUIET || c.tq != s_cur.tq)) s_quiet_t0 = millis();
  s_cur = c;
  // отсчёт шага: новая настройка со счётом — с нуля; та же (сменились параметры «на ходу») — продолжается; стоп — снят
  if (!c.run) s_step_cid = 0;
  else if (c.cid != s_step_cid) { s_step_cid = c.cid; s_step_t0 = millis(); }
}

// Wi-Fi: как в setup — только 802.11b/g (с 802.11n роутер отвечает кадрами, на которые чип строит CSI лишь
// в 25–60 % случаев), WPA, без сна радио (шум приёмника в генератор непрерывно, ESP-NOW не теряется).
static void wifi_begin() {
  WiFi.mode(WIFI_STA);
  esp_wifi_set_protocol(WIFI_IF_STA, WIFI_PROTOCOL_11B | WIFI_PROTOCOL_11G);
  WiFi.setMinSecurity(WIFI_AUTH_WPA_PSK);
  if (g_net && strlen(agent::wifi_ssid2())) WiFi.begin(agent::wifi_ssid2(), agent::wifi_pass2());
  else WiFi.begin(agent::wifi_ssid(), agent::wifi_pass());
  WiFi.setSleep(false);
}

static void net_switch(uint8_t to, const char* why) {
  g_net = to;
  Serial.printf("WIFI -> %s network (%s)\n", to ? "fallback" : "main", why);
  WiFi.disconnect();
  delay(100);
  wifi_begin();
  g_last_try = g_net_down = millis();
  g_bcn_t = millis();                           // тишина маяка на время переезда — не повод переподключаться
  if (to == 1) g_net_try = millis() - 8u * 60 * 1000;   // первая попытка вернуться на основную — через 2 мин
}

// Раз в секунду: нет связи 40 с — на другую сеть; на запасной через 2 мин, потом раз в 10 мин, стоя, — попробовать основную.
static void net_tick(uint32_t now) {
  if (s_radio_off || s_gw_off || !strlen(agent::wifi_ssid2())) return;
  if (WiFi.status() == WL_CONNECTED) {
    g_net_down = 0;
    if (g_net == 1 && !s_cur.run && now - g_net_try > 10u * 60 * 1000) {
      g_net_try = now;
      net_switch(0, "retry main");
    }
    return;
  }
  if (!g_net_down) g_net_down = now;
  else if (now - g_net_down > 40000) net_switch(g_net ^ 1, "no connection 40 s");
}

// Через посредника (gw). Уйти с роутера можно, только пока слышен ведущий: метка времени пришла не раньше gt секунд
// назад. Пропали метки, сменилась настройка, началась прошивка — агент сам возвращается на роутер, поэтому плату
// на вращающемся колесе не потерять: достаточно остановить ведущего. ESP-NOW остаётся на канале роутера.
static void gw_tick() {
  const GenConfig& c = s_cur;
  const bool cfg = c.gw && c.vl && !c.vm && c.run && c.role == ROLE_A;
  const bool busy = s_radio_off || ota::state() == 1 || g_pending;
  const bool heard = vl::sync_age_ms() < (uint32_t)c.gt * 1000u;
  if (!s_gw_off) {
    if (!cfg || busy || !heard || WiFi.status() != WL_CONNECTED) return;
    s_gw_ch = (uint8_t)WiFi.channel();
    s_gw_off = true;
    s_gw_t0 = millis();
    ++s_gw_n;
    WiFi.disconnect(false, false);                 // драйвер и ESP-NOW живы, связи с роутером нет
    delay(50);
    if (s_gw_ch) esp_wifi_set_channel(s_gw_ch, WIFI_SECOND_CHAN_NONE);
    Serial.printf("GW leave router, ch=%u cid=%lu\n", s_gw_ch, (unsigned long)c.cid);
    return;
  }
  const bool must = s_radio_off || ota::state() == 1;     // приём новой настройки (g_pending) — не повод возвращаться
  if (cfg && !must && heard) return;
  s_gw_why = !cfg ? 2 : must ? 3 : 1;
  s_gw_s = (millis() - s_gw_t0) / 1000;
  s_gw_off = false;
  wifi_begin();
  g_bcn_t = millis();                              // тишина маяка без роутера — не повод переподключаться
  g_last_try = millis();
  Serial.printf("GW back to router after %lu s, why=%u\n", (unsigned long)s_gw_s, s_gw_why);
}

// Эфир шагу нужен: группа или сет B (ESP-NOW), шум из эфира (CSI, обратный) или пинг роутера без CSI (cf 3).
static bool step_needs_radio(const GenConfig& c) {
  return c.mode != MODE_SOLO || c.role != ROLE_A || c.nbg > 0 || (c.src & (SRC_CSI | SRC_BC)) || c.cf == 3;
}

// Радио на шаге: выключить Wi-Fi целиком (драйвер стоит, кадров нет) или поднять обратно.
static void radio_set(bool off) {
  if (off == s_radio_off) return;
  s_radio_off = off;
  if (off) {
    s_radio_t0 = millis();
    group::radio_pause(true);
    WiFi.disconnect(true, false);
    WiFi.mode(WIFI_OFF);
    Serial.printf("RADIO off for step cid=%lu\n", (unsigned long)s_step_cid);
    return;
  }
  s_radio_off_s = (millis() - s_radio_t0) / 1000;
  wifi_begin();
  group::radio_pause(false);
  g_bcn_t = millis();                           // тишина маяка за время без радио — не повод переподключаться
  g_last_try = millis();
  Serial.printf("RADIO on after %lu s\n", (unsigned long)s_radio_off_s);
}

// ---------- отрезки шага (seg) ----------
// Сервер меняет поле каждые seg секунд, а плата молчит — счётчики на каждой границе k·seg с начала шага она снимает
// сама (по своим часам). После шага таблица уходит пакетами "seg" (трижды — это UDP), с новым шагом забывается:
// во время опыта — ни одного пакета.
struct SegSnap { uint32_t ms; uint64_t cand, tdr, pr; uint64_t e[SI_N][4]; uint64_t qb[4]; int16_t t10; uint16_t w10;
                 int8_t ts; };   // e: единиц, всего, совпало, пар; qb: биты простых — свободных, единиц, пар, совпало;
                                 // t10 — кристалл, 0,1 °C; w10 — доля работы, 0,1 %; ts — ступень сторожа тепла
static volatile float s_temp_now = NAN;             // последний замер кристалла (раз в секунду) — в таблицу отрезков
static const int SEG_MAX = 64;
static SegSnap*  s_seg = nullptr;                   // в PSRAM, при первом шаге с отрезками
static int       s_seg_n = 0, s_seg_tx = 0;
static uint32_t  s_seg_cid = 0, s_seg_tx_t = 0, s_seg_seq = 0;

static void seg_take(uint32_t now, bool zero) {
  if (!s_seg) s_seg = (SegSnap*)big_alloc(SEG_MAX * sizeof(SegSnap));
  if (s_seg_n >= SEG_MAX) return;
  SegSnap& q = s_seg[s_seg_n++];
  memset(&q, 0, sizeof q);
  q.ms = zero ? s_step_t0 : now;
  if (zero) return;                                 // начало шага: счёт с нуля (ядро счёта могло ещё не сбросить)
  static group::Stats gs;
  group::snapshot(gs);
  portENTER_CRITICAL(&g_mux);
  q.cand = g_pub.p.cand;
  q.tdr = g_pub.p.td_rej;
  q.pr = g_pub.p.primes;
  q.qb[0] = g_pub.p.qn;
  q.qb[1] = g_pub.p.qo;
  q.qb[2] = g_pub.p.qp;
  q.qb[3] = g_pub.p.qs;
  q.t10 = isnan(s_temp_now) ? INT16_MIN : (int16_t)lroundf(s_temp_now * 10.0f);
  q.w10 = (uint16_t)lroundf(thermal::work() * 1000.0f);
  q.ts = (int8_t)thermal::state();
  for (int i = 0; i < SI_N; ++i) {
    const SourceStats& s = g_pub.e.s[i];
    q.e[i][0] = s.ones;
    q.e[i][1] = s.total;
    q.e[i][2] = s.same;
    q.e[i][3] = s.pairs;
  }
  portEXIT_CRITICAL(&g_mux);
  q.cand += gs.sv_cand;                             // отсев ядром связи в эстафете и каскаде — как в tel
  q.tdr += gs.sv_tdr;
}

static void seg_tick(uint32_t now) {
  if (!s_step_cid || !s_cur.seg || !s_cur.dur) return;
  if (s_seg_cid != s_step_cid) {                    // новый шаг — таблица прошлого забывается
    s_seg_cid = s_step_cid;
    s_seg_n = s_seg_tx = 0;
    seg_take(now, true);
  }
  if (s_seg_n < SEG_MAX && now - s_step_t0 >= (uint32_t)s_seg_n * s_cur.seg * 1000) seg_take(now, false);
}

static void seg_send(WiFiUDP& udp, Out& out, uint32_t now) {
  if (!s_seg_n || s_seg_cid != s_done_cid || s_seg_tx >= 3 || now - s_seg_tx_t < 1000) return;
  for (int i0 = 0; i0 < s_seg_n; i0 += 4) {
    out.n = 0;
    out.over = false;
    add_head(out, "seg", s_seg_seq++, now);
    add(out, ",\"cid\":%lu,\"seg\":%u,\"i0\":%d,\"n\":%d,\"r\":[", (unsigned long)s_seg_cid, s_cur.seg, i0, s_seg_n);
    for (int i = i0; i < i0 + 4 && i < s_seg_n; ++i) {
      const SegSnap& q = s_seg[i];
      add(out, "%s[%lu,%llu,%llu,%llu,[", i > i0 ? "," : "", (unsigned long)q.ms, q.cand, q.tdr, q.pr);
      bool first = true;
      for (int k = 0; k < SI_N; ++k) {
        if (!s_seg[s_seg_n - 1].e[k][1]) continue;       // источник на шаге не брали
        add(out, "%s[%d,%llu,%llu,%llu,%llu]", first ? "" : ",", k, q.e[k][0], q.e[k][1], q.e[k][2], q.e[k][3]);
        first = false;
      }
      add(out, "],[%llu,%llu,%llu,%llu],[%d,%u,%d]]", q.qb[0], q.qb[1], q.qb[2], q.qb[3],   // биты простых — платой;
          q.t10, q.w10, q.ts);                                                           // тепло и торможение
    }
    add(out, "]}");
    if (!out.over) send_out(udp, out);
  }
  ++s_seg_tx;
  s_seg_tx_t = now;
}

// Раз в секунду: пора ли выключить радио (шаг начался, настройка подтверждена телеметрией, эфир не нужен)
// и не кончился ли шаг (dur): тогда стоп с теми же настройками, телеметрия обычная, радио обратно, итоги в tel.
static void step_tick(uint32_t now) {
  if (s_step_cid && s_cur.dur && now - s_step_t0 >= (uint32_t)s_cur.dur * 1000) {
    GenConfig c = s_cur;
    c.run = 0;
    c.tl = TL_NORMAL;
    c.tq = 0;
    if (s_cur.seg && s_seg_cid == s_step_cid && s_seg_n && now - s_seg[s_seg_n - 1].ms > 500)
      seg_take(now, false);                       // конец шага — последняя граница
    s_done_cid = s_step_cid;
    Serial.printf("STEP done cid=%lu after %lu s\n", (unsigned long)s_step_cid, (unsigned long)((now - s_step_t0) / 1000));
    apply_config(c);                            // как команда «стоп» с тем же номером: счётчики замирают
    radio_set(false);
    return;
  }
  if (s_step_cid && s_cur.dur && s_cur.ro && !s_radio_off && !step_needs_radio(s_cur) && !g_pending &&
      ota::state() != 1 && now - s_step_t0 >= 2u * s_cur.tp + 500)   // две телеметрии с новым номером уже ушли
    radio_set(true);
}

static void handle_cmd(char* line, IPAddress from, WiFiUDP& udp) {
  for (char* p = line; *p; ++p)
    if (*p == '\r' || *p == '\n') { *p = 0; break; }
  ++g_cmd_rx;
  if (g_srv_port && !srv_known(from, millis())) {    // команды только от своего сервера (любой его адрес с маяком)
    ++g_cmd_rej;
    Serial.printf("CMD rejected from %s (server %s): %.40s\n", from.toString().c_str(), g_srv_ip.toString().c_str(), line);
    return;
  }
#ifdef BMI_STATIC4
  if(g_srv_port && p3::staticAck(line))return;
#endif
#if defined(BMI_WINDOWS) || defined(BMI_CAL_AIR)
#ifdef BMI_CAL_AIR
  if(!strncmp(line,"BCISO ",6) && (!s_cur.has_gmac || !s_cur.run || s_cur.vl!=2 ||
     (s_cur.ng!=6 && s_cur.ng!=12) || s_cur.vm!=(s_cur.grp[0]==agent::device_id())))return;
#endif
  if(g_srv_port && p3::windowCommand(line,agent::device_id()))return;
#endif
#ifdef BMI_MOTOR_BRIDGE
  if (!strncmp(line, "BCLOCK ", 7)) {
    if (g_srv_port && g_boot_role == ROLE_M && agent::device_id() == 10) {
      const bool ok = vl::clockCommand(line);
      send_ack(udp, s_cur.cid, ok, ok ? "clock" : "clock unavailable");
    }
    return;
  }
  if (!strncmp(line, "BWM1 ", 5) || !strncmp(line, "BWM2 ", 5)) {
    if (g_srv_port && g_boot_role == ROLE_M && agent::device_id() == 10) {
      bool ok = wheelBridge::command(line, uint32_t(from));
      send_ack(udp, s_cur.cid, ok, ok ? "bwm" : "bwm unavailable or invalid");
    }
    return;
  }
#endif
  if (strncmp(line, "REBOOT", 6) == 0 && fixed_role(g_boot_role) && g_boot_role == ROLE_M) {   // плата моторов/катушки
    Serial.println("CMD REBOOT");                   // зависла (06.11: мост «ведёт», колесо стоит) — перезапуск по команде
    if (g_boot_role == ROLE_M) motor::stop();
    delay(200);
    ESP.restart();
  }
  if (strncmp(line, "NS", 2) == 0 && (line[2] == ' ' || line[2] == 0)) {   // источник шума: NS <маска> | NS off (08.11)
    const char* a = line + 2;                        // без ответа: в тишине плата не шлёт ни кадра; проверка — по таблице
    while (*a == ' ') ++a;                           // отрезков (счётчики сырья по источникам)
    if (strncmp(a, "off", 3) == 0) { g_ns_override = -1; return; }
    const long m = strtol(a, nullptr, 10);
    if (m > 0 && m <= 255 && !(m & SRC_CSI)) g_ns_override = (int16_t)m;   // CSI — нужен пинг роутера, в тишине нельзя
    return;
  }
  if (strncmp(line, "WS", 2) == 0 && (line[2] == ' ' || line[2] == 0)) {   // шум колеса: WS <колесо 0..9> [что] | WS off (09.11)
    const char* a = line + 2;                        // свой датчик обода — всем платам колеса, поток колеса — в свой шум
    while (*a == ' ') ++a;                           // (SRC_ACC / SRC_MAG); колесо 0 — не раздавать; что: 1 время отсчёта,
    char* e = nullptr;                               // 2 температура (3 — оба); без ответа — проверка по полю ws в tel
    const long t = strncmp(a, "off", 3) == 0 ? 0 : strtol(a, &e, 10);
    const long sel = e && *e ? strtol(e, nullptr, 10) : 0;
    if (t >= 0 && t <= 9 && sel >= 0 && sel <= 3) group::share((uint8_t)t, (uint8_t)sel);
    return;
  }
  if (strncmp(line, "INFOLEN", 7) == 0) {            // сколько байт информации лежит: ответ в ack
    char msg[32];
    snprintf(msg, sizeof msg, "info len=%lu", (unsigned long)entropy_info_len());
    send_ack(udp, s_cur.cid, true, msg);
    return;
  }
  if (strncmp(line, "INFO", 4) == 0) {               // «информация» в шум (07.11): INFO clr | on | off | <смещение> <hex>
    const char* a = line + 4;
    while (*a == ' ') ++a;
    if (strncmp(a, "clr", 3) == 0) { entropy_info_clear(); send_ack(udp, s_cur.cid, true, "info clr"); return; }
    if (strncmp(a, "on", 2) == 0) { entropy_info_on(true); send_ack(udp, s_cur.cid, true, "info on"); return; }
    if (strncmp(a, "off", 3) == 0) { entropy_info_on(false); send_ack(udp, s_cur.cid, true, "info off"); return; }
    char* end = nullptr;
    const unsigned long off = strtoul(a, &end, 10);
    if (end && *end == ' ') {
      static uint8_t buf[720];
      size_t n = 0;
      for (const char* h = end + 1; h[0] && h[1] && n < sizeof buf; h += 2) {
        char hx[3] = {h[0], h[1], 0};
        buf[n++] = (uint8_t)strtoul(hx, nullptr, 16);
      }
      const bool ok = entropy_info_put((uint32_t)off, buf, n);
      if (!ok) send_ack(udp, s_cur.cid, false, "info: не влезло");
      return;                                        // подтверждение на каждый кусок не шлём — сервер проверит длину
    }
    send_ack(udp, s_cur.cid, false, "info: что?");
    return;
  }
#ifdef BMI_SIM
  if(strncmp(line,"NUMBER ",7)==0){
    unsigned id,enable;char extra;
    if(sscanf(line+7,"%u %u %c",&id,&enable,&extra)!=2 ||
       id!=unsigned(agent::device_id()) || enable>1)return;
    g_ident_until=0;
    agent::led_quiet(false);
    uint32_t epoch=millis()+2000;
    __atomic_store_n(&g_number_epoch,enable?(epoch?epoch:1u):0u,__ATOMIC_RELEASE);
    send_ack(udp,s_cur.cid,true,enable?"number":"number off");
    return;
  }
#endif
  if (strncmp(line, "IDENT", 5) == 0) {              // найти плату: IDENT s=секунд — светодиод мигает, видно, какая это (0 — перестать)
#ifdef BMI_SIM
    __atomic_store_n(&g_number_epoch,0u,__ATOMIC_RELEASE);
#endif
    const char* sp = strstr(line, "s=");
    unsigned long secs = sp ? strtoul(sp + 2, nullptr, 10) : 20;
    if (secs > 120) secs = 120;
    g_ident_until = secs ? millis() + secs * 1000 : 0;
    if (!secs) agent::led_quiet(false);
    Serial.printf("CMD IDENT %lu\n", secs);
    send_ack(udp, s_cur.cid, true, "ident");
    return;
  }
  if (strncmp(line, "MOT", 3) == 0) {                // моторы: MOT a=‰ b=‰ r=разгон w=сторож (только роль M)
    if (g_boot_role != ROLE_M) {
      send_ack(udp, s_cur.cid, false, "not motor");
      return;
    }
    motor::command(line + 3);
    send_ack(udp, s_cur.cid, true, "mot");
    return;
  }
  if (strncmp(line, "REST", 4) == 0 || strncmp(line, "BACK", 4) == 0) {   // отдых по очереди: REST s=секунд / BACK
    const char* sp = strstr(line, "s=");
    const unsigned long secs = line[0] == 'R' && sp ? strtoul(sp + 2, nullptr, 10) : 0;
    group::rest((uint16_t)(secs > 600 ? 600 : secs));
    Serial.printf("CMD %s %lu\n", line[0] == 'R' ? "REST" : "BACK", secs);
    send_ack(udp, s_cur.cid, true, line[0] == 'R' ? "rest" : "back");
    return;
  }
  if (strncmp(line, "OTA ", 4) == 0) {               // прошивка по Wi-Fi: OTA url=… md5=… len=… ver=… t=… sig=…
    char url[160] = "", md5[33] = "", ver[40] = "", sig[65] = "";
    unsigned long len = 0, t = 0;
    char* save = nullptr;
    for (char* tok = strtok_r(line + 4, " ", &save); tok; tok = strtok_r(nullptr, " ", &save)) {
      if (!strncmp(tok, "url=", 4)) strlcpy(url, tok + 4, sizeof url);
      else if (!strncmp(tok, "md5=", 4)) strlcpy(md5, tok + 4, sizeof md5);
      else if (!strncmp(tok, "len=", 4)) len = strtoul(tok + 4, nullptr, 10);
      else if (!strncmp(tok, "ver=", 4)) strlcpy(ver, tok + 4, sizeof ver);
      else if (!strncmp(tok, "t=", 2)) t = strtoul(tok + 2, nullptr, 10);
      else if (!strncmp(tok, "sig=", 4)) strlcpy(sig, tok + 4, sizeof sig);
    }
    const char* why = ota::start(url, md5, (uint32_t)len, ver, (uint32_t)t, sig);
    if (!why) {                                      // стоять: счёт и ESP-NOW загрузке не мешают
      GenConfig c = s_cur;
      c.run = 0;
      apply_config(c);
    }
    Serial.printf("OTA %s -> %s\n", ver, why ? why : "start");
    send_ack(udp, 0, why == nullptr, why ? why : "ota");
    return;
  }
  if (strncmp(line, "RLY ", 4) == 0) {               // посреднику: передать участнику залпа его настройку — RLY to=<№> CFG …
    const char* tp = strstr(line, "to=");
    const char* body = strstr(line, " CFG ");
    const bool ok = s_cur.vl && s_cur.vm && tp && body && vl::relay((uint8_t)strtoul(tp + 3, nullptr, 10), body + 1);
    send_ack(udp, s_cur.cid, ok, ok ? "rly" : "rly: not master or queue full");
    return;
  }
  const char* cp = strstr(line, "cid=");
  unsigned long cid = cp ? strtoul(cp + 4, nullptr, 10) : 0;
  char err[48];
  GenConfig c;
  bool ok = parse_config(line, s_cur, c, err, sizeof err);
#if defined(BMI_STATIC4) || defined(RIM_TACH)
  if(ok && (c.role!=ROLE_A || c.run || c.mode || c.vl || c.p3)){
    ok=false;snprintf(err,sizeof err,"static witness only");
  }
#endif
#ifdef WHEEL_TURNS
  if (ok && c.rb && c.run && c.cid==s_cur.cid && !same_work(c,s_cur)) {
    ok=false; snprintf(err,sizeof err,"turns: new cid required");
  }
  if (ok && c.rb && c.run && (g_boot_role!=ROLE_A || !rim::raw_available() || !turns::init())) {
    ok=false; snprintf(err,sizeof err,"turns: need role A, ICM FIFO, PSRAM");
  }
#endif
  if (ok && c.role != g_boot_role && (fixed_role(c.role) || fixed_role(g_boot_role))) {   // в/из S или M: с новой ролью заново
    if (g_boot_role == ROLE_M) motor::stop();
    nvs_set_role(c.role);
    Serial.printf("CMD %s -> role %u, restart\n", line, c.role);
    send_ack(udp, cid, true, "restart");
    delay(300);
    ESP.restart();
  }
  if (ok && c.mode == MODE_GROUP && c.role == ROLE_A) {   // есть ли агент в списке группы (сет B в ней не бывает)
    bool in = false;
    for (int i = 0; i < c.ng && !in; ++i)
      in = c.has_gmac ? memcmp(c.gmac[i], agent::mac_bytes(), 6) == 0
                      : c.grp[i] == agent::device_id() && agent::device_id() > 0;
    if (!in) {
      ok = false;
      snprintf(err, sizeof err, "not in group");
    }
  }
  // Новый номер — новые настройки. Тот же номер — повтор; если в нём другие
  // параметры «на ходу» (мощность, пинг, предел…), применить их без сброса счёта.
  if (ok && (c.cid != s_cur.cid || soft_differs(c, s_cur))) apply_config(c);
  Serial.printf("CMD %s -> %s %s\n", line, ok ? "ok" : "rejected", err);
  send_ack(udp, cid, ok, err);
}

#if defined(MPU_TUNE18) || defined(BMI25_CADENCE) || defined(BMI25_FOUR)
namespace p3 { extern uint32_t quietUntil18; }
#endif
static void comms_task(void*) {
  WiFiUDP udp, beacon, cmd;
  beacon.begin(BEACON_PORT);
  cmd.begin(CMD_PORT);
  static Out out;
  uint32_t next = millis() + 1000, next_s = millis() + 1000, seq = 0;
  uint32_t acc_seq = 0, acc_last = 0, prm_seq = 0, prm_last = 0;
  uint32_t led_off_at = 0;                              // когда погасить вспышку телеметрии (мс)
  float temp = agent::chip_temp();
  uint64_t last_cand = 0, last_pr = 0;
  const bool fixed = fixed_role(g_boot_role);          // статический акселерометр или моторы: счёта нет

#ifdef DBG_HANG
  Serial.println("DBG comms start");
  uint32_t dbg_t = 0, dbg_n = 0;
#endif
  for (;;) {
#ifdef BMI_CAL_AIR
    static bool detached=false;
    static uint32_t drainStart=0,drainTick=0,rejoinTick=0;
    if(p3::isolationDue()){
      if(!detached){
        group::isolateRim(s_cur);
        uint8_t channel=WiFi.channel();
        WiFi.setAutoReconnect(false);
        esp_wifi_disconnect();
        delay(60);
        esp_wifi_set_channel(channel,WIFI_SECOND_CHAN_NONE);
        detached=true;
      }
      const uint32_t tick=millis();
      if(int32_t(tick-next_s)>=0){
        next_s=tick+1000;
        temp=agent::chip_temp();
        p3::captureTemperature(temp,tick);
        thermal::update(temp);
      }
      delay(5);
      continue;
    }
    // Stay silent through the final radio deadline. After it, retain PSRAM
    // and service only the archive protocol until the last page is ACKed.
    if(detached){
      const uint32_t tick=millis();
      if(!drainStart){
        p3::beginUpload();
        drainStart=rejoinTick=tick;
        WiFi.setAutoReconnect(true);
        esp_wifi_connect();
      }
      if(p3::uploadDone() || tick-drainStart>=120000){ESP.restart();continue;}
      if(WiFi.status()!=WL_CONNECTED){
        if(tick-rejoinTick>=5000){rejoinTick=tick;esp_wifi_connect();}
      }else if(g_srv_port){
        if(cmd.parsePacket()>0){
          char ack[96]={};
          cmd.read((uint8_t*)ack,sizeof ack-1);
          if(cmd.remoteIP()==g_srv_ip && !strncmp(ack,"BCACK ",6))
            p3::windowCommand(ack,agent::device_id());
        }
        if(tick-drainTick>=20){
          drainTick=tick;
          out.n=0;out.over=false;
          add_head(out,"bxyz",seq,tick);
          if(p3::capturePage(out,tick)){add(out,"}");if(!out.over)send_out(udp,out);}
        }
      }
      delay(2);
      continue;
    }
#endif
#ifdef DBG_HANG
    ++dbg_n;
    if (millis() - dbg_t > 2000) { dbg_t = millis(); Serial.printf("DBG comms alive n=%lu srv=%u heap=%u\n", (unsigned long)dbg_n, g_srv_port, ESP.getFreeHeap()); }
#endif
#if defined(MPU_TUNE18) || defined(BMI25_CADENCE) || defined(BMI25_FOUR)
    // Bench only. Keep application telemetry outside the four adjacent gates.
    uint32_t remaining=__atomic_load_n(&p3::quietUntil18,__ATOMIC_ACQUIRE)-micros();
    if(remaining>0 && remaining<330000){vTaskDelay(1);continue;}
#endif
#ifdef BMI_MOTOR_BRIDGE
    if (g_boot_role == ROLE_M && agent::device_id()==10) vl::clockTick();
#endif
    int n = beacon.parsePacket();
    if (n > 0) {
      char b[32] = {0};
      beacon.read(b, sizeof b - 1);
      if (strncmp(b, "W2SRV ", 6) == 0) {
        IPAddress ip = beacon.remoteIP();
        uint16_t port = atoi(b + 6);
        if (ip != g_srv_ip || port != g_srv_port)
          Serial.printf("SRV found %s:%u (beacon)\n", ip.toString().c_str(), port);
        g_srv_ip = ip;
        g_srv_port = port;
        srv_note(ip, millis());
        ++g_bcn_n;
        g_bcn_t = millis();
      }
    }

    n = cmd.parsePacket();
    if (n > 0) {
      static char line[1280];          // два списка по 16 MAC
      memset(line, 0, sizeof line);
      cmd.read((uint8_t*)line, sizeof line - 1);
      handle_cmd(line, cmd.remoteIP(), udp);
    }
    {                                    // настройка, пришедшая через посредника (плата без роутера)
      static char rline[1280];
      uint16_t rseq = 0;
      if (!fixed && vl::relay_take(rline, sizeof rline, rseq)) {
        if (strncmp(rline, "CFG ", 4) == 0) {          // через эфир — только настройки
          g_relay_cmd = true;
          g_relay_ok = false;
          handle_cmd(rline, g_srv_ip, udp);
          g_relay_cmd = false;
          vl::relay_result(rseq, g_relay_ok);
        } else {
          vl::relay_result(rseq, false);
        }
      }
    }
    // посредник (ведущий залпа): отчёт о кончившемся залпе — состояния участников и их находки — серверу
    if (WiFi.status() == WL_CONNECTED && g_srv_port && vl::air_ok()) {   // по попаданиям — в запасе щели
      if (const vl::Report* r = vl::report_take()) {
        static uint32_t vp_seq = 0;
        const uint32_t tnow = millis();
        for (int s = 0, part = 0; s < MAX_GROUP || part == 0; ++part) {     // состояния — по 8 в пакете, первый — всегда
          out.n = 0;
          out.over = false;
          add_head(out, "vp", vp_seq++, tnow);
          add(out, ",\"cid\":%lu,\"cyc\":%lu,\"kind\":%u,\"bal\":%u,\"ns\":%u,\"h\":[%u,%u,%u],\"rev\":%u,\"nf\":%u,\"rl\":%lu",
              (unsigned long)r->cid, (unsigned long)r->cyc, r->kind, r->bal, r->nslots, r->heard[0], r->heard[1],
              r->heard[2], r->rev_ms, r->nf, (unsigned long)vl::report_lost());
          if (r->pm && part == 0) {        // по попаданиям: обороты и фаза колёс, кто что прислал ведущему за отчёт
            float perr = 0;
            int trim = 0;
            const bool lk = motor::phase_info(perr, trim);
            add(out, ",\"pm\":1,\"tms\":%u,\"pw\":[%u,%u,%d,%u,%u,%d,%d,%d]", r->t_ms, r->rpm100[0], r->rpm100[1], (int)r->d12_10,
                r->nmk[0], r->nmk[1], lk ? 1 : 0, (int)lroundf(perr * 10.0f), trim);
            add(out, ",\"ph\":[");
            for (int q = 0, k2 = 0; q < r->nslots && q < MAX_GROUP; ++q)
              if (r->p_heard[q] || r->t_heard[q]) add(out, "%s[%d,%u,%u]", k2++ ? "," : "", q, r->p_heard[q], r->t_heard[q]);
            add(out, "]");
          }
          add(out, ",\"st\":[");
          int k = 0;
          for (; s < MAX_GROUP && k < 8; ++s) {
            if (!(r->st_mask >> s & 1)) continue;
            const vl::Status& x = r->st[s];
            add(out, "%s[%u,%d,%lu,%u,%u,%d,%u,%u,%lu,%lu,%lu,%u,%u,%lu,%lu,%d,%d,%u,%u,%u,%u,%u,%u,%u]", k ? "," : "",
                r->st_id[s], s, (unsigned long)x.cid, x.rseq, x.rok, (int)x.temp, x.mv, x.heap_k, (unsigned long)x.primes,
                (unsigned long)x.cands, (unsigned long)x.wins, x.drop, x.serr, (unsigned long)x.vol,
                (unsigned long)x.bal, (int)x.rssi, (int)r->st_rssi[s], x.flags, x.emit, x.pfx, x.ptrig, x.ptx, x.pskip,
                x.pheard);
            ++k;
          }
          add(out, "]}");
          if (!out.over) send_out(udp, out);
        }
        for (int s = 0;;) {                                                // ось колеса участников вокруг прошлого залпа — по 3 в пакете
          while (s < MAX_GROUP && !(r->ax_mask >> s & 1)) ++s;
          if (s >= MAX_GROUP) break;
          out.n = 0;
          out.over = false;
          add_head(out, "vp", vp_seq++, tnow);
          add(out, ",\"cid\":%lu,\"cyc\":%lu,\"kind\":%u,\"ax\":[", (unsigned long)r->cid, (unsigned long)r->cyc, r->kind);
          for (int k = 0; s < MAX_GROUP && k < 3; ++s) {
            if (!(r->ax_mask >> s & 1)) continue;
            const vl::AxRow& x = r->ax[s];
            add(out, "%s[%u,%lu,[", k ? "," : "", r->st_id[s], (unsigned long)x.cyc);
            for (int j = 0; j < vl::AX_N; ++j) {
              if (x.s[j] == rim::AX_NONE) add(out, "%snull", j ? "," : "");
              else add(out, "%s%d", j ? "," : "", (int)x.s[j]);
            }
            add(out, "]]");
            ++k;
          }
          add(out, "]}");
          if (!out.over) send_out(udp, out);
        }
        for (int i = 0; i < r->nf;) {                                        // находки — по 14 в пакете
          out.n = 0;
          out.over = false;
          add_head(out, "vp", vp_seq++, tnow);
          add(out, ",\"cid\":%lu,\"cyc\":%lu,\"kind\":%u,\"f\":[", (unsigned long)r->cid, (unsigned long)r->cyc, r->kind);
          for (int k = 0; i < r->nf && k < 14; ++i, ++k) {
            const vl::RepFind& f = r->at(i);
            char hx[65];
            for (int b = 0; b < 32; ++b) snprintf(hx + 2 * b, 3, "%02X", f.num[b]);
            add(out, "%s[%u,%u,%u,\"%s\"]", k ? "," : "", f.author, f.sensor, f.dt_ms, hx);
          }
          add(out, "]}");
          if (out.over || !send_out(udp, out)) break;
        }
        vl::report_done();
      }
    }

    if (!fixed) entropy_pump();

    uint32_t now = millis();
#ifdef BMI_STATIC4
    static uint32_t staticTick,staticSeq;
    if(now-staticTick>=10 && g_srv_port && WiFi.status()==WL_CONNECTED && tl_now()!=TL_QUIET){
      staticTick=now;
      out.n=0;out.over=false;add_head(out,"s4xyz",staticSeq,now);
      if(p3::staticPage(out,now)){
        add(out,"}");
        if(!out.over && send_out(udp,out))staticSeq++;
      }
    }
#endif
#ifdef BMI_CAL_AIR
    static uint32_t captureTick=0;
    static uint32_t mlxSeq=0;
    if (!fixed && rimMlx::pending && uxQueueMessagesWaiting(rimMlx::pending) &&
        g_srv_port && WiFi.status()==WL_CONNECTED && tl_now()!=TL_QUIET && vl::air_ok()) {
      rimMlx::Reading r;
      if (xQueueReceive(rimMlx::pending,&r,0)==pdTRUE && now-r.at<5000) {
        const auto& m=r.sample;
        out.n=0;out.over=false;
        add_head(out,"rmag",mlxSeq++,now);
        add(out,",\"at\":%lu,\"addr\":%u,\"gain\":%u,\"raw\":[%d,%d,%d],"
                "\"ut\":[%.3f,%.3f,%.3f],\"temp\":%.2f}",
            (unsigned long)r.at,r.address,m.gain,m.raw[0],m.raw[1],m.raw[2],
            m.b[0],m.b[1],m.b[2],m.temp);
        if (!out.over) send_out(udp,out);
      }
    }
    if(now-captureTick>=25 && g_srv_port && WiFi.status()==WL_CONNECTED && tl_now()!=TL_QUIET && vl::air_ok()){
      captureTick=now;
      out.n=0;out.over=false;
      add_head(out,"bxyz",seq,now);
      if(p3::capturePage(out,now)){add(out,"}");if(!out.over)send_out(udp,out);}
    }
#endif
    if (!fixed) seg_tick(now);                 // отрезки шага: снимок счётчиков на границе
    // статический: отсчёты — как только набрался пакет (или не реже 0,3 с), не больше двух пакетов за проход
    if (fixed && WiFi.status() == WL_CONNECTED && g_srv_port && tl_now() != TL_QUIET) {
      for (int k = 0; k < 2; ++k) {
        const uint32_t w = sacc::pending();
        if (!w || (w < (uint32_t)sacc::PER_PACKET && now - acc_last < 300)) break;
        out.n = 0;
        out.over = false;
        add_head(out, "acc", acc_seq, now);
        const int n = sacc::build_acc(out);
        add(out, "}");
        if (!n || out.over || !send_out(udp, out)) break;
        sacc::commit(n);
        ++acc_seq;
        acc_last = now;
      }
    }
    // журнал простых: пакет, как набралось 8 простых или прошло 250 мс
    if (!fixed && WiFi.status() == WL_CONNECTED && g_srv_port && tl_now() != TL_QUIET && vl::air_ok() && plog::pending() &&
        (plog::pending() >= 8 || now - prm_last >= 250)) {
      out.n = 0;
      out.over = false;
      add_head(out, "prm", prm_seq, now);
      add(out, ",\"cid\":%lu,\"bits\":%u,\"lost\":%lu,\"p\":[", (unsigned long)s_cur.cid, s_cur.bits,
          (unsigned long)plog::lost());
      const int n = plog::build(out);
      add(out, "]}");
      if (n && !out.over && send_out(udp, out)) plog::commit(n);
      ++prm_seq;
      prm_last = now;
    }
    if ((int32_t)(now - next_s) >= 0) {                      // раз в секунду, независимо от телеметрии
      next_s += 1000;
      if ((int32_t)(now - next_s) > 2000) next_s = now + 1000;
      temp = agent::chip_temp();
      s_temp_now = temp;
#ifdef BMI_MOTOR_BRIDGE
      if (g_boot_role == ROLE_M) wheelBridge::clockTemperature(temp,micros());
#endif
#ifdef BMI_DUAL
      p3::clockTemperature(temp,micros());
#endif
#ifdef BMI_CAL_AIR
      p3::captureTemperature(temp,now);
#endif
      thermal::update(temp);                                 // предел температуры кристалла
      if (!fixed) group::set_alive_info(temp, s_cur.run);    // в свой пульс соседям
      const bool up1 = WiFi.status() == WL_CONNECTED;
      if (up1) apply_txp(s_cur.txp);                         // после переподключения Wi-Fi — снова своя мощность
      wifi_watchdog();                                       // связь «есть», а пакеты не уходят — переподключиться
      beacon_watchdog(now);                                  // связь «есть», а маяка сервера нет — переподключиться
      if (!fixed) gw_tick();                                 // через посредника: уйти с роутера / вернуться
      if (!fixed && s_cur.vl) {                              // своё состояние — посреднику (уйдёт в последнем такте залпа)
        vl::Info in;
        uint32_t w = 0, d = 0, e = 0;
        p3::totals(w, d, e);
        in.cid = s_cur.cid;
        in.primes = (uint32_t)s_st.p.primes;
        in.cands = (uint32_t)s_st.p.cand;
        in.wins = w;
        in.drop = d > 65535 ? 65535 : (uint16_t)d;
        in.serr = e > 65535 ? 65535 : (uint16_t)e;
        in.heap_k = (uint16_t)(ESP.getFreeHeap() / 1024);
        in.mv = bat::millivolts();
        in.temp = (int8_t)(isnan(temp) ? 0 : temp > 120 ? 120 : temp < -100 ? -100 : temp);
        in.flags = s_gw_off ? 1 : 0;
        vl::set_info(in);
      }
      radio_watchdog(up1 || s_radio_off || s_gw_off);        // радио не передаёт вовсе — перезапуск (выключенное и без роутера — не в счёт)
      if (!fixed) step_tick(now);                            // шаг на агенте: радио выкл / шаг кончился
      net_tick(now);                                         // основная сеть не пускает — запасная
      if (!s_cur.run && now > 90000 && ota::state() != 1 && plog::pending() == 0 &&
          ESP.getFreeHeap() < (psramFound() ? HEAP_RESTART_BELOW_PSRAM : HEAP_RESTART_BELOW)) {
        Serial.printf("HEAP low while idle: %lu free (min %lu)\n", (unsigned long)ESP.getFreeHeap(),
                      (unsigned long)ESP.getMinFreeHeap());
        reboot_for(RBT_HEAP, "heap: low while idle — restart to clean up");
      }
      ota::tick(up1 && g_srv_port != 0, now);                // новая прошивка: подтвердить или откатить
#ifdef OTA_ROLLBACK_TEST                                     // проверка отката: «сломанная» прошивка перезапускается
      if (now > 15000) {                                     // раньше подтверждения — загрузчик вернёт прежнюю
        Serial.println("OTA rollback test: restart before confirm");
        delay(100);
        ESP.restart();
      }
#endif
    }
    if ((int32_t)(now - next) >= 0 && vl::air_ok()) {   // залп: телеметрия — только в окне сервера
      const uint8_t tl = tl_now();
      const uint32_t tp = s_cur.tp * (tl == TL_RARE ? 10 : 1);
      next += tp;
      if ((int32_t)(now - next) > 2 * (int32_t)tp) next = now + tp;   // после долгой паузы не догонять
      static GenStats g;
      portENTER_CRITICAL(&g_mux);
      g = g_pub;
      portEXIT_CRITICAL(&g_mux);
      agent::CoreLoad load = agent::core_load();
      bool up = WiFi.status() == WL_CONNECTED;
      // молчание, а поле катушек идёт «с вращением»: агент обода всё равно шлёт метку верха — один короткий
      // пакет в секунду (сервер держит по ней фазу катушки); без rt молчание полное
      if (!fixed && up && g_srv_port && tl == TL_QUIET && g.cfg.rt && (rim::present() & rim::HAS_IMU)) {
        uint32_t ta, tT, tn;
        if (rim::top(ta, tT, tn)) {
          out.n = 0;
          out.over = false;
          add_head(out, "top", seq, now);
          add(out, ",\"top\":[%lu,%lu,%lu]}", (unsigned long)ta, (unsigned long)tT, (unsigned long)tn);
          if (!out.over) send_out(udp, out);
        }
      }
      if (fixed) {                                       // статический: свой короткий tel
        if (up && g_srv_port && tl != TL_QUIET) {
          out.n = 0;
          out.over = false;
          build_tel_static(out, seq, now, temp, load);
          if (!out.over && send_out(udp, out) && g_sig_done && s_cur.led) {
            agent::led_quiet(true);              // гаснет ниже, без ожидания: цикл связи не стоит 20 мс
            led_off_at = now + 20;
          }
          ++seq;
        }
        if (seq % 10 == 1 || !up || !g_srv_port)
          Serial.printf("TEL static seq=%lu wifi=%d srv=%s cid=%lu sens=%d wait=%lu temp=%.1f udpf=%lu\n",
                        (unsigned long)seq, up, g_srv_port ? g_srv_ip.toString().c_str() : "-",
                        (unsigned long)s_cur.cid, sacc::present(), (unsigned long)sacc::pending(), temp,
                        (unsigned long)g_udp_fail);
      } else if (up && g_srv_port && tl != TL_QUIET) {   // молчание: в эфир ничего
        static group::Stats gs;
        group::snapshot(gs);
        seg_send(udp, out, now);                     // шаг с отрезками кончился — таблица (трижды)
        out.n = 0;
        out.over = false;
        int lvl = 2;
        for (; lvl >= -1; --lvl) {                          // не влезло в 1460 байт — без гистограммы и числа,
          out.n = 0;                                        // потом без счётчиков по базам, потом без счётчиков
          out.over = false;                                 // источников: номер настройки и счёт должны уйти всегда
          build_tel(out, g, gs, seq, now, temp, load, lvl);
          if (!out.over) break;
        }
        if (!out.over) {
          send_out(udp, out);
          if (g_sig_done && g.cfg.run && g.cfg.led) {   // вспышка — только когда считает и не выключена
            agent::led_quiet(true);
            led_off_at = now + 20;
          }
        }
        if (lvl < 0) {                                      // счётчики источников — следом, своим пакетом
          out.n = 0;
          out.over = false;
          add_head(out, "ent", seq, now);
          add(out, ",\"cid\":%lu", (unsigned long)g.cfg.cid);
          add_e(out, g);
          add(out, "}");
          if (!out.over) send_out(udp, out);
        }
        if (rim::present() & rim::HAS_IMU) {        // обороты и невесомость: сводка, потом сырые оси
          out.n = 0;
          out.over = false;
          add_head(out, "imu", seq, now);
          rim::add_imu(out);
          add(out, "}");
          if (!out.over) send_out(udp, out);
          out.n = 0;
          out.over = false;
          add_head(out, "imr", seq, now);
          rim::add_imr(out);
          add(out, "}");
          if (!out.over) send_out(udp, out);
          out.n = 0;
          out.over = false;
          add_head(out, "imc", seq, now);
          rim::add_imc(out);
          add(out, "}");
          if (!out.over) send_out(udp, out);
        }
        if (g.cfg.vl) {                             // фаза 3: общее время, залп, баланс
          out.n = 0;
          out.over = false;
          add_head(out, "vl", seq, now);
          vl::add_tel(out);
          add(out, "}");
          if (!out.over) send_out(udp, out);
        }
        if (p3::present() || s_cur.rb) {                        // фаза 3: датчики и окна невесомости
          out.n = 0;
          out.over = false;
          add_head(out, "p3", seq, now);
#ifdef WHEEL_TURNS
          if (s_cur.rb) turns::telemetry(out,s_cur);
          else
#endif
          p3::add_tel(out);
          add(out, "}");
          if (!out.over) send_out(udp, out);
#ifdef BMI_CAL_FAST
#ifdef BMI_CAL_AIR
          out.n=0;out.over=false;add_head(out,"threshold",seq,now);p3::thresholdReport(out);add(out,"}");if(!out.over)send_out(udp,out);
#endif
          for(unsigned page=0;page<5;page++){
            out.n=0;out.over=false;
            add_head(out,"bnorm",seq,now);
            if(!p3::normPage(out,page))break;
            add(out,"}");
            if(!out.over)send_out(udp,out);
          }
#endif
        }
        if (rim::present() & rim::HAS_MAG) {
          out.n = 0;
          out.over = false;
          add_head(out, "mag", seq, now);
          rim::add_mag(out);
          add(out, "}");
          if (!out.over) send_out(udp, out);
        }
        if (g.cfg.mode == MODE_GROUP && g.cfg.role == ROLE_A) {
          out.n = 0;
          out.over = false;
          build_grp(out, gs, g.cfg.cid, g.cfg.ng, seq, now);
          if (!out.over) send_out(udp, out);
        }
        if (seq % 5 == 2) {                          // соседи по пульсу: раз в 5 с [номер, сигнал, с давности, кадров, считает, °C]
          static group::Neighbor nb[group::NB_MAX];
          const int n = group::neighbors(nb, group::NB_MAX);
          const int64_t tn = esp_timer_get_time();
          out.n = 0;
          out.over = false;
          add_head(out,"links",seq,now);
          if(vl::add_links(out)){
            add(out,"}");
            if(!out.over)send_out(udp,out);
          }
          out.n=0;out.over=false;
          add_head(out, "nbr", seq, now);
          add(out, ",\"nb\":[");
          for (int i = 0; i < n; ++i)
            add(out, "%s[%u,%d,%lu,%lu,%u,%d]", i ? "," : "", nb[i].id, nb[i].rssi,
                (unsigned long)((tn - nb[i].last_us) / 1000000), (unsigned long)nb[i].n, nb[i].run, nb[i].temp);
          add(out, "]}");
          if (!out.over) send_out(udp, out);
        }
        ++seq;
      }
      if (g.p.cand < last_cand) last_cand = last_pr = 0;    // счётчики сброшены новыми настройками
      if (!fixed && (seq % 10 == 1 || !up || !g_srv_port)) {
        static group::Stats gd;
        group::snapshot(gd);
        Serial.printf("TEL seq=%lu wifi=%d srv=%s cid=%lu mode=%u bits=%u src=%u cand=+%llu pr=+%llu "
                      "temp=%.1f work=%.0f%% len=%d udpf=%lu wdisc=%lu/%d esp_tx=%lu cb=%lu q=%lu stuck=%lu "
                      "cycle=%lu\n",
                      (unsigned long)seq, up, g_srv_port ? g_srv_ip.toString().c_str() : "-",
                      (unsigned long)g.cfg.cid, g.cfg.mode, g.cfg.bits, g.cfg.src, g.p.cand - last_cand,
                      g.p.primes - last_pr, temp, thermal::work() * 100.0f, out.n,
                      (unsigned long)g_udp_fail, (unsigned long)g_wifi_disc, g_wifi_reason,
                      (unsigned long)gd.tx, (unsigned long)gd.tx_cb, (unsigned long)gd.txq_max,
                      (unsigned long)gd.tx_stuck, (unsigned long)gd.cycle);
      }
      last_cand = g.p.cand;
      last_pr = g.p.primes;
    }

    if (led_off_at && (int32_t)(millis() - led_off_at) >= 0) {   // вспышка кончилась
      agent::led_quiet(false);
      led_off_at = 0;
    }
    if (g_ident_until) {                                         // «найти плату»: мигание 5 раз в секунду поверх вспышек
      if ((int32_t)(millis() - g_ident_until) >= 0) { g_ident_until = 0; agent::led_quiet(false); }
      else agent::led_quiet(((millis() / 100) & 1) == 0);
    }
    if (!s_radio_off && !s_gw_off && WiFi.status() != WL_CONNECTED && millis() - g_last_try > 5000) {
      g_last_try = millis();
      Serial.println("WIFI reconnect");
      WiFi.reconnect();
    }
    vTaskDelay(5);                       // 5 мс: пинг для CSI до 200 раз в секунду
  }
}

// 16.12: задача связи не создалась (не хватило внутренней памяти под стек) — плата была в сети, но молчала, а откат
// по таймеру живёт в этой же задаче и не срабатывал. Теперь — перезапуск: неподтверждённую прошивку загрузчик откатит сам.
static void start_comms() {
  if (xTaskCreatePinnedToCore(comms_task, "comms", 8192, nullptr, 2, nullptr, 0) != pdPASS) {
    Serial.printf("TASK comms: create failed, free internal heap %u — restart\n", (unsigned)ESP.getFreeHeap());
    delay(200);
    ESP.restart();
  }
}

void setup() {
  agent::led_init(LED_BUILTIN, LOW);
  agent::serial_begin();
  delay(3000);
  agent::identity_init();
#if defined(BMI_STATIC4) || defined(RIM_TACH)
  g_boot_role = ROLE_A;
#else
  g_boot_role = nvs_role();
#endif
  Serial.printf("BOOT %s ver=%s mac=%s id=%d label=%s role=%u\n",
                FW_SKETCH, FW_VERSION, agent::mac_str(), agent::device_id(), agent::device_label(), g_boot_role);
  g_boot_rst = (int)esp_reset_reason();
  if (g_rbt_magic != RBT_MAGIC) {                    // включили питание: память RTC — мусор
    g_rbt_magic = RBT_MAGIC;
    g_rbt_n = 0;
    g_rbt_why = RBT_NONE;
  }
  g_boot_why = g_boot_rst == ESP_RST_SW ? g_rbt_why : RBT_NONE;   // сторож перезапустил — или кто-то другой
  g_rbt_why = RBT_NONE;                              // следующий перезапуск (прошивка по Wi-Fi) — не наш
  Serial.printf("BOOT reset=%d watchdog=%lu (#%lu)\n", g_boot_rst, (unsigned long)g_boot_why, (unsigned long)g_rbt_n);

#ifdef BMI_SIM
  __atomic_store_n(&g_number_epoch,millis(),__ATOMIC_RELEASE);
#endif
  xTaskCreatePinnedToCore(sig_task, "sig", 4096, nullptr, 1, nullptr, 0);

  WiFi.onEvent([](WiFiEvent_t, WiFiEventInfo_t info) {
    if (s_radio_off || s_gw_off) return;           // выключили сами на шаге или ушли с роутера — не разрыв
    ++g_wifi_disc;
    g_wifi_reason = info.wifi_sta_disconnected.reason;
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  wifi_begin();            // 802.11b/g, WPA (наша сеть — WPA), радио без сна — см. wifi_begin
  uint32_t t0 = millis();
  // основную ждём 30 с: после быстрого перезапуска роутер какое-то время помнит прежнее подключение платы
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 30000) delay(100);
  if (WiFi.status() != WL_CONNECTED && strlen(agent::wifi_ssid2())) {   // основная не пустила — запасная
    net_switch(1, "main failed at boot");
    t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) delay(100);
  }
  Serial.printf("WIFI %s net=%s ip=%s rssi=%d ch=%d t=%lu ms\n",
                WiFi.status() == WL_CONNECTED ? "ok" : "fail", g_net ? "fallback" : "main",
                WiFi.localIP().toString().c_str(), WiFi.RSSI(), WiFi.channel(), millis() - t0);

  if (strlen(agent::server_host())) {
    g_srv_ip.fromString(agent::server_host());
    g_srv_port = 5005;
    Serial.printf("SRV fixed %s:%u\n", g_srv_ip.toString().c_str(), g_srv_port);
  }

  GenConfig def;           // заводские настройки до первой команды сервера
  if (fixed_role(g_boot_role)) {                 // статический акселерометр (меряет на ядре 1) или моторы
    def.role = g_boot_role;
    if (g_boot_role == ROLE_S) {
      sacc::begin(def.afs, def.avg);
      entropy_init();                // датчик-участник (sg): счёт из ГСЧ — на ядре 1 ниже измерения
      g_candq = xQueueCreate(16, sizeof(Cand));
      xTaskCreatePinnedToCore(gen_task, "gen", 8192, nullptr, 1, nullptr, 1);
    } else {
      motor::begin();
#ifdef BMI_MOTOR_BRIDGE
      wheelBridge::clockBegin(agent::device_id() == 10);
#endif
      bat::begin(true);
#ifdef COIL_BMI
      coilBmi::begin();
#endif              // INA219 на D4/D5 — катушка, на D8/D9 — шина колеса (шины I2C запускает сам)
    }
    apply_config(def);
    start_comms();
    return;
  }
#ifdef RIM_TACH
  bat::begin(true);
  coilBmi::begin();
  apply_config(def);
  start_comms();
  return;
#endif
  entropy_init();
  group::begin();          // ESP-NOW и задача протокола группы (ядро 0)
#ifdef BMI160_PROBE
  p3::begin(false);
#ifdef BMI_CAL_AIR
  rimMlx::begin();
#endif
#else
  rim::begin();            // датчики на ободе, если подключены (I2C: D4, D5)
  bat::begin(false);       // аккумуляторы шины (INA219) на той же I2C, если подключён
  p3::begin(rim::present() & rim::HAS_IMU);   // фаза 3: датчики ICM-20948 или MPU-6050 (GY-521) на D4/D5 и D8/D9, окна невесомости
#endif
  apply_config(def);
  g_candq = xQueueCreate(16, sizeof(Cand));
  xTaskCreatePinnedToCore(prod_task, "prod", 6144, nullptr, 1, nullptr, 0);   // два ядра: производитель, ниже связи
  xTaskCreatePinnedToCore(w2_task, "w2", 8192, nullptr, 1, nullptr, 0);       // второй проверяльщик (tc) — тоже на ядре связи
  xTaskCreatePinnedToCore(gen_task, "gen", 8192, nullptr, 1, nullptr, 1);     // ядро счёта
  start_comms();                                                              // ядро связи
}

void loop() { vTaskDelete(nullptr); }
