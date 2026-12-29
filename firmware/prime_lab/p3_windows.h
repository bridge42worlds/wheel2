// Фаза 3: окна невесомости по датчикам (docs/phase3.md).
//
// На агенте до двух датчиков ICM-20948 или MPU-6050 (модуль GY-521, docs/wiring.md), каждый на своём канале I2C: первый — D4 (SDA), D5 (SCL), второй —
// D8 (SDA), D9 (SCL). Окно считается по каждому датчику отдельно: агент сам опрашивает датчик, видит вход в
// зону (модуль ускорения два опроса подряд ниже порога ea — от того, как повёрнут датчик, не зависит), снимает
// записи ровно wd мс (обороты плавают — каждый вход ловится заново, без прогноза по периоду), а верх находит потом
// по самим записям: модуль ускорения у верха — «галочка» |a| ≈ g·|θ|, её середина — верх. Записи снимаются так:
//   fm = 1 — из буфера самого датчика: при входе буфер сбрасывается, агент к датчику не обращается всё окно
//            и забирает буфер одним чтением после него;
//   fm = 0 — прямым чтением, запись за записью.
// После окна (при mg=1) читается магнитометр (у MPU-6050 его нет: поле в записи — нули). Снятое окно уходит ядру счёта: каждая запись целиком → SHA-256 → кандидат.
//
// Задача датчиков — на ядре счёта, выше счёта по приоритету: работа короткая, окно не пропускается из-за
// проверки чисел прошлого окна. Радио в окнах пока не выключается — залпы и общее время будут отдельным шагом.
#pragma once
#include "raw_pages.h"
#include <Arduino.h>
#include "config.h"
#include "jsonout.h"

