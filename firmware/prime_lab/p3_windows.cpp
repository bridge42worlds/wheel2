#include "esp_heap_caps.h"
#include "p3_windows.h"
#ifdef BMI_CAL_AIR
#include <Preferences.h>
#endif
#include <Wire.h>
#include <agent_common.h>
#ifdef BMI_RADIO
#include <WiFiUdp.h>
#include "bmi_wheel.h"
#ifdef BMI_CAL_AIR
#include "bmi_pulse.h"
#endif
#endif
#ifdef BMI_CAL
#include "volley.h"
#endif
#ifdef MPU_TUNE18
#include "hal/i2c_ll.h"
#endif
#include <icm20948.h>
#ifdef STATIC_ICM_PAIR
#include <icm42688.h>
#endif
#include <mpu6050.h>
#include "battery.h"
#include "rim_sensors.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "psram.h"
#if defined(MPU_BOOT_TEST) || defined(BMI25_TEST) || defined(BMI_CAL_AIR)
#include "primes.h"
#endif
#ifdef BMI_DUAL
#include "bmi_dual_volley.h"
#ifdef MPU_DUAL
#include "mpu_dual_fifo.h"
#endif
#endif
#ifdef MPU_DUAL
#include "mpu_dual_config.h"
#endif

#ifdef BMI_CAL_AIR
#include "rim_phase.h"
#endif
namespace p3 {

static const int SDA1_PIN = 5;
static int SCL1_PIN = 6;    // XIAO ESP32-S3: D4 — SDA, D5 — SCL
static const int SDA2_PIN = 7, SCL2_PIN = 8;    //                D8 — SDA, D9 — SCL
static const float ODR_HZ = 1125.0f;            // записей ускорения и вращения в секунду (делитель 0)
static const float W_MIN = 3.0f;                // рад/с: медленнее 29 об/мин окон не ищем
static const int   NPOOL = 4;                   // окон в работе сразу: два датчика снимают, два ждут счёта
static const int64_t SLOW_US = 5000;            // опрос вдали от окна: 200 раз в секунду
static const int64_t FULL_US = 20000;           // полная запись (со скоростью вращения): 50 раз в секунду
static const int64_t MAG_GAP_US = 11000;        // магнитометр: 100 замеров в секунду — следующий через 10 мс
static const float GROUND_T_US = 820000.0f;     // заземление (p3=2) у стоящей платы: окно раз в ~0,82 с — оборот на 73 об/мин
static const int64_t EMU_REC_US = 5000;         // шумовой источник: запись раз в 5 мс — 200 в секунду, как ICM-42688 обода
static const uint8_t FAIL_RECOVER = 20;         // столько неудачных опросов подряд (~0,1 с) — шина или датчик зависли
static const int64_t RECOVER_GAP_US = 1000000;  // восстанавливать не чаще раза в секунду

enum St : uint8_t { ST_WAIT = 0, ST_IN_FIFO = 1, ST_IN_DIRECT = 2, ST_MAG = 3 };

enum Chip : uint8_t { CHIP_ICM20948 = 0, CHIP_MPU6050 = 1 };

struct Sens {
  Icm20948 dev;
  Mpu6050  mpu;                       // GY-521: замена ICM-20948 (без магнитометра, буфер 1 кБ)
  uint8_t  chip = CHIP_ICM20948;
  TwoWire* wire = nullptr;
  uint8_t  sda = 0, scl = 0;
  uint8_t  fails = 0;                 // неудачных опросов подряд
  int64_t  t_recover = 0;
  uint32_t recov = 0;                 // сколько раз восстанавливали шину и датчик
  uint32_t nohit = 0;                 // полтора оборота без входа в зону: |a| не опустился ниже ea (не та скорость)
  uint32_t ntop = 0;                  // окон, в которых верх нашёлся по записям
  int16_t  pos = -1;                  // где лёг верх в последнем окне, ‰ (500 — посередине)
  float    pav = -1;                  // то же, скользящее среднее: ≈500 — ea и wd подобраны верно
  uint32_t tt = 0;                    // время последнего найденного верха, мкс от загрузки (младшие 32 бита): сравнить
                                      // два датчика одного агента (tools/p3_watch.py)
  float    mbuf[MAXREC];              // модуль ускорения записей окна — для поиска верха
  // --- калибровка медленным вращением (pc=1): отрезок показаний → окружность тяжести (server/p3cal.py) ---
  struct CalPt { int16_t f[3]; uint32_t t; };
  CalPt*   cbuf = nullptr;            // CALN точек; выделяется при первой калибровке (PSRAM, если есть)
  int      cn = 0;
  int64_t  c_t0 = 0;
  uint32_t cseq = 0;                  // номер последнего посчитанного отрезка (под s_mux вместе с cal)
  int32_t  cal[13] = {};              // как в телеметрии: seq n обороты·100 ω·1000 центр мкg×3 ось‰×3 R мкg rms мкg wsd мрад
  bool     ok = false;
  volatile bool fed = false;          // ICM-42688 обода: показания приходят из задачи обода (feed), dev не используется
  bool     emu = false;               // датчика нет: шумовой источник — записи из аппаратного ГСЧ, окна по часам платы
  float    lsb = 2048.0f;             // fed: отсчётов на g
  uint8_t  bus = 0;
  uint8_t  cfg[6] = {};
  int      fifo_bytes = 0;            // измеренный размер буфера датчика, байт
  // --- задача датчиков ---
  St       st = ST_WAIT;
  int64_t  next_poll = 0, next_full = 0, t_end = 0, t_k = 0, t_mag = 0;
  int64_t  next_rand = 0;            // заземление (p3=2): начало следующего окна в случайный момент
  int64_t  next_emu = 0;             // шумовой источник при p3=1: следующее «прохождение невесомости»
  float    w = 0;                     // скорость вращения, рад/с (сглажена)
  bool     w_ok = false;
  float    amax = 0;                  // наибольшее ускорение с прошлого окна, g
  float    k = 0;                     // ω²r/g этого датчика: наибольшее ускорение за оборот минус 1
  bool     k_ok = false;
  bool     armed = false;             // ускорение побывало заметно выше порога — следующий спуск ниже порога и есть вход
  uint8_t  below = 0;
  float    a_now = 0;
  Window*  win = nullptr;
  // --- счётчики (под s_mux) ---
  uint32_t wins = 0, drop = 0, trunc = 0, recs = 0, cands = 0, primes = 0;
  uint64_t us = 0;
  int32_t  last[8] = {};              // последнее окно: записей, мкс, вход мg, минимум мg, поле x y z, как читали
};

static Sens          s_s[NSENS];
static uint8_t       s_present = 0;
static portMUX_TYPE  s_mux = portMUX_INITIALIZER_UNLOCKED;
static QueueHandle_t s_free = nullptr, s_ready = nullptr;
static volatile bool    s_on = false, s_gate = true;
static volatile uint8_t s_win = 30, s_fm = 1, s_mode = 1;   // s_mode — p3: 1 окна невесомости, 2 заземление
static volatile uint8_t s_mg = 1;     // поле в записи: 1 — замер после окна в каждую запись, 0 — без поля
static volatile uint16_t s_ea = 100;   // вход: модуль ускорения ниже, мg; 0 — порог по win и k
static volatile uint8_t  s_wd = 18;   // время чтения после входа, мс; 0 — по win и скорости
static volatile int8_t  s_wo = 0;
static volatile uint32_t s_batch_cid = 0;
static volatile bool s_center = false;
static volatile uint8_t s_pc = 0;     // калибровка медленным вращением: окон нет, копим отрезки
static float          s_cb[NSENS][3] = {};   // сдвиг нуля датчиков, g: вычитается перед |a| (вход, верх, дно окна)
static const int      CALN = 1400;    // точек в отрезке: 6 с по 200 Гц и запас
static const int64_t  CAL_SEG_US = 6000000;
static const float    CAL_Q = 8000.0f;   // точка в int16: g × 8000 (±4 g)
static Find*         s_find = [] {        // 16.12: во внешней памяти (PSRAM) — внутренняя нужна под стеки задач
  void* p = heap_caps_calloc(NFIND, sizeof(Find), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return (Find*)(p ? p : calloc(NFIND, sizeof(Find)));
}();
static uint32_t      s_nfind = 0;     // всего находок; в таблице — последние NFIND

static inline float rad(float deg) { return deg * (float)(PI / 180.0); }

static void give_back(Sens& x) {
  if (x.win) xQueueSend(s_free, &x.win, 0);
  x.win = nullptr;
  x.st = ST_WAIT;
}

// ---- датчик окон: ICM-20948 или MPU-6050 (GY-521) — одинаковые записи по 12 байт, ±4 g, ±1000 °/с ----
static inline bool is_mpu(const Sens& x) { return x.chip == CHIP_MPU6050; }
static inline float acc_lsb(Sens& x) { return x.fed ? x.lsb : is_mpu(x) ? x.mpu.accel_lsb() : x.dev.accel_lsb(); }
static inline float odr_hz(Sens& x) { return is_mpu(x) ? x.mpu.odr_hz() : ODR_HZ; }
static inline bool imu_has_mag(Sens& x) { return !is_mpu(x) && x.dev.has_mag(); }
static inline uint32_t imu_errors(Sens& x) { return is_mpu(x) ? x.mpu.errors() : x.dev.errors(); }
static inline uint8_t imu_addr(Sens& x) { return is_mpu(x) ? x.mpu.addr() : x.dev.addr(); }
static inline uint8_t imu_who(Sens& x) { return is_mpu(x) ? x.mpu.who() : x.dev.who(); }
static inline bool imu_fifo_reset(Sens& x) { return is_mpu(x) ? x.mpu.fifo_reset() : x.dev.fifo_reset(); }
static inline bool imu_fifo_read(Sens& x, int16_t (*rec)[6], int max, int& n) {
  return is_mpu(x) ? x.mpu.fifo_read(rec, max, n) : x.dev.fifo_read(rec, max, n);
}
static inline bool imu_read_accel(Sens& x, int16_t a[3]) { return is_mpu(x) ? x.mpu.read_accel(a) : x.dev.read_accel(a); }
// Полная запись: ускорение (g), вращение (рад/с), сырые ax ay az gx gy gz
static bool imu_read(Sens& x, float a[3], float w[3], int16_t raw[6]) {
  if (is_mpu(x)) {
    Mpu6050::Sample m;
    if (!x.mpu.read(m)) return false;
    memcpy(a, m.a, sizeof m.a);
    memcpy(w, m.w, sizeof m.w);
    memcpy(raw, m.raw, sizeof m.raw);
    return true;
  }
  Icm20948::Sample m;
  if (!x.dev.read(m)) return false;
  memcpy(a, m.a, sizeof m.a);
  memcpy(w, m.w, sizeof m.w);
  memcpy(raw, m.raw, sizeof m.raw);
  return true;
}

void fifo_gap() {
  Sens& x = s_s[0];
  if (!x.fed) return;
  if (x.win) {
    give_back(x);
    portENTER_CRITICAL(&s_mux);
    ++x.drop;
    portEXIT_CRITICAL(&s_mux);
  }
  x.armed = false;
  x.below = 0;
}

#ifdef WHEEL_BATCH_HZ
// Capture a wider interval first. Fit uses calibrated acceleration only for timing.
// Membership uses sample centres in a half-open interval. Raw values are untouched.
static bool crop(Sens& x, Window& w) {
  if (!s_center || !s_on || !w.hr || w.batch_cid != s_batch_cid || w.w < W_MIN) return false;
  constexpr int dt = 1000000 / WHEEL_BATCH_HZ;
  for (int i = 0; i < w.n; ++i) {
    float sum = 0;
    for (int k = 0; k < 3; ++k) {
      const float a = w.h20[i][k] / (16.f * x.lsb) - s_cb[0][k];
      sum += a * a;
    }
    x.mbuf[i] = sqrtf(sum);
  }
  float t;
  if (!fit_top(x.mbuf, w.n, dt, t)) return false;
  const float half = .03f * 2 * PI * 1e6f / w.w;
  if (t < half || t + half > w.n * dt) return false;
  const int first = ceilf((t - half) / dt - .5f);
  const int end = ceilf((t + half) / dt - .5f);
  if (first < 0 || end > w.n || end <= first) return false;
  w.n = end - first;
  memmove(w.rec, w.rec + first, w.n * sizeof w.rec[0]);
  memmove(w.h20, w.h20 + first, w.n * sizeof w.h20[0]);
  w.t_top_us = w.t_enter_us + lroundf(t) - dt / 2;
  w.t_enter_us += first * dt;
  w.dur_us = w.n * dt;
  w.top_pos = lroundf((t - first * dt) * 1000 / w.dur_us);
  return true;
}
#endif

static void push(Sens& x, int64_t now) {
  Window* w = x.win;
#ifdef WHEEL_BATCH_HZ
  if (w->centered && !crop(x, *w)) { fifo_gap(); return; }
#endif
  if (!w->hr)                         // 20-битных слов нет (или пропали в окне) — числа из 16-битных записей
    for (int i = 0; i < w->n; ++i)
      for (int k = 0; k < 6; ++k) w->h20[i][k] = w->rec[i][k];
  x.win = nullptr;
  x.st = ST_WAIT;
  x.next_poll = now;
  float am = 1e9f;
  const int si = (int)(&x - s_s);
  const float l0 = x.emu ? 1.0f : acc_lsb(x);
  const float bx = s_cb[si][0] * l0, by = s_cb[si][1] * l0, bz = s_cb[si][2] * l0;   // сдвиг нуля в отсчётах датчика
  for (int i = 0; i < w->n; ++i) {
    const float ax = w->rec[i][0] - bx, ay = w->rec[i][1] - by, az = w->rec[i][2] - bz;
    const float a2 = ax * ax + ay * ay + az * az;
    if (a2 < am) am = a2;
  }
  w->a_min = w->n && !x.emu ? sqrtf(am) / l0 : 0;   // у шумового источника ускорения нет
  // Верх по записям: из буфера датчика записи идут по его часам, иначе — поровну на длительность окна
  w->rec_us = w->n ? (w->fm && !x.fed && !x.emu ? 1e6f / odr_hz(x) : (float)w->dur_us / w->n) : 0;
  if (!w->centered) w->top_pos = -1;
  if (!w->centered && !x.emu && w->n >= 7) {
    float* m = x.mbuf;                  // свой у датчика: push зовут и задача окон, и задача обода (feed)
    const float l = acc_lsb(x);
    for (int i = 0; i < w->n; ++i) {
      const float ax = w->rec[i][0] - bx, ay = w->rec[i][1] - by, az = w->rec[i][2] - bz;
      m[i] = sqrtf(ax * ax + ay * ay + az * az) / l;
    }
    float t0;
    if (fit_top(m, w->n, w->rec_us, t0)) {
      w->t_top_us = w->t_enter_us + (int64_t)t0;
      w->top_pos = (int16_t)lroundf(t0 / (w->rec_us * w->n) * 1000.0f);
    }
  }
  portENTER_CRITICAL(&s_mux);
  x.recs += w->n;
  x.last[0] = w->n;
  x.last[1] = (int32_t)w->dur_us;
  x.last[2] = (int32_t)lroundf(w->a_enter * 1000.0f);
  x.last[3] = (int32_t)lroundf(w->a_min * 1000.0f);
  x.last[4] = w->mag[0];
  x.last[5] = w->mag[1];
  x.last[6] = w->mag[2];
  x.last[7] = w->fm;
  x.pos = w->top_pos;
  if (w->top_pos >= 0) {
    ++x.ntop;
    x.pav = x.pav < 0 ? w->top_pos : 0.9f * x.pav + 0.1f * w->top_pos;
    x.tt = (uint32_t)w->t_top_us;
  }
  portEXIT_CRITICAL(&s_mux);
  if (xQueueSend(s_ready, &w, 0) != pdTRUE) {   // счёт не успевает: окно пропало
    xQueueSend(s_free, &w, 0);
    portENTER_CRITICAL(&s_mux);
    ++x.drop;
    portEXIT_CRITICAL(&s_mux);
  }
}

static void enter(Sens& x, int i, int64_t now, float am, float dur_us = 0) {
  x.armed = false;
  x.below = 0;
  x.k = x.amax - 1.0f;                // оборот кончился: наибольшее ускорение за него — внизу, 1 + ω²r/g
  x.amax = 0;
  x.t_k = now;
  Window* w = nullptr;
  if (xQueueReceive(s_free, &w, 0) != pdTRUE) {
    portENTER_CRITICAL(&s_mux);
    ++x.drop;
    portEXIT_CRITICAL(&s_mux);
    return;
  }
  float dur = dur_us > 0 ? dur_us : s_wd ? s_wd * 1000.0f : rad((float)s_win) / x.w * 1e6f;
  if (dur < 5000.0f) dur = 5000.0f;
  if (dur > 400000.0f) dur = 400000.0f;
  w->centered = x.fed && s_center;
  w->batch_cid = s_batch_cid;
  if (w->centered) dur = .135f * 2 * PI * 1e6f / x.w;
  w->sensor = (uint8_t)i;
  w->n = 0;
  w->hr = x.fed ? 1 : 0;              // обод: 20 бит, пока каждая запись их несёт
  w->t_enter_us = now;
  w->dur_us = (uint32_t)dur;
  w->w = x.w;
  w->a_enter = am;
  w->a_min = 0;
  w->has_mag = false;
  w->mag[0] = w->mag[1] = w->mag[2] = 0;
  w->mg = s_mg;
  // Верх: окно невесомости начинается за h = win/2 − wo градусов до верха (как порог в decide); окно по часам
  // (шумовой источник, заземление) или колесо почти стоит — середина окна
  if (dur_us > 0 || x.w < W_MIN || s_ea) {   // окно по часам или вход по ea — пока середина; уточнит push
    w->t_top_us = now + (int64_t)(dur / 2);
  } else {
    float h = (float)s_win * 0.5f - (float)s_wo;
    if (h < 2.0f) h = 2.0f;
    if (h > 170.0f) h = 170.0f;
    w->t_top_us = now + (int64_t)(rad(h) / x.w * 1e6f);
  }
  portENTER_CRITICAL(&s_mux);
  w->seq = ++x.wins;
  portEXIT_CRITICAL(&s_mux);
  x.win = w;
  const bool use_fifo = s_fm && x.fifo_bytes >= Icm20948::REC;
  if (use_fifo && is_mpu(x) && dur > (float)x.mpu.fifo_safe_us()) {
    // MPU-6050: полный буфер затирает старое и теряет границу записей — окно короче, чем влезает (1 кБ — 81 мс)
    dur = (float)x.mpu.fifo_safe_us();
    w->dur_us = (uint32_t)dur;
    portENTER_CRITICAL(&s_mux);
    ++x.trunc;
    portEXIT_CRITICAL(&s_mux);
  }
  x.t_end = now + (int64_t)dur;
  if (use_fifo) {
    w->fm = 1;
    if (!imu_fifo_reset(x)) {         // шина не ответила — окно не снимаем
      give_back(x);
      return;
    }
    x.st = ST_IN_FIFO;
  } else {
    w->fm = 0;
    x.st = ST_IN_DIRECT;
  }
}

static bool decide(Sens& x, int i, int64_t now, float am);

// Шумовой источник: запись — 12 байт аппаратного ГСЧ платы (при включённом Wi‑Fi в него подмешивается физический шум)
static void noise(int16_t rec[6]) {
  const uint32_t r[3] = {esp_random(), esp_random(), esp_random()};
  memcpy(rec, r, sizeof r);
}

static void recover(Sens& x, int64_t now);

static void cal_add(Sens& x, int64_t now, float ax, float ay, float az);

static void wait_step(Sens& x, int i, int64_t now) {
  if (now < x.next_poll) return;
  float a2;
  const float* b = s_cb[i];
  if (now >= x.next_full) {           // полная запись: заодно скорость вращения
    float a[3], w[3];
    int16_t raw[6];
    if (!imu_read(x, a, w, raw)) {
      x.next_poll = now + SLOW_US;
      if (++x.fails >= FAIL_RECOVER) recover(x, now);
      return;
    }
    const float wm = sqrtf(w[0] * w[0] + w[1] * w[1] + w[2] * w[2]);
    x.w = x.w_ok ? 0.8f * x.w + 0.2f * wm : wm;
    x.w_ok = true;
    cal_add(x, now, a[0], a[1], a[2]);
    const float ax = a[0] - b[0], ay = a[1] - b[1], az = a[2] - b[2];
    a2 = ax * ax + ay * ay + az * az;
    x.next_full = now + FULL_US;
  } else {
    int16_t a[3];
    if (!imu_read_accel(x, a)) {
      x.next_poll = now + SLOW_US;
      if (++x.fails >= FAIL_RECOVER) recover(x, now);
      return;
    }
    const float l = acc_lsb(x);
    cal_add(x, now, a[0] / l, a[1] / l, a[2] / l);
    const float ax = a[0] / l - b[0], ay = a[1] / l - b[1], az = a[2] / l - b[2];
    a2 = ax * ax + ay * ay + az * az;
  }
  x.fails = 0;
  const bool fast = decide(x, i, now, sqrtf(a2));
  if (x.st != ST_WAIT) return;                  // окно началось
  x.next_poll = now + (fast ? 0 : SLOW_US);     // у порога — каждый такт задачи (1 мс)
}

// Решение по одному показанию: k за оборот, заземление (окно в случайный момент), вход в окно невесомости.
// true — ускорение у порога: опрашивать чаще. Зовут задача p3 (ICM-20948) и задача обода (ICM-42688, feed).
static bool decide(Sens& x, int i, int64_t now, float am) {
  x.a_now = am;
  if (am > x.amax) x.amax = am;
  const bool turning = x.w_ok && x.w >= W_MIN;
  // Входа не было полтора оборота (первый оборот, сменилась скорость, окно выключено): k — заново
  if (turning && now - x.t_k > (int64_t)(1.5f * 2.0f * (float)PI / x.w * 1e6f)) {
    if (s_on && s_gate && s_ea && s_mode == 1 && !x.emu) {
      portENTER_CRITICAL(&s_mux);
      ++x.nohit;
      portEXIT_CRITICAL(&s_mux);
    }
    x.k = x.amax - 1.0f;
    x.k_ok = true;
    x.amax = am;
    x.t_k = now;
  }
  // Заземление (p3=2): окно той же доли оборота (win/360), но начало — в случайный момент, без связи с верхом колеса.
  // Плата стоит — «оборот» 0,82 с; вращается — её собственный оборот. Среднее — одно окно на оборот, как у окон невесомости.
  if (s_mode == 2) {
    if (!(s_on && s_gate)) {
      x.next_rand = 0;
      return false;
    }
    const float T = turning ? 2.0f * (float)PI / x.w * 1e6f : GROUND_T_US;
    if (!x.next_rand) x.next_rand = now + (int64_t)(T * (esp_random() / 4294967296.0f));
    if (now >= x.next_rand) {
      x.next_rand = now + (int64_t)(T * (0.5f + esp_random() / 4294967296.0f));   // от половины до полутора оборотов
      enter(x, i, now, am, (float)s_win / 360.0f * T);
    }
    return false;
  }
  // Шумовой источник при p3=1: датчика нет, плата «проходит невесомость» по часам — раз в оборот 0,82 с (73 об/мин),
  // всегда в одной фазе (первая — случайная, дальше без сбоя, и пока окна закрыты); окно — та же доля оборота.
  if (x.emu) {
    if (!x.next_emu) x.next_emu = now + (int64_t)(GROUND_T_US * (esp_random() / 4294967296.0f));
    if (now < x.next_emu) return false;
    do x.next_emu += (int64_t)GROUND_T_US; while (x.next_emu <= now);
    if (s_on && s_gate) enter(x, i, now, 0, (float)s_win / 360.0f * GROUND_T_US);
    return false;
  }
  bool fast = false;
  if (s_on && s_gate && turning && s_ea) {
    // Вход по модулю ускорения: у верха при k ≈ 1 |a| ≈ g·|θ| (17,5 мg на градус) — повёрнут датчик как угодно.
    // Взвод — |a| побывал далеко от верха (выше ea + 0,4 g), вход — два опроса подряд ниже ea.
    const float thr = x.fed && s_center ? .38f : s_ea * 0.001f, near = thr + 0.15f;
    if (am > thr + 0.4f) x.armed = true;
    if (x.armed && am < thr) {
      if (++x.below >= 2) {
        enter(x, i, now, am);
        if (x.st != ST_WAIT) return false;
      }
    } else {
      x.below = 0;
    }
    fast = x.armed && am < near;   // у порога — опрос каждую 1 мс
  } else if (s_on && s_gate && turning && x.k_ok && x.k >= 0.3f && x.k <= 4.0f) {
    // Ускорение датчика на угле θ от верха: |f|² = k² + 1 − 2k·cos θ (в g²). Окно начинается за h до верха.
    float h = (float)s_win * 0.5f - (float)s_wo;
    if (h < 2.0f) h = 2.0f;
    if (h > 170.0f) h = 170.0f;
    const float thr2 = x.k * x.k + 1.0f - 2.0f * x.k * cosf(rad(h));
    const float thr = sqrtf(thr2 > 0 ? thr2 : 0);
    float gap = (x.k + 1.0f - thr) * 0.5f;      // до наибольшего ускорения (внизу) — половина пути, но не больше 0,35 g
    if (gap > 0.35f) gap = 0.35f;
    const float near = thr + gap;
    if (am > near) x.armed = true;
    if (x.armed && am < thr) {
      if (++x.below >= 2) {           // два опроса подряд ниже порога
        enter(x, i, now, am);
        if (x.st != ST_WAIT) return false;
      }
    } else {
      x.below = 0;
    }
    fast = x.armed && am < near;
  }
  return fast;
}

static void step(Sens& x, int i, int64_t now) {
  switch (x.st) {
    case ST_WAIT:
      if (x.emu) decide(x, i, now, 0);   // шумовой источник: опрашивать нечего, окна — по часам
      else wait_step(x, i, now);
      break;
    case ST_IN_FIFO: {
      if (now < x.t_end) break;       // всё окно к датчику не обращаемся
      Window* w = x.win;
      int n = 0;
      if (!imu_fifo_read(x, w->rec, MAXREC, n)) {   // MPU-6050: и переполнение буфера (счётчик ovf)
        give_back(x);
        break;
      }
      w->n = (uint16_t)n;
      w->dur_us = (uint32_t)(now - w->t_enter_us);
      if ((n + 1) * Icm20948::REC > x.fifo_bytes) {   // буфер заполнился раньше конца окна
        portENTER_CRITICAL(&s_mux);
        ++x.trunc;
        portEXIT_CRITICAL(&s_mux);
      }
      if (!w->mg || !imu_has_mag(x)) {   // без поля (или у датчика его нет — MPU-6050): окно сразу к счёту
        push(x, now);
        break;
      }
      Icm20948::Mag m;
      x.dev.mag_read(m);              // замер, пролежавший окно, — выбросить; свежий — через 10 мс
      x.t_mag = now + MAG_GAP_US;
      x.st = ST_MAG;
      break;
    }
    case ST_IN_DIRECT: {
      Window* w = x.win;
      if (x.emu) {                    // шумовой источник: запись из ГСЧ раз в 5 мс, поля нет
        if (now >= x.next_poll && w->n < MAXREC) {
          noise(w->rec[w->n++]);
          x.next_poll = now + EMU_REC_US;
        }
        if (now < x.t_end && w->n < MAXREC) break;
        w->dur_us = (uint32_t)(now - w->t_enter_us);
        push(x, now);
        break;
      }
      float a[3], wv[3];
      if (w->n < MAXREC && imu_read(x, a, wv, w->rec[w->n])) ++w->n;
      if (now < x.t_end && w->n < MAXREC) break;
      w->dur_us = (uint32_t)(now - w->t_enter_us);
      if (!w->mg || !imu_has_mag(x)) {
        push(x, now);
        break;
      }
      Icm20948::Mag m;
      x.dev.mag_read(m);
      x.t_mag = now + MAG_GAP_US;
      x.st = ST_MAG;
      break;
    }
    case ST_MAG: {
      if (now < x.t_mag) break;
      Window* w = x.win;
      Icm20948::Mag m;
      if (x.dev.mag_read(m)) {
        memcpy(w->mag, m.raw, sizeof w->mag);
        w->has_mag = true;
      }
      push(x, now);
      break;
    }
  }
}

#ifdef MPU_BOOT_TEST
#include "mpu_net_test.h"
#endif
static void task(void*) {
#ifdef MPU_BOOT_TEST
  run_fifo_test();
#endif
  for (;;) {
    vTaskDelay(1);
#ifdef MPU_TEMP24
    if(!s_on||s_pc)sampleTemp24();
#endif
    const int64_t now = esp_timer_get_time();
    for (int i = 0; i < NSENS; ++i)
      if (s_s[i].ok && !s_s[i].fed) step(s_s[i], i, now);
  }
}

// Настроить найденный датчик: ±4 g (внизу 2 g и вибрация), ±1000 °/с (74 об/мин — 445 °/с), самая широкая полоса.
// ICM-20948 — 1125 записей в секунду; MPU-6050 — 1000 (такт вращения 8 кГц / 8; ускорение чаще 1 кГц не обновляется).
static bool setup_chip(Sens& x, bool measure) {
  if (is_mpu(x)) {
    #ifdef MPU_BOOT_TEST
    if (!x.mpu.configure(Mpu6050::A4G, Mpu6050::G1000, 0, 2)) return false;
#else
    if (!x.mpu.configure(Mpu6050::A4G, Mpu6050::G1000, 7, 0)) return false;
#endif
    if (!x.mpu.fifo_begin()) x.fifo_bytes = 0;
    else if (measure) x.fifo_bytes = x.mpu.fifo_measure(1500);
    x.mpu.readback(x.cfg);
    return true;
  }
  if (!x.dev.configure(Icm20948::A4G, Icm20948::G1000, 0, 7)) return false;
  if (!x.dev.fifo_begin(false)) x.fifo_bytes = 0;
  else if (measure) x.fifo_bytes = x.dev.fifo_measure(1500);
  x.dev.mag_begin();
  x.dev.readback(x.cfg);
  return true;
}

static bool find_on(Sens& x, TwoWire& bus, uint8_t nbus, uint8_t sda, uint8_t scl) {
  x.bus = nbus;
  x.wire = &bus;
  x.sda = sda;
  x.scl = scl;
  for (uint8_t a : {(uint8_t)0x69, (uint8_t)0x68}) {
    if (!x.dev.begin(bus, a)) continue;
    x.chip = CHIP_ICM20948;
    if (!setup_chip(x, true)) return false;
    Serial.printf("P3 ICM-20948 bus %u at 0x%02x fifo=%d mag=%d cfg=%02x %02x %02x %02x %02x %02x\n", nbus, a, x.fifo_bytes,
                  x.dev.has_mag() ? 1 : 0, x.cfg[0], x.cfg[1], x.cfg[2], x.cfg[3], x.cfg[4], x.cfg[5]);
    return true;
  }
  for (uint8_t a : {(uint8_t)0x68, (uint8_t)0x69}) {   // GY-521: AD0 на GND — 0x68, на VCC — 0x69
    if (!x.mpu.begin(bus, a)) continue;
    x.chip = CHIP_MPU6050;
    if (!setup_chip(x, true)) return false;
    Serial.printf("P3 MPU-6050 bus %u at 0x%02x who=0x%02x%s fifo=%d cfg=%02x %02x %02x %02x %02x %02x\n", nbus, a,
                  x.mpu.who(), x.mpu.genuine() ? "" : " (clone)", x.fifo_bytes, x.cfg[0], x.cfg[1], x.cfg[2], x.cfg[3],
                  x.cfg[4], x.cfg[5]);
    return true;
  }
  return false;
}

// Шина или датчик зависли (датчик держит SDA в нуле после оборванного обмена — бывает у MPU-6050 при провале
// питания): если на шине больше никого (нет INA219, датчиков обода) — отпустить шину, 9 тактов SCL и STOP вручную, запустить
// шину заново; потом датчик — сброс и настройка заново. Задача окон стоит ~0,25 с. Буфер не перемеряем.
static void recover(Sens& x, int64_t now) {
  x.fails = 0;
  if (now - x.t_recover < RECOVER_GAP_US || !x.wire) return;
  x.t_recover = now;
  if (x.win) give_back(x);
  const bool alone = !bat::present() && !(x.bus == 0 && rim::present());   // на шине только этот датчик
  if (alone) {
    x.wire->end();
    pinMode(x.sda, INPUT_PULLUP);
    pinMode(x.scl, OUTPUT_OPEN_DRAIN);
    for (int k = 0; k < 9 && digitalRead(x.sda) == LOW; ++k) {
      digitalWrite(x.scl, LOW);
      delayMicroseconds(5);
      digitalWrite(x.scl, HIGH);
      delayMicroseconds(5);
    }
    pinMode(x.sda, OUTPUT_OPEN_DRAIN);   // STOP: SDA из нуля в единицу при SCL в единице
    digitalWrite(x.sda, LOW);
    delayMicroseconds(5);
    digitalWrite(x.scl, HIGH);
    delayMicroseconds(5);
    digitalWrite(x.sda, HIGH);
    delayMicroseconds(5);
    x.wire->begin(x.sda, x.scl, 400000);
  }
  const uint8_t a = imu_addr(x);
  const bool ok = (is_mpu(x) ? x.mpu.begin(*x.wire, a) : x.dev.begin(*x.wire, a)) && setup_chip(x, false);
  portENTER_CRITICAL(&s_mux);
  ++x.recov;
  portEXIT_CRITICAL(&s_mux);
  Serial.printf("P3 bus %u recover %s (%lu)\n", x.bus, ok ? "ok" : "failed", (unsigned long)x.recov);
  x.next_poll = esp_timer_get_time() + SLOW_US;
}

#ifdef MPU_BOOT_TEST
// Boot only, before the sampling task owns Wire. Probe both AD0 states at 100 kHz.

static void check_mpu_bus(TwoWire& bus, int n, int sda, int scl) {
  bus.setClock(100000);
  delay(10);
  int* p = probe[n];
  p[0] = gpio_get_level((gpio_num_t)sda);
  p[1] = gpio_get_level((gpio_num_t)scl);
  for (int i=0; i<2; ++i) {
    uint8_t addr = 0x68 + i;
    bus.beginTransmission(addr);
    bus.write(0x75);
    int err = bus.endTransmission(true);
    p[2+i] = err ? -err : (bus.requestFrom(addr, (size_t)1) == 1 ? bus.read() : -10);
  }
}
#endif
#ifdef BMI25_TEST
#ifdef BMI25_FOUR
#include "bmi25_four.h"
#ifdef BMI_WINDOWS
bool windowCommand(const char* line,unsigned id){return bmi25::receive(line,id);}
#ifdef BMI_DUAL
void clockTemperature(float temp,uint32_t at){bmi25::clockTemperature(temp,at);}
#endif
#endif
#else
#include "bmi25.h"
#endif
#endif
#ifdef BMI_CAL
#ifdef BMI_CAL_AIR
#include "bmi_cal_air.h"
#endif
#include "bmi_cal.h"
#ifdef BMI_STATIC4
#include "static_four.h"
#endif
#ifdef BMI_CAL_FAST
bool normPage(Out& o,unsigned page){return bcal::normPage(o,page);}
#endif
#endif
void begin(bool bus1_taken) {
#ifdef BMI160_PROBE
  // D4/D5 by default. Preserve known D1 builds independently of physical order.
  const int id = agent::device_id();
  SCL1_PIN = (id==22 || id==23) ? 2 : 6;
#endif
#ifdef BMI_CAL
#ifdef BMI_STATIC4
  staticFour::begin();s_present=0;return;
#else
  bcal::begin();s_present=1;return;
#endif
#endif
#ifdef BMI160_PROBE
  // Single dedicated diagnostic bus. No emulation or legacy IMU probes.
#ifdef BMI25_TEST
#ifdef BMI25_FOUR
#ifdef MPU_DUAL
  if(Wire.setBufferSize(512)<512 || Wire1.setBufferSize(512)<512)return;
  Wire.setTimeOut(20);
#endif
  Wire.begin(SDA1_PIN,SCL1_PIN,400000);
  Wire1.begin(SDA2_PIN,SCL2_PIN,400000);
  Wire1.setTimeOut(20);
#else
  Wire.begin(SDA2_PIN,SCL2_PIN,400000);
#endif
#ifdef BMI_DUAL
  if(!bmi25::beginDual())return;
#elif defined(BMI_RADIO)
  auto* storage=heap_caps_calloc(1,sizeof(bmi25::RadioBuffers),MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  bmi25::bytes=(uint8_t (*)[1024])heap_caps_calloc(4,1024,MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if(!storage||!bmi25::bytes)return;
  bmi25::buffers=new(storage) bmi25::RadioBuffers{};
  bmi25::mailbox=xQueueCreate(1,sizeof(wheel::Batch));
  if(!bmi25::mailbox || xTaskCreatePinnedToCore(bmi25::radioTask,"wheel",6144,nullptr,2,nullptr,0)!=pdPASS)return;
#endif
  xTaskCreatePinnedToCore(bmi25::run,"bmi25",6144,nullptr,3,nullptr,1);
#else
  Wire.begin(SDA2_PIN,SCL2_PIN,100000);
#endif
  Wire.setTimeOut(20);
  s_present=1;
  return;
#endif
  if (!bus1_taken) {                  // на D4/D5 уже работает датчик обода прежнего типа — шину не трогаем
    Wire.begin(SDA1_PIN, SCL1_PIN, 400000);
    Wire.setClock(400000);            // поиск датчиков обода мог оставить шину на 100 кГц
#ifdef MPU_BOOT_TEST
    check_mpu_bus(Wire, 0, SDA1_PIN, SCL1_PIN);
#endif
    s_s[0].ok = find_on(s_s[0], Wire, 0, SDA1_PIN, SCL1_PIN);
  }
  Wire1.begin(SDA2_PIN, SCL2_PIN, 400000);
#ifdef MPU_BOOT_TEST
  check_mpu_bus(Wire1, 1, SDA2_PIN, SCL2_PIN);
#endif
  s_s[1].ok = find_on(s_s[1], Wire1, 1, SDA2_PIN, SCL2_PIN);
#ifdef MPU_BOOT_TEST
  // One sampling task owns both devices. Prefer two addresses on D4/D5.
  if (s_s[0].ok && is_mpu(s_s[0]) && !s_s[1].ok) {
    Sens& y = s_s[1];
    uint8_t other = imu_addr(s_s[0]) == 0x68 ? 0x69 : 0x68;
    if (y.mpu.begin(Wire, other)) {
      y.bus = 0;
      y.wire = &Wire;
      y.sda = SDA1_PIN;
      y.scl = SCL1_PIN;
      y.chip = CHIP_MPU6050;
      y.ok = setup_chip(y, true);
    }
  }
#endif
  s_present = (s_s[0].ok || bus1_taken ? 1 : 0) | (s_s[1].ok ? 2 : 0);
  const bool emu = !s_present;        // датчиков нет: шумовой источник (заземление на агентах без датчика, docs/pair.md)
  if (emu) s_present = 1;
  s_free = xQueueCreate(NPOOL, sizeof(Window*));
  s_ready = xQueueCreate(NPOOL, sizeof(Window*));
  for (int i = 0; i < NPOOL; ++i) {
    Window* w = (Window*)big_alloc(sizeof(Window));
    xQueueSend(s_free, &w, 0);
  }
  const int64_t now = esp_timer_get_time();
  for (Sens& x : s_s) x.t_k = now;
  if (bus1_taken) {                   // ICM-42688 обода: окна по показаниям задачи обода — только когда очереди готовы
    s_s[0].bus = 0;
    s_s[0].ok = true;
    s_s[0].fed = true;
    Serial.println("P3 ICM-42688 (rim, D4/D5): windows from rim samples, 200 Hz");
  }
  if (emu) {
    s_s[0].ok = true;
    s_s[0].emu = true;
    Serial.println("P3 no ICM-20948/MPU-6050: noise source (hardware RNG), windows by clock, 200 Hz");
  }
  xTaskCreatePinnedToCore(task, "p3", 4096, nullptr, 3, nullptr, 1);   // ядро счёта, выше счёта
}

static volatile uint32_t s_hr_n = 0, s_hr_ora = 0, s_hr_org = 0;   // 20-битных показаний; ИЛИ младших бит
static volatile uint32_t s_hr_bad = 0;                               // сбойных: младшие биты не нули — выброшены

// 17.12 вечер: разрядность — по паспорту ICM-42688, а не по данным. Раньше сдвиг выводился из ИЛИ младших бит всех
// показаний: одно сбойное показание (№6, опыт №72, 17:51) навсегда переключило на 20 бит — числа стали чётными,
// простых 3,8 → 0,2 на окно. Теперь: ускорение 18 бит (два нуля снизу), вращение 19 (один ноль); показание
// с ненулевыми младшими битами — сбой чтения, в окно не идёт (feed), счёт — s_hr_bad
void hires_shift(int& sha, int& shg, uint32_t& n) {
  n = s_hr_n;
  sha = 2;
  shg = 1;
}

static inline void rec_put(Window* win, const int16_t raw[6], const int32_t* v20) {
  const int i = win->n++;
  memcpy(win->rec[i], raw, sizeof win->rec[0]);
  if (v20) memcpy(win->h20[i], v20, sizeof win->h20[0]);
  else win->hr = 0;                   // запись без 20 бит — всё окно в 16 битах
}

void feed(int64_t now, const float a[3], const float w[3], const int16_t raw[6], float lsb, const int32_t* v20) {
  Sens& x = s_s[0];
  if (!x.fed) return;
  x.lsb = lsb;
  if (v20) {
    const uint32_t la = (uint32_t)(v20[0] | v20[1] | v20[2]) & 3u, lg = (uint32_t)(v20[3] | v20[4] | v20[5]) & 1u;
    s_hr_ora |= la;
    s_hr_org |= lg;
    ++s_hr_n;
    if (la | lg) {                    // сбой чтения: у ICM-42688 в 20-битном слове эти биты всегда нули — показание
      ++s_hr_bad;                     // выбросить целиком (ни в окно, ни в поиск входа)
      return;
    }
  }
  if (x.st == ST_WAIT) cal_add(x, now, a[0], a[1], a[2]);
  if (x.win && x.win->centered && (!s_on || x.win->batch_cid != s_batch_cid)) { fifo_gap(); return; }
  if (x.st == ST_IN_DIRECT) {         // окно идёт: показание — запись окна
    Window* win = x.win;
    if (win->n < MAXREC) rec_put(win, raw, v20);
    if (now >= x.t_end || win->n >= MAXREC) {
      win->dur_us = (uint32_t)(now - win->t_enter_us);
      push(x, now);                   // магнитометра у этой платы нет: поле в записи — нули
    }
    return;
  }
  const float wm = sqrtf(w[0] * w[0] + w[1] * w[1] + w[2] * w[2]);
#ifdef WHEEL_BATCH_HZ
  constexpr float alpha = WHEEL_BATCH_HZ == 1000 ? .010206f : WHEEL_BATCH_HZ == 500 ? .020308f : .05f;
#else
  constexpr float alpha = .05f;
#endif
  x.w = x.w_ok ? (1-alpha) * x.w + alpha * wm : wm;   // 200 Гц: то же сглаживание по времени, что 0,8/0,2 при 50 Гц
  x.w_ok = true;
  const float ax = a[0] - s_cb[0][0], ay = a[1] - s_cb[0][1], az = a[2] - s_cb[0][2];
  decide(x, 0, now, sqrtf(ax * ax + ay * ay + az * az));
  if (x.st == ST_IN_DIRECT && x.win && x.win->n == 0)   // окно началось на этом показании — оно первая запись
    rec_put(x.win, raw, v20);
}

uint8_t present() { return s_present; }

void gate(bool open) { s_gate = open; }

uint16_t period_ms() {
  float w = 0;
  int n = 0;
  for (const Sens& x : s_s)
    if (x.ok && x.w_ok && x.w >= W_MIN) { w += x.w; ++n; }
  if (!n) return 0;
  const float ms = 2000.0f * (float)PI / (w / n);
  return ms > 65535.0f ? 65535 : (uint16_t)ms;
}

void configure(const GenConfig& c) {
  s_batch_cid = c.cid;
#ifdef WHEEL_BATCH_HZ
  s_center = c.p3 == 1 && !c.hs && c.nx == 1 && c.ea && c.vl <= 1;
#endif
  s_win = c.win;
  s_wo = c.wo;
  s_fm = c.fm;
  s_mg = c.mg;
  s_ea = c.ea;
  s_wd = c.wd;
  s_mode = c.p3 ? c.p3 : 1;
  s_pc = c.pc;
  for (int i = 0; i < NSENS && i < 2; ++i)
    for (int j = 0; j < 3; ++j) s_cb[i][j] = c.cb[i][j] * 1e-4f;   // 0,1 мg → g
  s_on = c.p3 && c.run && !c.pc && !c.rb;      // калибровка: окон нет — показания идут в отрезки без пропусков
}

bool take(Window*& w, TickType_t wait) {
  if (!s_ready) {
    vTaskDelay(wait);
    return false;
  }
  return xQueueReceive(s_ready, &w, wait) == pdTRUE;
}

void release(Window* w) {
  if (w) xQueueSend(s_free, &w, 0);
}

int record(const Window& w, int i, uint8_t out[RECMAX]) {
  memcpy(out, w.rec[i], 12);
  if (!w.mg) return 12;               // 6 чисел: ускорение и вращение
  memcpy(out + 12, w.mag, 6);         // 9 чисел: и поле после окна (нет замера — нули)
  return 18;
}

bool fit_top(const float* m, int n, float dt, float& t0) {
  if (n < 7 || dt <= 0) return false;
  // Для данного t0: m ≈ A + B·|t − t0| — A и B наименьшими квадратами, итог — сумма квадратов остатков
  auto sse = [&](float c, float& B) {
    float su = 0, sm = 0, suu = 0, sum = 0;
    for (int i = 0; i < n; ++i) {
      const float u = fabsf((i + 0.5f) * dt - c);
      su += u; sm += m[i]; suu += u * u; sum += u * m[i];
    }
    const float vu = suu - su * su / n;
    B = vu > 0 ? (sum - su * sm / n) / vu : 0;
    const float A = (sm - B * su) / n;
    float e = 0;
    for (int i = 0; i < n; ++i) {
      const float r = m[i] - A - B * fabsf((i + 0.5f) * dt - c);
      e += r * r;
    }
    return e;
  };
  int bi = -1;
  float be = 1e30f, B;
  for (int i = 0; i < n; ++i) {         // грубо — по записям
    const float e = sse((i + 0.5f) * dt, B);
    if (e < be) { be = e; bi = i; }
  }
  if (bi < 2 || bi > n - 3) return false;   // дно у края окна: галочка не целиком
  float bc = (bi + 0.5f) * dt;
  for (int k = -8; k <= 8; ++k) {       // точно — шагом в 1/8 записи
    const float c = (bi + 0.5f + k / 8.0f) * dt;
    const float e = sse(c, B);
    if (e < be) { be = e; bc = c; }
  }
  sse(bc, B);
  if (B <= 0) return false;             // не галочка: нет спуска к верху и подъёма после
  t0 = bc;
  return true;
}

// ---------- калибровка медленным вращением: окружность тяжести по отрезку (эталон — server/p3cal.py, seg_fit) ----------
// Колесо крутится ровно: в осях датчика f = сдвиг + центростремительное (стоит) + тяжесть (1 g, делает круг за оборот).
// Точки отрезка лежат на окружности радиусом ≈ 1 g; её центр = сдвиг + ω²r/g к оси колеса. Ориентация и гироскоп не нужны.
// Сервер по центрам на 2–3 скоростях отделяет сдвиг (не зависит от ω) от центростремительного (растёт как ω²).

static void jacobi3(double a[3][3], double lam[3], double v[3][3]) {
  for (int i = 0; i < 3; ++i)
    for (int j = 0; j < 3; ++j) v[i][j] = i == j ? 1.0 : 0.0;
  static const int PQ[3][2] = {{0, 1}, {0, 2}, {1, 2}};
  for (int it = 0; it < 20; ++it) {
    if (fabs(a[0][1]) + fabs(a[0][2]) + fabs(a[1][2]) < 1e-15) break;
    for (const auto& pq : PQ) {
      const int p = pq[0], q = pq[1];
      if (fabs(a[p][q]) < 1e-18) continue;
      const double th = 0.5 * atan2(2 * a[p][q], a[q][q] - a[p][p]);
      const double c = cos(th), s = sin(th);
      for (int k = 0; k < 3; ++k) {
        const double akp = a[k][p], akq = a[k][q];
        a[k][p] = c * akp - s * akq;
        a[k][q] = s * akp + c * akq;
      }
      for (int k = 0; k < 3; ++k) {
        const double apk = a[p][k], aqk = a[q][k];
        a[p][k] = c * apk - s * aqk;
        a[q][k] = s * apk + c * aqk;
      }
      for (int k = 0; k < 3; ++k) {
        const double vkp = v[k][p], vkq = v[k][q];
        v[k][p] = c * vkp - s * vkq;
        v[k][q] = s * vkp + c * vkq;
      }
    }
  }
  for (int i = 0; i < 3; ++i) lam[i] = a[i][i];
}

static double det3(const double m[3][3]) {
  return m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) +
         m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
}

static void cal_fit(Sens& x) {
  const int n = x.cn;
  if (n < 60) return;
  const Sens::CalPt* P = x.cbuf;
  const double q = 1.0 / CAL_Q;
  double mu[3] = {0, 0, 0};
  for (int i = 0; i < n; ++i)
    for (int j = 0; j < 3; ++j) mu[j] += P[i].f[j] * q;
  for (int j = 0; j < 3; ++j) mu[j] /= n;
  double cov[3][3] = {};
  for (int i = 0; i < n; ++i) {
    double d[3];
    for (int j = 0; j < 3; ++j) d[j] = P[i].f[j] * q - mu[j];
    for (int j = 0; j < 3; ++j)
      for (int k = 0; k < 3; ++k) cov[j][k] += d[j] * d[k];
  }
  for (int j = 0; j < 3; ++j)
    for (int k = 0; k < 3; ++k) cov[j][k] /= n;
  double lam[3], V[3][3];
  jacobi3(cov, lam, V);
  int k0 = 0, k1 = 1, k2 = 2;          // по возрастанию разброса: k0 — ось плоскости
  if (lam[k0] > lam[k1]) { int t = k0; k0 = k1; k1 = t; }
  if (lam[k1] > lam[k2]) { int t = k1; k1 = k2; k2 = t; }
  if (lam[k0] > lam[k1]) { int t = k0; k0 = k1; k1 = t; }
  if (lam[k1] < 0.02) return;           // точки не обходят круг: колесо стоит или дуга мала
  double e1[3], e2[3], nr[3];
  for (int j = 0; j < 3; ++j) { e1[j] = V[j][k2]; e2[j] = V[j][k1]; nr[j] = V[j][k0]; }
  double sxx = 0, syy = 0, sxy = 0, sx = 0, sy = 0, sxz = 0, syz = 0, sz = 0;
  for (int i = 0; i < n; ++i) {
    double xx = 0, yy = 0;
    for (int j = 0; j < 3; ++j) {
      const double d = P[i].f[j] * q - mu[j];
      xx += d * e1[j];
      yy += d * e2[j];
    }
    const double z = xx * xx + yy * yy;
    sxx += xx * xx; syy += yy * yy; sxy += xx * yy; sx += xx; sy += yy;
    sxz += xx * z; syz += yy * z; sz += z;
  }
  const double M[3][3] = {{sxx, sxy, sx}, {sxy, syy, sy}, {sx, sy, (double)n}};
  const double Y[3] = {sxz, syz, sz};
  const double D = det3(M);
  if (fabs(D) < 1e-12) return;
  double sol[3];
  for (int c = 0; c < 3; ++c) {
    double Mc[3][3];
    for (int r = 0; r < 3; ++r)
      for (int k = 0; k < 3; ++k) Mc[r][k] = k == c ? Y[r] : M[r][k];
    sol[c] = det3(Mc) / D;
  }
  const double cx = sol[0] / 2, cy = sol[1] / 2, r2 = sol[2] + cx * cx + cy * cy;
  if (r2 <= 0) return;
  const double R = sqrt(r2);
  // отклонение от окружности; угол точки во времени — его наклон и есть скорость вращения
  double ss = 0, st = 0, sa = 0, stt = 0, sta = 0, saa = 0, acc = 0, prev = 0;
  for (int i = 0; i < n; ++i) {
    double xx = 0, yy = 0;
    for (int j = 0; j < 3; ++j) {
      const double d = P[i].f[j] * q - mu[j];
      xx += d * e1[j];
      yy += d * e2[j];
    }
    const double dr = hypot(xx - cx, yy - cy) - R;
    ss += dr * dr;
    const double an = atan2(yy - cy, xx - cx);
    if (i) {
      double d = an - prev;
      if (d > PI) d -= 2 * PI;
      else if (d < -PI) d += 2 * PI;
      acc += d;
    }
    prev = an;
    const double t = P[i].t * 1e-6;
    st += t; sa += acc; stt += t * t; sta += t * acc; saa += acc * acc;
  }
  const double vt = stt - st * st / n;
  if (vt <= 0) return;
  const double w = (sta - st * sa / n) / vt;
  const double va = saa - sa * sa / n;
  double res = (va - w * w * vt) / n;     // разброс угла около прямой
  if (res < 0) res = 0;
  double c[3];
  for (int j = 0; j < 3; ++j) c[j] = mu[j] + cx * e1[j] + cy * e2[j];
  int32_t out[13];
  out[1] = n;
  out[2] = (int32_t)lround(fabs(acc) / (2 * PI) * 100);
  out[3] = (int32_t)lround(fabs(w) * 1000);
  for (int j = 0; j < 3; ++j) out[4 + j] = (int32_t)lround(c[j] * 1e6);
  for (int j = 0; j < 3; ++j) out[7 + j] = (int32_t)lround(nr[j] * 1000);
  out[10] = (int32_t)lround(R * 1e6);
  out[11] = (int32_t)lround(sqrt(ss / n) * 1e6);
  out[12] = (int32_t)lround(sqrt(res) * 1000);
  portENTER_CRITICAL(&s_mux);
  out[0] = (int32_t)++x.cseq;
  memcpy(x.cal, out, sizeof out);
  portEXIT_CRITICAL(&s_mux);
}

// Показание датчика (g, без вычета сдвига) — в отрезок калибровки. Зовут задача окон и задача обода (feed), каждая
// для своего датчика; отрезок 6 с — посчитать окружность и начать новый.
static void cal_add(Sens& x, int64_t now, float ax, float ay, float az) {
  if (!s_pc) {
    x.cn = 0;
    return;
  }
  if (!x.cbuf) {
    const size_t sz = sizeof(Sens::CalPt) * CALN;
    x.cbuf = (Sens::CalPt*)heap_caps_calloc(1, sz, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!x.cbuf) x.cbuf = (Sens::CalPt*)calloc(1, sz);
    if (!x.cbuf) return;              // памяти нет — без калибровки (окна не страдают)
  }
  if (!x.cn) x.c_t0 = now;
  if (x.cn < CALN) {
    Sens::CalPt& p = x.cbuf[x.cn++];
    const float v[3] = {ax, ay, az};
    for (int j = 0; j < 3; ++j) {
      float s = v[j] * CAL_Q;
      if (s > 32767.0f) s = 32767.0f;
      if (s < -32767.0f) s = -32767.0f;
      p.f[j] = (int16_t)lroundf(s);
    }
    p.t = (uint32_t)(now - x.c_t0);
  }
  if (now - x.c_t0 >= CAL_SEG_US) {
    cal_fit(x);
    x.cn = 0;
  }
}

bool window_open() {
  for (const Sens& x : s_s)
    if (x.st == ST_IN_FIFO || x.st == ST_IN_DIRECT) return true;
  return false;
}

void found(const Window& w, int i, const uint8_t* num, const uint8_t* sham, uint8_t ax) {
  if(!s_find) return;
  Find f;
  memcpy(f.num, num, sizeof f.num);
  memcpy(f.sham, sham, sizeof f.sham);
  f.sensor = w.sensor;
  f.ax = ax;
  f.idx = (uint16_t)i;
  f.seq = w.seq;
  f.t_us = w.t_enter_us + (w.n ? (int64_t)w.dur_us * i / w.n : 0);
  portENTER_CRITICAL(&s_mux);
  s_find[s_nfind % NFIND] = f;
  ++s_nfind;
  portEXIT_CRITICAL(&s_mux);
}

void done(const Window& w, uint32_t cands, uint32_t primes, uint32_t us) {
  Sens& x = s_s[w.sensor < NSENS ? w.sensor : 0];
  portENTER_CRITICAL(&s_mux);
  x.cands += cands;
  x.primes += primes;
  x.us += us;
  portEXIT_CRITICAL(&s_mux);
}

int finds(Find* out, int max) {
  if(!s_find || !out || max<=0)return 0;
  portENTER_CRITICAL(&s_mux);
  const uint32_t total = s_nfind;
  int n = total < (uint32_t)NFIND ? (int)total : NFIND;
  if (n > max) n = max;
  for (int i = 0; i < n; ++i) out[i] = s_find[(total - n + i) % NFIND];
  portEXIT_CRITICAL(&s_mux);
  return n;
}

void totals(uint32_t& wins, uint32_t& drop, uint32_t& err) {
  wins = drop = err = 0;
  for (int i = 0; i < NSENS; ++i) {
    Sens& x = s_s[i];
    if (!x.ok) continue;
    portENTER_CRITICAL(&s_mux);
    wins += x.wins;
    drop += x.drop;
    portEXIT_CRITICAL(&s_mux);
    err += x.fed || x.emu ? 0 : imu_errors(x);
  }
}

#ifdef BMI160_PROBE
static bool bmiRead(uint8_t addr,uint8_t reg,uint8_t* data,size_t len){
  Wire.beginTransmission(addr);
  Wire.write(reg);
  if(Wire.endTransmission(false)!=0 || Wire.requestFrom(addr,len)!=len)return false;
  while(len--) *data++=Wire.read();
  return true;
}
static void bmiProbe(Out& o){
  uint8_t id,pmu,xyz[6];
  add(o,",\"s\":[],\"bmi160\":[");
  for(int a=0x68;a<=0x69;a++){
    if(a!=0x68)add(o,",");
    if(!bmiRead(a,0,&id,1)){add(o,"[%d,-1]",a);continue;}
    add(o,"[%d,%u",a,id);
    if(id==0xd1 && bmiRead(a,3,&pmu,1)){
      add(o,",%u",pmu);
      if((pmu&0x30)!=0x10){
        Wire.beginTransmission(a);
        Wire.write(0x7e); Wire.write(0x11);
        Wire.endTransmission();
      }else if(bmiRead(a,0x12,xyz,6)){
        for(int k=0;k<6;k+=2)add(o,",%d",int(int16_t(xyz[k]|(xyz[k+1]<<8))));
      }
    }
    add(o,"]");
  }
  add(o,"]");
}
#endif
void add_tel(Out& o) {
#ifdef BMI_CAL
  bcal::tel(o);return;
#endif
#ifdef BMI160_PROBE
#ifdef BMI25_TEST
  bmi25::tel(o);
#else
  bmiProbe(o);
#endif
  return;
#endif
#ifdef MPU_BOOT_TEST
  if (long_tel(o)) return;
#endif
  add(o, ",\"pc\":%u", (unsigned)s_pc);
  {
    int sha, shg;
    uint32_t n;
    hires_shift(sha, shg, n);         // 20 бит: показаний, ИЛИ младших бит ускорения и вращения, сдвиги, сбойных
    add(o, ",\"hr\":[%lu,%lu,%lu,%d,%d,%lu]", (unsigned long)n, (unsigned long)s_hr_ora, (unsigned long)s_hr_org, sha, shg,
        (unsigned long)s_hr_bad);     // …, сбойных показаний (выброшены)
  }
#ifdef MPU_BOOT_TEST
  for (int b=0;b<2;++b) {
    int* p = probe[b];
    add(o, ",\"bus%d\":[%d,%d,%d,%d]", b, p[0], p[1], p[2], p[3]);
  }
  for (int b=0;b<4;++b) {
    auto r = bench[b];
    if (r[0]) add(o, ",\"test%d\":[%u,%u,%u,%u,%u,%u,%u,%d,%d,%d]", b,
      r[0],r[1],r[2],r[3],r[4],r[5],r[6],(int)r[7],(int)r[8],(int)r[9]);
  }
#endif
  add(o, ",\"on\":%d,\"win\":%u,\"wo\":%d,\"fm\":%u,\"mg\":%u,\"ea\":%u,\"wd\":%u,\"free\":%u,\"finds\":%lu,\"s\":[",
      s_on ? (int)s_mode : 0, (unsigned)s_win, (int)s_wo, (unsigned)s_fm, (unsigned)s_mg, (unsigned)s_ea, (unsigned)s_wd, s_free ? (unsigned)uxQueueMessagesWaiting(s_free) : 0,
      (unsigned long)s_nfind);
  bool first = true;
  for (int i = 0; i < NSENS; ++i) {
    Sens& x = s_s[i];
    if (!x.ok) continue;
    uint32_t wins, drop, trunc, recs, cands, primes, nohit, ntop, tt;
    int16_t pos;
    float pav;
    uint64_t us;
    int32_t last[8];
    portENTER_CRITICAL(&s_mux);
    nohit = x.nohit; ntop = x.ntop; pos = x.pos; pav = x.pav; tt = x.tt;
    wins = x.wins; drop = x.drop; trunc = x.trunc; recs = x.recs; cands = x.cands; primes = x.primes; us = x.us;
    memcpy(last, x.last, sizeof last);
    portEXIT_CRITICAL(&s_mux);
    const bool chip = !x.fed && !x.emu;
    add(o, "%s{\"i\":%d,\"src\":%u,\"bus\":%u,\"chip\":%u,\"addr\":%u,\"who\":%u,\"fifo\":%d,\"mag\":%d,\"err\":%lu,"
           "\"ovf\":%lu,\"recov\":%lu,\"cfg\":[%u,%u,%u,%u,%u,%u]",
        first ? "" : ",", i, x.fed ? 1 : x.emu ? 2 : 0, x.bus, (unsigned)x.chip, chip ? imu_addr(x) : 0,
        chip ? imu_who(x) : 0, x.fifo_bytes, chip && imu_has_mag(x) ? 1 : 0, (unsigned long)(chip ? imu_errors(x) : 0),
        (unsigned long)(is_mpu(x) ? x.mpu.overflows() : 0), (unsigned long)x.recov, x.cfg[0], x.cfg[1], x.cfg[2], x.cfg[3],
        x.cfg[4], x.cfg[5]);
    int32_t cal[13];
    portENTER_CRITICAL(&s_mux);
    memcpy(cal, x.cal, sizeof cal);
    portEXIT_CRITICAL(&s_mux);
    if (i < 2 && (s_cb[i][0] || s_cb[i][1] || s_cb[i][2]))
      add(o, ",\"cb\":[%ld,%ld,%ld]", lroundf(s_cb[i][0] * 1e4f), lroundf(s_cb[i][1] * 1e4f), lroundf(s_cb[i][2] * 1e4f));
    if (cal[0])                       // последний отрезок калибровки (сервер берёт новые по номеру)
      add(o, ",\"cal\":[%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld]", (long)cal[0], (long)cal[1], (long)cal[2],
          (long)cal[3], (long)cal[4], (long)cal[5], (long)cal[6], (long)cal[7], (long)cal[8], (long)cal[9], (long)cal[10],
          (long)cal[11], (long)cal[12]);
    add(o, ",\"st\":%u,\"w\":%.3f,\"k\":%.3f,\"a\":%.3f,\"wins\":%lu,\"drop\":%lu,\"trunc\":%lu,\"recs\":%lu,\"cands\":%lu,"
           "\"primes\":%lu,\"us\":%llu,\"nohit\":%lu,\"ntop\":%lu,\"pos\":%d,\"pav\":%d,\"tt\":%lu,"
           "\"last\":[%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld]}",
        (unsigned)x.st, x.w, x.k_ok ? x.k : 0.0f, x.a_now, (unsigned long)wins, (unsigned long)drop, (unsigned long)trunc,
        (unsigned long)recs, (unsigned long)cands, (unsigned long)primes, (unsigned long long)us, (unsigned long)nohit, (unsigned long)ntop, (int)pos,
        (int)lroundf(pav), (unsigned long)tt, (long)last[0],
        (long)last[1], (long)last[2], (long)last[3], (long)last[4], (long)last[5], (long)last[6], (long)last[7]);
    first = false;
  }
  add(o, "]");
}

}  // namespace p3