namespace p3 {
#ifdef BMI_STATIC4
bool staticPage(Out&,uint32_t);
bool staticAck(const char*);
#endif
#if defined(BMI_WINDOWS) || defined(BMI_CAL_AIR)
bool windowCommand(const char*,unsigned);
#ifdef BMI_CAL_AIR
void captureTemperature(float,unsigned);
unsigned isolationRevision();
void isolationLog(Out&);
bool isolationDue();
void beginUpload();
bool uploadDone();
bool capturePage(Out&,unsigned);
void thresholdReport(Out&);
#endif
#ifdef BMI_DUAL
void clockTemperature(float temp,uint32_t at);
#endif
#endif

static const int NSENS = 2;
static const int MAXREC = 384;        // записей в одном окне: буфер датчика 4 кБ — 341 запись
static const int WLOG_MAX = 13;       // записей окна в журнал окон (hs=0): 6 + 13·18 = 240 байт — в запись журнала
static const int RECMAX = 18;         // запись в хеш: ax ay az gx gy gz (12 байт) и при mg=1 ещё mx my mz, int16 младшим байтом вперёд

void fifo_gap();
struct Window {
  bool centered;
  uint32_t batch_cid;                       // снятое окно
  uint8_t  sensor;                    // 0, 1
  uint8_t  fm;                        // как читали
  uint8_t  mg;                        // 1 — поле после окна идёт в каждую запись (9 чисел), 0 — без поля (6 чисел)
  uint16_t n;                         // записей
  uint32_t seq;                       // номер окна этого датчика
  int64_t  t_enter_us;                // вход в зону, часы платы
  int64_t  t_top_us;                  // когда датчик прошёл верх: по записям окна (середина «галочки»), не нашёлся —
                                      // середина окна (вход по ea) или вход + путь до верха (вход по win)
  int16_t  top_pos;                   // где в окне лёг верх, ‰ длины окна (500 — посередине); −1 — не найден
  float    rec_us;                    // мкс между записями окна
  uint32_t dur_us;                    // сколько длилось окно
  float    w;                         // скорость вращения на входе, рад/с
  float    a_enter;                   // ускорение на входе, g
  float    a_min;                     // наименьшее ускорение в окне, g
  int16_t  mag[3];                    // поле сразу после окна, сырые отсчёты
  bool     has_mag;
  int16_t  rec[MAXREC][6];            // ax ay az gx gy gz
  // 17.12: те же записи полной разрядности — 20-битные слова датчика со знаком (ICM-42688 обода, FIFO пакетами 4);
  // hr = 0 — 20-битных нет (другой датчик, шумовой источник или пакет пропал): здесь те же 16 бит, что в rec
  uint8_t  hr;
  int32_t  h20[MAXREC][6];
};

struct Find {                         // найденное простое — строка таблицы находок
  uint8_t  num[32];
  uint8_t  sham[32];                   // составное того же окна — для контрольного залпа
  uint8_t  sensor;
  uint8_t  ax;                        // без хеша: какое число записи — 0–2 ускорение x y z, 3–5 вращение, 6 — модуль ускорения
  uint16_t idx;                       // номер записи в окне
  uint32_t seq;                       // номер окна датчика
  int64_t  t_us;                      // момент записи (вход в окно + номер записи / частота), часы платы
};
#ifdef WHEEL_BATCH_HZ
static const int NFIND = rawpages::perWindow(MAXREC);
#else
static const int NFIND = 64;
#endif          // таблица находок: последние NFIND

// После rim::begin() и bat::begin(): найти датчики, измерить их буфер, запустить задачу. bus1_taken — на D4/D5 уже
// работает датчик обода прежнего типа (ICM-42688): первую шину не трогаем, а окна датчика 0 считаем по его
// показаниям — их сюда отдаёт задача обода (feed), 200 в секунду (старая установка, docs/pair.md). Датчиков нет
// совсем — шумовой источник (src 2): записи из аппаратного ГСЧ 200 в секунду, окна по часам платы — при p3=1 раз
// в оборот 0,82 с в одной фазе («прохождение невесомости»), при p3=2 в случайные моменты (заземление, docs/pair.md).
void    begin(bool bus1_taken);
// Показание ICM-42688 обода (задача rim_sensors, 200 Гц): a — g, w — рад/с, raw — ax ay az gx gy gz, lsb — отсчётов на g.
// Окно — те же правила, что у ICM-20948 (вход по порогу ускорения или случайный момент), записи — прямым чтением.
// v20 — то же показание полной разрядности (20-битные слова со знаком из FIFO) или nullptr.
void    feed(int64_t now, const float a[3], const float w[3], const int16_t raw[6], float lsb, const int32_t* v20 = nullptr);
// Сколько младших бит 20-битных слов ни разу не были единицей (ускорение, вращение) — сдвиг до разрядности датчика;
// n — сколько 20-битных показаний видели. Пока n < 200 — 0, 0.
void    hires_shift(int& sha, int& shg, uint32_t& n);
uint8_t present();                    // бит на датчик
void    configure(const GenConfig& c);   // p3, run, win, wo, fm, mg, ea, wd — на ходу
// Верх по записям окна: середина «галочки» модуля ускорения (две прямые с одним наклоном по обе стороны).
// m — модуль ускорения записей, g; n записей через dt мкс, первая — в dt/2 от входа. t0 — верх, мкс от входа.
// false — записей мало, галочки нет (нет спуска и подъёма) или дно у края окна.
bool    fit_top(const float* m, int n, float dt, float& t0);
bool    window_open();                // идёт окно хотя бы одного датчика этой платы (по попаданиям: эфир молчит)
void    gate(bool open);              // залп: окна разрешены только в накачке (volley.cpp)
uint16_t period_ms();                 // период оборота по датчикам, мс; 0 — колесо стоит

// ---- ядро счёта ----
bool take(Window*& w, TickType_t wait);    // забрать снятое окно; после обработки — release
void release(Window* w);
int  record(const Window& w, int i, uint8_t out[RECMAX]);   // запись i окна — как она идёт в хеш; возвращает длину (12 или 18)
void found(const Window& w, int i, const uint8_t* num, const uint8_t* sham, uint8_t ax = 0);   // простое (и составное рядом) — в таблицу
void done(const Window& w, uint32_t cands, uint32_t primes, uint32_t us);   // итог окна — в счётчики

// ---- телеметрия ----
void add_tel(Out& o);                 // тело пакета "p3"
#ifdef BMI_CAL_FAST
bool normPage(Out& o,unsigned page);
#endif
void totals(uint32_t& wins, uint32_t& drop, uint32_t& err);   // по всем датчикам: окон, пропавших окон, ошибок шины
int  finds(Find* out, int max);       // снимок таблицы находок (для залпа)

}  // namespace p3
