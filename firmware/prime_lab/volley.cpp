#include "volley.h"
#include "group.h"
#include "p3_windows.h"
#include "rim_sensors.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "esp_now.h"
#include "esp_random.h"
#include "mbedtls/sha256.h"
#include "esp_heap_caps.h"

// 16.12: крупные буферы залпа — во внешней памяти (PSRAM): во внутренней не оставалось места под стек задачи связи
// (её создание молча не удавалось — плата в сети, но серверу не пишет). Нет PSRAM — обычная память.
static void* ps_zalloc(size_t n) {
  void* p = heap_caps_calloc(1, n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return p ? p : calloc(1, n);
}

namespace vl {

static const uint16_t SLOT_US = 3000;           // слот участника в такте
static const int      MAX_OWN = 15;             // своих находок в кадре такта 1 (36 байт на находку)
static const int      MAX_TAB = 60;             // строк общей таблицы в кадре такта 2 (9 байт на строку)
static const int      MAX_TAKTS = 1 + 2 * 4;    // такт 1 и до четырёх пар
static const int64_t  GATE_US = 100000;         // окна датчиков закрываются за 100 мс до залпа
static const int64_t  GATE_RAW_US = 40000;      // без хеша (hs=0): 5 чисел по 96 бит проверяются за 1–2 мс — хватит 40 мс
static const int      NOFF = 4;                 // меток в оценке разницы часов
// Такт излучения (настройка ve) — перед тактом 1: платы без роутера расходятся по каналам 1, 6, 11 (по номеру слота)
// и в один миг передают свои находки; друг друга в этот миг не слышат. Потом все возвращаются на общий канал.
// От начала залпа: 0 — уйти на свой канал, 4 мс — кадр, 6–10 мс — назад, 12 мс — такт 1.
static const uint32_t EMIT_US = 12000;
static const uint8_t  EMIT_CH[3] = {1, 6, 11};
static const int      K_EMIT = 255;             // «номер такта» в кадре излучения
// По попаданиям (vl = 2)
static const int      P_NUMS = 4;               // чисел в кадре находки (больше в одном окне — почти не бывает)
static const int      P_ROWS = 20;              // строк таблицы в кадре излучения
static const int      P_PEND = 6;               // посчитанных окон, ждущих своей щели
static const int      P_KEEP = 32;              // строк таблицы в памяти (за оборот их ~7 на оба колеса)
static const int64_t  P_MARGIN_US = 1000;       // от конца чужого окна до кадра находки — не меньше
static const int64_t  P_AIR_FROM = 3000, P_AIR_TO = 6000;    // от кадра находки: 0–3 мс пачка таблиц (99 % — 2,6 мс
                                                // на 24 Мбит/с), 3–6 мс — запас: телеметрия, метка, посредник
static const int64_t  P_USE_US = P_AIR_TO;      // сколько щели занимает одна находка — ставится в середину щели
static const int64_t  P_IDLE_US = 1500000;      // находок нет так долго — эфир свободен (колесо стоит, окон нет)
static const int64_t  P_REP_US = 1000000;       // отчёт ведущего серверу — раз в секунду
static const int64_t  P_SYNC_US = 1000000;      // метка времени ведущего — раз в секунду, в запасе щели
static const int      P_BODY = 160;             // тело кадра находки: P_NUMS чисел по 32 байта или (без хеша) C_NUMS по 4
// Накопление (va = 1): находка сразу после своего окна, таблица — за весь опыт, излучается целиком кусками
static const int      C_MAX = 8192;             // строк таблицы (≈27 мин при ~5 простых в секунду на оба колеса)
static const int      C_ROWS = 140;             // строк в кадре таблицы (по 4 байта: кадр ≤ 600 байт)
static const int      C_NUMS = 40;              // чисел в кадре находки без хеша (4 байта: запись << 3 | ось, значение 3 байта)
static const int      C_INFLIGHT = 4;           // кадров таблицы в очереди радио одновременно (остальное — по мере ухода)
static const int64_t  C_AIR_GAP = 10000;        // эфир свободен для телеметрии и метки: 10 мс без кадров таблицы

#pragma pack(push, 1)
struct Sync {                                   // метка ведущего
  uint8_t  h[group::HDR_LEN];
  uint32_t vid, cyc;                            // номер настройки, номер залпа
  int64_t  t_tx, t0;                            // время ведущего: сейчас и начало залпа
  uint16_t slot_us;
  uint8_t  nslots, pairs, kind;                 // kind: 0 — настоящий залп, 1 — контрольный
  uint16_t srv_ms;                              // окно сервера после залпа
  uint32_t len_ms;                              // длина цикла (для пропущенной метки)
  uint16_t pre_us;                              // такт излучения перед тактом 1, мкс (0 — нет)
};
struct Vol {                                    // кадр участника
  uint8_t  h[group::HDR_LEN];
  uint32_t vid, cyc;
  uint8_t  takt, slot, kind, n;
  uint16_t rev_ms;                              // период оборота у участника — ведущему, чтобы считать накачку
  uint8_t  data[1];
};
struct E1 { uint8_t num[32]; uint8_t sensor, pad; uint16_t dt_ms; };   // такт 1: число, датчик, мс от начала накачки
struct E2 { uint8_t author; uint8_t dg[8]; };                          // такт 2: автор и начало числа
struct E3 { uint8_t ck[8]; uint8_t cnt; };                             // такт 3: сумма таблицы и число строк
struct Pass {                                   // по попаданиям: находка окна — шлёт один, слушают все
  uint8_t  h[group::HDR_LEN];
  uint32_t vid;
  uint8_t  k, sensor, n, kind;                  // К датчика (0 — не задан), датчик платы, чисел, 0 настоящие / 1 контрольные
  uint8_t  fmt;                                 // 0 — числа по 32 байта; 1 — без хеша по 4 (запись << 3 | ось, значение 3 байта)
  uint32_t seq;                                 // номер окна датчика
  int64_t  t_top;                               // верх, часы ведущего (0 — время ещё не поймано)
  uint16_t rev_ms;                              // оборот по датчикам платы
  Status   st;                                  // состояние платы — посреднику
  uint8_t  body[P_BODY];                        // числа (n штук)
};
struct PRow { uint8_t k; uint16_t seq; uint8_t dg[8]; };               // строка таблицы: К, окно, начало числа
struct Tab {                                    // по попаданиям: таблица агента целиком — излучают все разом
  uint8_t  h[group::HDR_LEN];
  uint32_t vid;
  uint8_t  k, n;                                // по чьей находке излучено (К); строк
  uint16_t seq;                                 // окно той находки (младшие 16 бит)
  PRow     row[P_ROWS];
};
struct CTab {                                   // накопление: кусок всей таблицы агента — излучают все разом
  uint8_t  h[group::HDR_LEN];
  uint32_t vid;
  uint8_t  k;                                   // по чьей находке излучено (К)
  uint16_t seq;                                 // окно той находки (младшие 16 бит)
  uint16_t part, parts, total;                  // кусок, сколько кусков, строк в таблице на начало излучения
  uint8_t  n;                                   // строк в куске
  uint8_t  row[C_ROWS * 4];                     // строка: К << 3 | ось, значение 3 байта старшим вперёд
};
#pragma pack(pop)

#ifdef BMI_MOTOR_BRIDGE
// Same wire format as the calibration-only leader, with no volley schedule.
// State belongs exclusively to the communication loop.
static uint32_t clockUntil, clockNext, clockGroup, clockCount, clockSent, clockFailed;
bool clockCommand(const char* line) {
  if (!strcmp(line,"BCLOCK stop")) { clockGroup=0; return true; }
  unsigned long id, count, duration;
  char extra;
  if (sscanf(line,"BCLOCK %lu %lu %lu %c",&id,&count,&duration,&extra)!=3 ||
      !id || count<2 || count>12 || duration<15 || duration>540 || !group::clockPeer()) return false;
  uint32_t now=millis();
  if (clockGroup && int32_t(clockUntil-now)>0) return false;
  clockGroup=id; clockCount=count;
  clockNext=now; clockUntil=now+duration*1000;
  clockSent=clockFailed=0;
  return true;
}
void clockTick() {
  if (!clockGroup) return;
  uint32_t now=millis();
  if (int32_t(now-clockUntil)>=0) { clockGroup=0; return; }
  if (int32_t(now-clockNext)<0) return;
  clockNext=now+271;
  Sync frame{};
  frame.vid=clockGroup;
  frame.cyc=clockSent+clockFailed+1;
  frame.nslots=clockCount;
  frame.slot_us=SLOT_US;
  frame.t_tx=esp_timer_get_time();
  if (group::clockSend((uint8_t*)&frame,sizeof frame)) ++clockSent;
  else ++clockFailed;
}
void clockStatus(Out& o) {
  add(o,",\"bclk\":[%lu,%lu,%lu]",(unsigned long)clockGroup,
      (unsigned long)clockSent,(unsigned long)clockFailed);
}
#endif
static const size_t PASS_HDR = sizeof(Pass) - sizeof(((Pass*)nullptr)->body);
static const size_t CTAB_HDR = sizeof(CTab) - sizeof(((CTab*)nullptr)->row);
static const size_t TAB_HDR = sizeof(Tab) - sizeof(((Tab*)nullptr)->row);
static const size_t VOL_HDR = sizeof(Vol) - 1;
#pragma pack(push, 1)
struct Rly {                                    // кусок команды от посредника участнику
  uint8_t  h[group::HDR_LEN];
  uint8_t  to;                                  // номер адресата
  uint16_t seq;                                 // номер команды у посредника
  uint8_t  idx, cnt;                            // кусок и сколько их
  uint16_t total;                               // длина строки
  uint8_t  data[1];
};
#pragma pack(pop)
static const size_t RLY_HDR = sizeof(Rly) - 1;
static const int    RLY_FRAG = 480;             // байт строки в кадре
static const int    RLY_TEXT = 1100;            // наибольшая строка команды
struct RlyMsg { uint8_t to; uint8_t left; uint16_t seq, len; char text[RLY_TEXT]; };

struct Cfg {
  bool     on = false, master = false, ve = false;
  uint8_t  mode = 1;                            // 1 — залп по времени, 2 — по попаданиям
  uint8_t  win = 30, pp = 15, kn = 0, wd = 0;   // wd — окно по времени, мс (тогда его полуширина — по скорости)           // по попаданиям: ширина окна и шаг попаданий, градусы; К первого датчика
  uint8_t  vn = 5, vr = 1, vc = 0, ng = 0;
  bool batch = false;
  // Calibration only. Keep experiment scheduling and the receiver TTL unchanged.
  bool calBeacons = false;
  uint8_t  hs = 1;                              // 0 — числа без хеша: показание оси (до 4 байт) справа в 32-байтном слоте
  uint8_t  va = 0;                              // накопление (только по попаданиям)
  uint16_t vj = 40, vs = 80;
  uint8_t  grp[MAX_GROUP] = {};
  uint32_t cid = 0;
  uint32_t vid = 0;                             // метка залпа в кадрах: состав участников (у ведущего и участника номера настроек разные)
  int      me = 0, slot = -1;
};

struct Plan {                                   // один залп в своих часах
  bool     ok = false;
  uint32_t cyc = 0;
  int64_t  t0 = 0;
  uint16_t slot_us = SLOT_US;
  uint8_t  nslots = 0, pairs = 1, kind = 0;
  uint16_t srv_ms = 80;
  uint32_t len_ms = 0;
  uint32_t pre_us = 0;                          // такт излучения перед тактом 1
  int      takts() const { return 1 + 2 * pairs; }
  int64_t  takt_us() const { return (int64_t)nslots * slot_us; }
  int64_t  dur() const { return pre_us + takts() * takt_us(); }
  int64_t  srv_end() const { return t0 + dur() + (int64_t)srv_ms * 1000; }
};

struct Stats {                                  // для телеметрии (под s_mux)
  uint8_t  on = 0, master = 0, lock = 0, kind = 0, lbal = 0;
  int8_t   slot = -1;
  uint32_t cyc = 0, syn = 0, miss = 0, skip = 0, vol = 0, bal = 0, tx = 0, own_drop = 0, tab_full = 0;
  uint32_t em = 0, em_late = 0, em_skip = 0;    // тактов излучения; кадр не ушёл за 10 мс; пропущено (плата на роутере)
  int32_t  off = 0;                             // разница часов с ведущим, мкс (младшие 31 бит)
  uint16_t own = 0, tab = 0;                    // последний залп: своих находок, строк таблицы
  uint8_t  heard[3] = {};                       // последний залп: от скольких участников слышали такты 1, 2, 3
  int32_t  late_mean = 0, late_max = 0;         // приход чужих кадров относительно начала их слота, мкс
  int8_t   rssi = 0;
  uint32_t len_ms = 0;
  // по попаданиям
  uint32_t p_fx = 0, p_trig = 0, p_tx = 0, p_skip = 0, p_heard = 0, p_tabs = 0;   // см. Status
  uint32_t p_late = 0, p_nogap = 0, p_qdrop = 0;  // находка не в своей щели; щели нет; очередь окон полна
  // накопление: строк в таблице; не влезло; излучений начато, докончено, прервано новой находкой; кадров таблицы;
  // ждали своего окна; чужих кадров таблицы; чисел не влезло в кадр находки; радио кадр не взяло
  uint16_t c_rows = 0;
  uint32_t c_full = 0, c_start = 0, c_done = 0, c_cut = 0, c_frames = 0, c_wait = 0, c_rx = 0, c_ndrop = 0, c_fail = 0;
  uint32_t c_tot = 0;                          // строк принято в таблицу за всё время (при va=2 таблица — одна находка)
  // ведущий
  uint32_t m_cyc = 0, m_sync = 0, m_bal = 0;
  uint16_t m_rev = 0;
  uint8_t  m_heard[3] = {}, m_lbal = 0, m_kind = 0;
};

// Журнал залпов — для разбора по моментам (docs/pair.md): номер цикла, начало залпа по часам платы (мс, та же шкала,
// что "ms" телеметрии), вид (0 — настоящий, 1 — контрольный), своих находок, сошлись ли таблицы. Ведёт участник и
// ведущий (у ведущего своих находок 0, «сошлись» — у всех участников): участник без роутера пакетов не шлёт, и
// моменты залпов разбор берёт у ведущего. В пакете "vl" — последние NEV залпов; разбор убирает повторы по циклу.
struct Ev { uint32_t cyc, t_ms; uint8_t kind, own, bal; };
static const int NEV = 6;

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static Ev            s_ev[NEV];                 // под s_mux
static uint32_t      s_nev = 0;
static Cfg           s_new;                     // под s_mux
static volatile bool s_new_set = false;
static Cfg           s_c;                       // задача протокола
static Stats         s_st, s_pub;
static volatile bool s_active = false, s_quiet = false;

// ---- участник ----
static Plan     s_cur, s_next;
static int64_t  s_off[NOFF];
static int      s_noff = 0;
static int64_t  s_off_now = 0;
static int      s_miss = 0;
static bool     s_sent[MAX_TAKTS], s_final = false;
#ifdef WHEEL_BATCH_HZ
static constexpr int MAX_BATCH = p3::NFIND;
static_assert(MAX_BATCH<=64*rawpages::firstRows,"gateway page bitmap");
static E1* s_own=(E1*)ps_zalloc(sizeof(E1)*MAX_BATCH);
#else
static E1 s_own[MAX_OWN];
#endif
static int      s_nown = 0;
#ifdef WHEEL_BATCH_HZ
static constexpr int tabCapacity=MAX_BATCH*MAX_GROUP;
#else
static constexpr int tabCapacity=96;
#endif
static E2* s_tab=(E2*)ps_zalloc(sizeof(E2)*tabCapacity);
static E2* sortedTab=(E2*)ps_zalloc(sizeof(E2)*tabCapacity);
static uint64_t pageSeen[MAX_GROUP];
static int      s_ntab = 0;
static uint8_t  s_ck[MAX_GROUP][8];
// Count a scheduled transmitter at most once per phase, before application filtering.
struct LinkRow {
  uint32_t rx=0, checks=0, samples=0;
  int64_t signal=0;
  uint16_t maxBytes=0;
  uint8_t id=0;
};
struct LinkMap {
  uint32_t cid=0,vid=0,cycle=0,cycles=0,expected=0;
  int64_t finished=0;
  LinkRow row[MAX_GROUP];
};
static LinkMap links,lastLinks;
static uint16_t linkSeen[MAX_TAKTS];
static LinkRow current[MAX_GROUP];
static uint16_t s_got[MAX_TAKTS];               // от каких слотов слышали такт
static int64_t  s_late_sum = 0;
static int32_t  s_late_max = 0;
static int      s_late_n = 0, s_rssi_sum = 0, s_rssi_n = 0;
static int64_t  s_pump_t0 = 0;                  // начало текущей накачки, свои часы
static uint8_t  s_em = 0, s_em_home = 0;        // такт излучения: шаг (0 — не начат … 3 — сделан, 4 — пропущен) и общий канал
static AxRow    s_ax;                           // ось колеса вокруг прошлого залпа (volley.h, AxRow)
static uint8_t  s_ax_st = 0;                    // 0 — нет, 1 — ждём секунду после начала залпа, 2 — взята, отдать
static int64_t  s_ax_t0 = 0;                    // начало того залпа, свои часы
// ---- ведущий ----
static int64_t  m_t0 = 0, m_sync_at[2] = {};
static uint32_t m_cyc = 0;
static uint8_t  m_kind = 0, m_pairs = 1, m_nslots = 0;
static uint32_t m_pre = 0;                      // такт излучения в текущем залпе, мкс
static uint32_t m_len_ms = 0;
static float    m_rev_ms = 810.0f;
static uint16_t m_got[MAX_TAKTS];
static uint8_t  m_ck[MAX_GROUP][8];
static bool     m_final = true;
static int64_t  m_boot_sync = 0;
// ---- посредник ----
static Report&  m_rep = *(Report*)ps_zalloc(sizeof(Report));                          // собирается, пока идёт залп
static Report&  s_rep = *(Report*)ps_zalloc(sizeof(Report));                          // отдан задаче связи
static volatile bool     s_rep_ready = false;
static volatile uint32_t s_rep_lost = 0;
static QueueHandle_t     s_rq = nullptr;        // команды от задачи связи (указатели на RlyMsg)
static RlyMsg*  m_rq = (RlyMsg*)ps_zalloc(sizeof(RlyMsg) * MAX_GROUP);                // что передаём участникам: по одной команде на адресата, по три цикла
static uint16_t m_rseq = 0;
static int      m_rl_i = -1, m_rl_f = 0;        // передача идёт: какая команда, какой кусок
static int64_t  m_rl_next = 0;
// ---- участник: команда от посредника ----
static Info     s_info;                         // под s_mux
static struct { uint16_t seq = 0; uint8_t cnt = 0, mask = 0; uint16_t total = 0; char buf[RLY_TEXT + 1]; } s_ra;
static uint16_t s_rdone = 0;
static volatile uint8_t  s_rok = 0;
static char     s_rtext[RLY_TEXT + 1];
static volatile bool     s_rready = false;
static uint16_t s_rready_seq = 0;
// ---- по попаданиям ----
struct PWin { uint8_t sensor; uint32_t seq; int64_t t_top; float w; };   // окно посчитано (кладёт ядро счёта)
struct PPend { bool on; uint8_t sensor, k, n, kind, fmt; uint32_t seq; int64_t t_top, t_send; uint8_t body[P_BODY]; };
struct PTRow { uint8_t k; uint16_t seq; uint8_t dg[8]; int64_t t; };
static PWin     s_pw[8];                        // очередь окон из ядра счёта (под s_mux)
static uint32_t s_pw_w = 0, s_pw_r = 0;
static PPend    s_pend[P_PEND];
static PTRow    s_prow[P_KEEP];                 // таблица агента: находки, свои и принятые
static int      s_nprow = 0;
static volatile int64_t s_p_find = 0;           // последний кадр находки в эфире (свой или чужой), свои часы
static bool     s_tab_wait = false;             // излучение ждёт отчёта радио
static uint32_t s_tab_cb0 = 0, s_tab_fail0 = 0;
// ---- накопление (va) ----
static uint8_t* s_ct = (uint8_t*)ps_zalloc(C_MAX * 4);   // таблица агента за весь опыт, строки по 4 байта
static int      s_nct = 0;
static struct { bool on, wait; uint8_t k; uint16_t seq, part, parts, total; uint32_t fail0; } s_ce = {};   // излучение идёт
static int64_t  s_ct_air = 0;                   // последний кадр таблицы в эфире (свой или чужой), свои часы
// ведущий: кто что прислал за отчёт; фаза колёс по временам верха
static uint16_t m_p_heard[MAX_GROUP], m_t_heard[MAX_GROUP];
static int64_t  m_rep_t0 = 0, m_p_sync = 0;
struct WPh {                                    // колесо: метки верха его датчиков
  int64_t t_k[12];                              // последний верх каждого датчика (часы ведущего)
  float   T_us;                                 // оборот: по повторному верху одного и того же датчика
  int64_t t_last, t_prev;                       // последняя и предпоследняя метка
  int     j_prev, dir;                          // датчик предпоследней метки; голоса за порядок нумерации (+ по ходу)
  float   phi;                                  // угол колеса в последней метке, градусы
  uint16_t n;                                   // меток за отчёт
};
static WPh      m_ph[2];
static float    m_d12 = 0;                      // под s_mux
static int64_t  m_d12_t = 0;

static uint8_t pick_kind(const Cfg& c) { return c.vc == 2 ? (uint8_t)(esp_random() & 1) : c.vc; }

// Начало числа в 32-байтном слоте — для таблицы и строк по попаданиям: у числа без хеша (до 4 байт справа, слева
// нули) — последние 8 байт слота, а не нули
static inline const uint8_t* dg_of(const uint8_t* num) { return s_c.hs ? num : num + 24; }

static void tab_add(uint8_t author, const uint8_t* dg) {
  for (int i = 0; i < s_ntab; ++i)
    if (s_tab[i].author == author && memcmp(s_tab[i].dg, dg, 8) == 0) return;
  if (s_ntab >= tabCapacity) {
    ++s_st.tab_full;
    return;
  }
  s_tab[s_ntab].author = author;
  memcpy(s_tab[s_ntab].dg, dg, 8);
  ++s_ntab;
}

static void tab_sum(uint8_t out[8]) {           // сумма таблицы: строки по порядку (автор, число) → SHA-256
  E2* t=sortedTab;
  memcpy(t,s_tab,sizeof(E2)*s_ntab);
  qsort(t,s_ntab,sizeof(E2),[](const void* a,const void* b){return memcmp(a,b,sizeof(E2));});
  uint8_t h[32];
  mbedtls_sha256((const uint8_t*)t, sizeof(E2) * s_ntab, h, 0);
  memcpy(out, h, 8);
}

#ifdef WHEEL_BATCH_HZ
// A marker is valid for one physical window only. No free-running fallback.
static BatchSlot s_batch = {};
static uint32_t s_used = 0, s_ready_cycle = 0, s_ready_seq = 0;
static uint32_t s_reject = 0;
static int64_t s_finish = 0, s_start = 0;
static uint32_t s_hits = 0, s_records = 0;
struct Audit19 {uint32_t cycle, seq, replay, samples, checks, found;};
static Audit19 audit19[4];
static bool s_replay = false;
static bool s_new_batch_mode = false;
static constexpr int64_t lead_us = 15000;
// A centred window can start before the previous exchange and finish
// during it. Only unconsumed windows can cross the boundary.
static constexpr int64_t carry_us = 130000;

bool await_batch(uint32_t cid, const p3::Window& w, const volatile bool& cancel, BatchSlot& slot) {
  bool claimed = false;
  while (!cancel) {
    portENTER_CRITICAL(&s_mux);
    slot = s_batch;
    const bool ok = slot.cid == cid && slot.cycle && s_used != slot.cycle &&
                    w.t_enter_us >= slot.pump && w.t_enter_us + w.dur_us < slot.start;
    portEXIT_CRITICAL(&s_mux);
    const int64_t now = esp_timer_get_time();
    if (slot.cid != cid || !slot.cycle || now - slot.marker > 1800000) break;
    if (!ok || now > slot.start + 500) {
      const int64_t exchange = slot.start + lead_us;
      if (w.t_enter_us < exchange - carry_us || now >= exchange + 400000) break;
      vTaskDelay(1);  // Wait for the next real marker, never extrapolate one.
      continue;
    }
    if (slot.start - now > 1500) { vTaskDelay(1); continue; }
    portENTER_CRITICAL(&s_mux);
    if (slot.cycle == s_batch.cycle && slot.cid == s_batch.cid && slot.start == s_batch.start) {
      s_used = slot.cycle;
      claimed = true;
    }
    portEXIT_CRITICAL(&s_mux);
    if (!claimed) continue;
    while (!cancel && esp_timer_get_time() < slot.start) {}
    if (!cancel && esp_timer_get_time() <= slot.start + 500) return true;
    break;
  }
  portENTER_CRITICAL(&s_mux);
  ++s_reject;
  portEXIT_CRITICAL(&s_mux);
  return false;
}

void commit_batch(const BatchSlot& slot, const p3::Window& w, int64_t start, int64_t end, uint32_t found, uint32_t checks) {
  portENTER_CRITICAL(&s_mux);
  audit19[slot.cycle % 4] = {slot.cycle,w.seq,slot.replay,w.n,checks,found};
  if (slot.cid == s_batch.cid && slot.cycle == s_batch.cycle && end < slot.start + lead_us - 1000 &&
      slot.replay == s_batch.replay && (!slot.replay || (!checks && !found)) && found <= MAX_BATCH) {
    s_replay = slot.replay;
    s_ready_cycle = slot.cycle;
    s_ready_seq = w.seq;
    s_start = start - slot.start;
    s_finish = end - slot.start;
    s_hits = found;
    s_records = w.n;
  } else ++s_reject;
  portEXIT_CRITICAL(&s_mux);
}
#endif

static void reset_all() {
#ifdef WHEEL_BATCH_HZ
  portENTER_CRITICAL(&s_mux);
  s_batch = {};
  s_used = s_ready_cycle = s_ready_seq = s_reject = 0;
  s_finish = s_start = 0;
  s_records = s_hits = 0;
  s_replay = false;
  memset(audit19,0,sizeof audit19);
  s_new_batch_mode = false;
  portEXIT_CRITICAL(&s_mux);
#endif
  portENTER_CRITICAL(&s_mux);
  if(links.cycles)lastLinks=links; // gateway may reconnect only after the run
  links=LinkMap{};
  portEXIT_CRITICAL(&s_mux);
  s_cur = Plan();
  s_next = Plan();
  s_noff = 0;
  s_miss = 0;
  s_final = true;
  s_ntab = s_nown = 0;
  s_pump_t0 = esp_timer_get_time();
  m_t0 = 0;
  m_final = true;
  m_boot_sync = 0;
  s_ax_st = 0;
  s_st = Stats();
  s_active = s_quiet = false;
  memset(s_pend, 0, sizeof s_pend);
  s_nprow = 0;
  s_p_find = 0;
  s_tab_wait = false;
  s_ce.on = false;                              // накопленная таблица (s_nct) — не здесь: решает tick
  s_ct_air = 0;
  portENTER_CRITICAL(&s_mux);
  s_pw_r = s_pw_w;
  m_d12_t = 0;
  portEXIT_CRITICAL(&s_mux);
  memset(m_p_heard, 0, sizeof m_p_heard);
  memset(m_t_heard, 0, sizeof m_t_heard);
  memset(m_ph, 0, sizeof m_ph);
  m_rep_t0 = m_p_sync = 0;
  p3::gate(true);
}

static void fill_status(Status& st) {           // своё состояние — посреднику
  Info in;
  portENTER_CRITICAL(&s_mux);
  in = s_info;
  portEXIT_CRITICAL(&s_mux);
  st = {};
  st.cid = in.cid;
  st.rseq = s_rdone;
  st.rok = s_rok;
  st.temp = in.temp;
  st.mv = in.mv;
  st.heap_k = in.heap_k;
  st.primes = in.primes;
  st.cands = in.cands;
  st.wins = in.wins;
  st.drop = in.drop;
  st.serr = in.serr;
  st.vol = s_st.vol;
  st.bal = s_st.bal;
  st.rssi = s_st.rssi;
  st.flags = in.flags;
  st.emit = (uint16_t)s_st.em;
  st.pfx = (uint16_t)s_st.p_fx;
  st.ptrig = (uint16_t)s_st.p_trig;
  st.ptx = (uint16_t)s_st.p_tx;
  st.pskip = (uint16_t)s_st.p_skip;
  st.pheard = (uint16_t)s_st.p_heard;
}

// Эфир свободен (телеметрия, метка ведущего, куски для посредника): запас щели после кадра находки — или находок давно
// нет. Накопление: таблицы отзвучали — своё излучение кончилось и C_AIR_GAP не слышно чужих кусков.
static bool p_air(int64_t now) {
  const int64_t d = now - s_p_find;
  if (s_c.va) return !s_ce.on && (!s_p_find || d >= P_AIR_FROM) && now - s_ct_air >= C_AIR_GAP;
  return (d >= P_AIR_FROM && d < P_AIR_TO) || d >= P_IDLE_US || !s_p_find;
}

// Число из тела кадра находки — в 32-байтный слот, как у находки окна (без хеша: значение справа, слева нули)
static void entry_num(uint8_t fmt, const uint8_t* body, int i, uint8_t out[32]) {
  if (!fmt) {
    memcpy(out, body + 32 * i, 32);
    return;
  }
  memset(out, 0, 32);
  memcpy(out + 29, body + 4 * i + 1, 3);
}

// ---------- накопление (va) ----------
static void c_take(uint8_t k, uint8_t fmt, const uint8_t* body, int n) {   // находки окна — в таблицу, каждая строкой
  if (s_c.va == 2) s_nct = 0;                   // только свежие: в залп — простые этой находки, старые не повторять
  for (int i = 0; i < n; ++i) {
    if (!s_ct || s_nct >= C_MAX) {
      s_st.c_full += (uint32_t)(n - i);
      return;
    }
    uint8_t* r = s_ct + 4 * s_nct++;
    ++s_st.c_tot;
    if (fmt) {
      const uint8_t* e = body + 4 * i;
      r[0] = (uint8_t)(k << 3 | (e[0] & 7));
      memcpy(r + 1, e + 1, 3);
    } else {                                    // число по 32 байта (с хешем) — младшие 3 байта, ось не известна
      r[0] = (uint8_t)(k << 3);
      memcpy(r + 1, body + 32 * i + 29, 3);
    }
  }
}

static void c_emit_start(uint8_t k, uint32_t seq) {   // повод излучить: своя находка или принятая чужая
  ++s_st.p_trig;
  if (s_ce.on) ++s_st.c_cut;                    // прошлое излучение не кончилось — заново, со всей таблицей
  uint32_t cb;
  group::vl_tx_counts(cb, s_ce.fail0);
  s_ce.on = true;
  s_ce.wait = false;
  s_ce.k = k;
  s_ce.seq = (uint16_t)seq;
  s_ce.part = 0;
  s_ce.total = (uint16_t)(s_ct ? s_nct : 0);
  s_ce.parts = (uint16_t)(s_ce.total ? (s_ce.total + C_ROWS - 1) / C_ROWS : 1);   // пустая — один кадр без строк
  ++s_st.c_start;
}

static void c_emit_tick(int64_t now) {          // куски таблицы — в очередь радио, не больше C_INFLIGHT сразу
  if (!s_ce.on) return;
  if (p3::window_open()) {                      // окно своего датчика — эфир ждёт его конца
    if (!s_ce.wait) {
      s_ce.wait = true;
      ++s_st.c_wait;
    }
    return;
  }
  s_ce.wait = false;
  static uint8_t buf[sizeof(CTab)];
  CTab& t = *(CTab*)buf;
  while (s_ce.part < s_ce.parts && group::vl_tx_queued() < C_INFLIGHT) {
    memset(buf, 0, CTAB_HDR);
    t.vid = s_c.vid;
    t.k = s_ce.k;
    t.seq = s_ce.seq;
    t.part = s_ce.part;
    t.parts = s_ce.parts;
    t.total = s_ce.total;
    const int from = s_ce.part * C_ROWS;
    int n = (int)s_ce.total - from;
    if (n > C_ROWS) n = C_ROWS;
    if (n < 0) n = 0;
    t.n = (uint8_t)n;
    if (n) memcpy(t.row, s_ct + 4 * from, 4 * n);
    group::vl_send(M_CTAB, buf, CTAB_HDR + 4 * n);
    ++s_ce.part;
    ++s_st.c_frames;
    s_ct_air = now;
  }
  if (s_ce.part >= s_ce.parts) {
    s_ce.on = false;
    ++s_st.c_done;
    uint32_t cb, fail;
    group::vl_tx_counts(cb, fail);
    s_st.c_fail += fail - s_ce.fail0;           // приблизительно: последние кадры ещё в радио
  }
}

// ---------- ведущий ----------
#ifdef BMI_CAL_AIR
static void refreshCalClock(int64_t at, int64_t offset, uint32_t group);
#endif
static void m_send_sync(int64_t now) {
  Sync m = {};
  m.vid = s_c.vid;
  m.cyc = m_cyc;
  m.t_tx = now;
  m.t0 = m_t0;
  m.slot_us = SLOT_US;
  m.nslots = m_nslots;
  m.pairs = m_pairs;
  m.kind = m_kind;
  m.srv_ms = s_c.vs;
  m.len_ms = m_len_ms;
  m.pre_us = (uint16_t)m_pre;
  group::vl_send(M_SYNC, (uint8_t*)&m, sizeof m);
#ifdef BMI_CAL_AIR
  if (s_c.calBeacons && s_c.slot >= 0) refreshCalClock(now, 0, s_c.vid);
#endif
  ++s_st.m_sync;
}

static void m_plan(int64_t from, int64_t now, bool first) {
  const int64_t dur = m_pre + (int64_t)(1 + 2 * m_pairs) * m_nslots * SLOT_US;   // кончившегося залпа
  m_nslots = s_c.ng;
  m_pairs = s_c.vr;
  m_pre = s_c.ve ? EMIT_US : 0;
  const int64_t pump = (int64_t)(s_c.vn * m_rev_ms * 1000.0f) + (s_c.vj ? (int64_t)(esp_random() % (s_c.vj * 1000u)) : 0);
  const int64_t t0 = first ? now + 1500000 : from + dur + (int64_t)s_c.vs * 1000 + pump;
  m_len_ms = first ? 0 : (uint32_t)((t0 - from) / 1000);
  m_t0 = t0;
  ++m_cyc;
  m_kind = pick_kind(s_c);
  m_final = false;
  memset(m_got, 0, sizeof m_got);
  memset(pageSeen,0,sizeof pageSeen);
  m_rep.nf = 0;
  m_rep.st_mask = 0;
  m_rep.ax_mask = 0;
  m_sync_at[0] = now;                           // метка — дважды: сейчас и через 10 мс
  m_sync_at[1] = now + 10000;
  m_boot_sync = now + 500000;
}

// Команды участникам: забрать у задачи связи; после метки времени — по куску раз в 2 мс (очередь радио не забить).
static void m_relay_tick(int64_t now) {
  RlyMsg* p = nullptr;
  while (s_rq && xQueueReceive(s_rq, &p, 0) == pdTRUE) {
    int at = -1;
    for (int i = 0; i < MAX_GROUP; ++i)
      if (m_rq[i].left && m_rq[i].to == p->to) at = i;          // новая команда тому же адресату — вместо прежней
    for (int i = 0; i < MAX_GROUP && at < 0; ++i)
      if (!m_rq[i].left) at = i;
    if (at >= 0) {
      m_rq[at] = *p;
      if (++m_rseq == 0) m_rseq = 1;
      m_rq[at].seq = m_rseq;
      m_rq[at].left = 3;
    }
    free(p);
  }
  if (m_rl_i < 0 || now < m_rl_next) return;
  if (s_c.mode == 2) {                          // по попаданиям: куски — только в запасе щели, не в окнах
    const int64_t d = now - s_p_find;
    if (s_c.va ? !p_air(now) : (!(d >= P_AIR_FROM && d < P_AIR_TO) && d < P_IDLE_US)) return;
  }
  while (m_rl_i < MAX_GROUP && !m_rq[m_rl_i].left) { ++m_rl_i; m_rl_f = 0; }
  if (m_rl_i >= MAX_GROUP) { m_rl_i = -1; return; }
  RlyMsg& m = m_rq[m_rl_i];
  const int cnt = (m.len + RLY_FRAG - 1) / RLY_FRAG;
  static uint8_t buf[RLY_HDR + RLY_FRAG + 8];
  Rly& r = *(Rly*)buf;
  memset(buf, 0, RLY_HDR);
  r.to = m.to;
  r.seq = m.seq;
  r.idx = (uint8_t)m_rl_f;
  r.cnt = (uint8_t)cnt;
  r.total = m.len;
  const int o = m_rl_f * RLY_FRAG;
  const int n = m.len - o < RLY_FRAG ? m.len - o : RLY_FRAG;
  memcpy(r.data, m.text + o, n);
  group::vl_send(M_RLY, buf, RLY_HDR + n);
  m_rl_next = now + 2000;
  if (++m_rl_f >= cnt) { --m.left; ++m_rl_i; m_rl_f = 0; }
}

static void m_tick(int64_t now) {
  if (!m_t0) m_plan(0, now, true);
  for (int i = 0; i < 2; ++i) {
    int64_t& t = m_sync_at[i];
    if (t && now >= t) {
      t = 0;
      m_send_sync(now);
      if (i == 1 && m_rl_i < 0) { m_rl_i = 0; m_rl_f = 0; m_rl_next = now + 2000; }   // после второй метки — команды участникам
    }
  }
  m_relay_tick(now);
  if (m_cyc == 1 && now < m_t0 - 200000 && now >= m_boot_sync) {   // до первого залпа — метка каждые полсекунды
    m_boot_sync = now + 500000;
    m_send_sync(now);
  }
  const int64_t dur = m_pre + (int64_t)(1 + 2 * m_pairs) * m_nslots * SLOT_US;
  if (!m_final && now >= m_t0 + dur) {          // залп кончился: что слышал ведущий, и следующая метка
    m_final = true;
    const int last = 2 * m_pairs;               // последний такт 3
    int n3 = 0;
    bool same = true;
    int first = -1;
    for (int s = 0; s < m_nslots && s < MAX_GROUP; ++s) {
      if (!(m_got[last] >> s & 1)) continue;
      ++n3;
      if (first < 0) first = s;
      else if (memcmp(m_ck[s], m_ck[first], 8)) same = false;
    }
    const bool bal = n3 == m_nslots && same;
    s_st.m_heard[0] = (uint8_t)__builtin_popcount(m_got[0]);
    s_st.m_heard[1] = (uint8_t)__builtin_popcount(m_got[last - 1]);
    s_st.m_heard[2] = (uint8_t)n3;
    s_st.m_lbal = bal;
    if (bal) ++s_st.m_bal;
    s_st.m_kind = m_kind;
    s_st.m_rev = (uint16_t)m_rev_ms;
    s_st.m_cyc = m_cyc;
    m_rep.cid = s_c.cid;                        // отчёт серверу: состояния участников и находки такта 1
    m_rep.cyc = m_cyc;
    m_rep.kind = m_kind;
    m_rep.bal = bal;
    m_rep.nslots = m_nslots;
    memcpy(m_rep.heard, s_st.m_heard, 3);
    m_rep.rev_ms = (uint16_t)m_rev_ms;
    const Ev e = {m_cyc, (uint32_t)(m_t0 / 1000), m_kind, 0, (uint8_t)bal};   // журнал залпов ведущего
    portENTER_CRITICAL(&s_mux);
    s_ev[s_nev % NEV] = e;
    ++s_nev;
    portEXIT_CRITICAL(&s_mux);
    if (!s_rep_ready) {
      { auto spare=s_rep.extra; memcpy(&s_rep, &m_rep, sizeof s_rep); m_rep.extra=spare; }
      s_rep_ready = true;
    } else {
      ++s_rep_lost;
    }
    m_plan(m_t0, now, false);
  }
}

// A high count bit marks 8-byte raw entries: last four number bytes + sensor/axis/dt.
// Ordinary 36-byte packets are retained for <=15 hits and hashed modes.
static int first_count(const Vol& v, size_t bytes) {
  const bool compact = (v.n & 128) != 0;
  const int n = v.n & 127;
  if (compact && s_c.hs) return 0;
  return n * (compact ? 8 : sizeof(E1)) <= bytes ? n : 0;
}
static E1 first_entry(const Vol& v, int i) {
  E1 e{};
  if (v.n & 128) memcpy(e.num + 28, v.data + 8*i, 4);
  if (v.n & 128) memcpy(&e.sensor, v.data + 8*i + 4, 4);
  else memcpy(&e, v.data + sizeof(E1)*i, sizeof e);
  return e;
}

static void m_on_vol(const Vol& v, size_t len, int8_t rssi) {
  if (v.cyc != m_cyc || v.slot >= MAX_GROUP || v.takt >= MAX_TAKTS) return;
  const unsigned page=(v.rev_ms & 0x8000) ? (v.rev_ms & 0x7fff) : 0;
  const bool dup = v.takt==0 ? !rawpages::acceptPage(pageSeen[v.slot],page)
                              : bool(m_got[v.takt] >> v.slot & 1);
  m_got[v.takt] |= (uint16_t)(1u << v.slot);
  const size_t body = len - VOL_HDR;
  if (v.takt == 0 && v.rev_ms >= 200 && v.rev_ms <= 5000) m_rev_ms = 0.8f * m_rev_ms + 0.2f * v.rev_ms;
  if (v.takt == 0 && !dup) {                    // находки участника — в отчёт серверу
    const int n = first_count(v, body);
    const int capacity=MAX_GROUP*p3::NFIND;
    if(m_rep.nf+n>REP_FINDS && !m_rep.extra)
      m_rep.extra=(RepFind*)ps_zalloc((capacity-REP_FINDS)*sizeof(RepFind));
    for(int i=0;i<n;i++){
      if(m_rep.nf>=capacity || (m_rep.nf>=REP_FINDS && !m_rep.extra)){++s_rep_lost;break;}
      const E1 e=first_entry(v,i);
      RepFind& r=m_rep.at(m_rep.nf++);
      r.author = v.h[3];
      r.sensor = e.sensor;
      r.dt_ms = e.dt_ms;
      memcpy(r.num, e.num, 32);
    }
  }
  if (v.takt >= 2 && !(v.takt & 1) && body >= sizeof(E3)) {
    memcpy(m_ck[v.slot], v.data, 8);
    if (body >= sizeof(E3) + sizeof(Status)) {  // последний такт: состояние участника
      memcpy(&m_rep.st[v.slot], v.data + sizeof(E3), sizeof(Status));
      m_rep.st_id[v.slot] = v.h[3];
      m_rep.st_rssi[v.slot] = rssi;
      m_rep.st_mask |= (uint16_t)(1u << v.slot);
      if (body >= sizeof(E3) + sizeof(Status) + sizeof(AxRow)) {   // и ось колеса вокруг прошлого залпа
        memcpy(&m_rep.ax[v.slot], v.data + sizeof(E3) + sizeof(Status), sizeof(AxRow));
        m_rep.ax_mask |= (uint16_t)(1u << v.slot);
      }
    }
  }
}

// ---------- участник ----------
#include "replay19.h"
#include "counts19.h"
// In batch mode with four pairs: own, table, provisional sum, table,
// then five transmissions of the SAME final sum. No cross-cycle votes.
static bool repeated_check() {
#ifdef WHEEL_BATCH_HZ
  return s_c.batch && s_cur.pairs == 4 && s_cur.nslots == 12;
#else
  return false;
#endif
}
static uint16_t final_seen;
static bool conflict, frozen;
static int air_slot(int k, int slot) {
  if (!repeated_check() || k < 4) return slot;
  // Change neighbours and the last sender between copies (units mod 12).
  static const int mul[] = {1,5,7,11,5};
  return (slot * mul[k-4] + 5*(k-4)) % 12;
}
static void a_begin(int64_t now) {              // залп начинается: свои находки за накачку, таблица с нуля
  final_seen = 0;
  conflict = frozen = false;
  s_cur = s_next;
  s_next.ok = false;
  s_final = false;
  memset(s_sent, 0, sizeof s_sent);
  memset(s_got, 0, sizeof s_got);
  memset(linkSeen,0,sizeof linkSeen);
  for(auto &row:current) row=LinkRow{};
  s_ntab = 0;
  s_late_sum = 0;
  s_late_max = 0;
  s_late_n = s_rssi_sum = s_rssi_n = 0;
  s_em = 0;
  static p3::Find* f = (p3::Find*)ps_zalloc(sizeof(p3::Find) * p3::NFIND);
  int n=0;
#ifdef WHEEL_BATCH_HZ
  if(!s_c.batch)
#endif
    n=p3::finds(f,64);
#ifdef WHEEL_BATCH_HZ
  if (s_c.batch) {
    portENTER_CRITICAL(&s_mux);
    const uint32_t seq = s_ready_seq;
    const bool ready = s_ready_cycle == s_cur.cyc && seq;
    const bool replay = s_replay;
    const uint32_t hits = s_hits;
    portEXIT_CRITICAL(&s_mux);
    if (ready && replay) {
      s_nown = 0;
      if (repeated_check() && s_cur.kind == 1 && (s_c.me==6 || s_c.me==14)) {
        const int src = s_c.me==14;
        const int count = replay_counts[s_cur.cyc % (sizeof replay_counts / sizeof replay_counts[0])][src];
        for (int j=0; j<count && j<MAX_BATCH; ++j) {
          E1& e=s_own[s_nown++];
          memset(&e,0,sizeof e);
          const uint32_t val=replay19[src*30+(j+s_cur.cyc)%30];
          for (int b=0;b<4;++b) e.num[31-b]=(uint8_t)(val>>(8*b));
          tab_add((uint8_t)s_c.me,dg_of(e.num));
        }
      }
      return;
    }
    if(ready) n=p3::finds(f,int(hits));
    int keep = 0;
    if (ready) for (int i = 0; i < n; ++i)
      if (f[i].seq == seq && !f[i].sensor) f[keep++] = f[i];
    n = ready && (uint32_t)keep == hits ? keep : 0;
  }
#endif
  s_nown = 0;
  int have = 0;
  for (int i = 0; i < n; ++i)
    if (f[i].t_us >= s_pump_t0 && f[i].t_us < s_cur.t0) ++have;
  int limit = MAX_OWN;
#ifdef WHEEL_BATCH_HZ
  if (s_c.batch) limit = MAX_BATCH;
#endif
  int skip = have > limit ? have - limit : 0;   // не влезло в кадр — уходят последние
  s_st.own_drop += skip;
  for (int i = 0; i < n; ++i) {
    if (f[i].t_us < s_pump_t0 || f[i].t_us >= s_cur.t0) continue;
    if (skip) {
      --skip;
      continue;
    }
    E1& e = s_own[s_nown++];
    memcpy(e.num, s_cur.kind ? f[i].sham : f[i].num, 32);
    if (repeated_check() && s_cur.kind) {
      // Match the live number of entries, preserving repeats within an author.
      int j = 0;
      while (j < i && memcmp(f[j].num, f[i].num, 32)) ++j;
      const uint32_t val = replay19[(j + (s_c.me == 14 ? 30 : 0)) % 60];
      memset(e.num, 0, 32);
      for (int b=0; b<4; ++b) e.num[31-b] = (uint8_t)(val >> (8*b));
    }
    e.sensor = f[i].sensor;
    e.pad = f[i].ax;                            // без хеша: какое показание записи (0–5 оси, 6 — модуль ускорения)
    const int64_t dt = (f[i].t_us - s_pump_t0) / 1000;
    e.dt_ms = dt > 65535 ? 65535 : (uint16_t)dt;
    tab_add((uint8_t)s_c.me, dg_of(e.num));
  }
}

static void a_send(int k) {
  static uint8_t buf[600];
  Vol& v = *(Vol*)buf;
  memset(buf, 0, VOL_HDR);
  v.vid = s_c.vid;
  v.cyc = s_cur.cyc;
  v.takt = (uint8_t)k;
  v.slot = (uint8_t)s_c.slot;
  v.kind = s_cur.kind;
  v.rev_ms = p3::period_ms();
  size_t len = VOL_HDR;
#ifdef WHEEL_BATCH_HZ
  if(s_c.batch && (k==0 || k==K_EMIT) && s_nown>rawpages::firstRows){
    rawpages::pages(s_nown,rawpages::firstRows,[&](int start,int count){
      if(start)v.rev_ms=uint16_t(0x8000 | (start/rawpages::firstRows));
      v.n=uint8_t(128|count);
      for(int i=0;i<count;++i){
        auto& row=s_own[start+i];
        memcpy(v.data+8*i,row.num+28,4);
        memcpy(v.data+8*i+4,&row.sensor,4);
      }
      group::vl_send(M_VOL,buf,VOL_HDR+8*count,k==K_EMIT);
      ++s_st.tx;
    });
    return;
  }
#endif
  if (k == 0 || k == K_EMIT) {
    v.n = (uint8_t)s_nown;
    if (s_nown > MAX_OWN) {
      v.n |= 128;
      for (int i = 0; i < s_nown; ++i) {
        memcpy(v.data + 8*i, s_own[i].num + 28, 4);
        memcpy(v.data + 8*i + 4, &s_own[i].sensor, 4);
      }
      len += 8*s_nown;
    } else {
      memcpy(v.data, s_own, sizeof(E1) * s_nown);
      len += sizeof(E1) * s_nown;
    }
  } else if ((k & 1) && !(repeated_check() && k >= 4)) {
    if(s_ntab>MAX_TAB){
      rawpages::pages(s_ntab,MAX_TAB,[&](int start,int count){
        v.n=uint8_t(count);
        memcpy(v.data,s_tab+start,sizeof(E2)*count);
        group::vl_send(M_VOL,buf,VOL_HDR+sizeof(E2)*count,false);
        ++s_st.tx;
      });
      return;
    }
    const int n=s_ntab;
    v.n = (uint8_t)n;
    memcpy(v.data, s_tab, sizeof(E2) * n);
    len += sizeof(E2) * n;
  } else {
    E3 e;
    tab_sum(e.ck);
    e.cnt = (uint8_t)(s_ntab>255?255:s_ntab); // exact count in Status.tab
    memcpy(s_ck[s_c.slot], e.ck, 8);
    s_got[k] |= (uint16_t)(1u << s_c.slot);
    v.n = 1;
    if (repeated_check() && k >= 4) {
      frozen = true;
      v.n = 0xa5;
      final_seen |= uint16_t(1u << s_c.slot);
    }
    memcpy(v.data, &e, sizeof e);
    len += sizeof e;
    if (k == 2 * s_cur.pairs) {                 // последний такт: своё состояние — посреднику
      Status st;
      fill_status(st);
      memcpy(v.data + sizeof e, &st, sizeof st);
      len += sizeof st;
      if (s_ax_st == 2) {                       // ось колеса вокруг прошлого залпа — один раз
        memcpy(v.data + sizeof e + sizeof st, &s_ax, sizeof s_ax);
        len += sizeof s_ax;
        s_ax_st = 0;
      }
    }
  }
  group::vl_send(M_VOL, buf, len, k==K_EMIT);
  ++s_st.tx;
}

// Такт излучения: t — мкс от начала залпа. Только у платы без роутера: на связи с роутером канал менять нельзя.
static void a_emit(int64_t t) {
  if (s_em == 0) {
    portENTER_CRITICAL(&s_mux);
    const bool off = s_info.flags & 1;
    portEXIT_CRITICAL(&s_mux);
    uint8_t pri = 0;
    wifi_second_chan_t sec = WIFI_SECOND_CHAN_NONE;
    if (!off || esp_wifi_get_channel(&pri, &sec) != ESP_OK || !pri) {
      s_em = 4;
      ++s_st.em_skip;
      return;
    }
    s_em_home = pri;
    const uint8_t ch = EMIT_CH[s_c.slot % 3];
    if (ch != pri) esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE);
    s_em = 1;
  } else if (s_em == 1 && t >= 4000) {
    a_send(K_EMIT);
    s_em = 2;
  } else if (s_em == 2 && t >= 6000) {
    const bool idle = group::vl_tx_idle();
    if (!idle && t < 10000) return;
    if (!idle) ++s_st.em_late;
    esp_wifi_set_channel(s_em_home, WIFI_SECOND_CHAN_NONE);
    s_em = 3;
    ++s_st.em;
  }
}

static void a_final() {
  if (s_em == 1 || s_em == 2) {                 // не должно быть: залп кончился, а плата на чужом канале
    esp_wifi_set_channel(s_em_home, WIFI_SECOND_CHAN_NONE);
    s_em = 4;
    ++s_st.em_late;
  }
  s_final = true;
  const int last = 2 * s_cur.pairs;
  bool bal = !repeated_check() || !conflict;
  const uint16_t votes = repeated_check() ? final_seen : s_got[last];
  for (int s = 0; s < s_cur.nslots && s < MAX_GROUP; ++s) {
    if (!(votes >> s & 1)) { bal = false; break; }
    if (memcmp(s_ck[s], s_ck[s_c.slot], 8)) { bal = false; break; }
  }
  if(s_cur.nslots==s_c.ng && s_c.ng<=MAX_GROUP){
    portENTER_CRITICAL(&s_mux);
    links.cid=s_c.cid;links.vid=s_c.vid;links.cycle=s_cur.cyc;
    links.finished=esp_timer_get_time();
    links.expected+=s_cur.takts(); ++links.cycles;
    for(int i=0;i<s_c.ng;i++) if(i!=s_c.slot){
      auto &d=links.row[i];const auto &r=current[i];
      d.id=s_c.grp[i]; d.rx+=r.rx;d.samples+=r.samples;d.signal+=r.signal;
      if(r.maxBytes>d.maxBytes)d.maxBytes=r.maxBytes;
      if(r.rx && (votes>>i & 1)) ++d.checks;
    }
    portEXIT_CRITICAL(&s_mux);
  }
  ++s_st.vol;
  if (bal) ++s_st.bal;
  s_st.lbal = bal;
  s_st.kind = s_cur.kind;
  s_st.own = (uint16_t)s_nown;
  s_st.tab = (uint16_t)s_ntab;
  s_st.heard[0] = (uint8_t)__builtin_popcount(s_got[0]);
  s_st.heard[1] = (uint8_t)__builtin_popcount(s_got[last - 1]);
  s_st.heard[2] = (uint8_t)(__builtin_popcount(s_got[last]) - 1);   // без себя
  s_st.late_mean = s_late_n ? (int32_t)(s_late_sum / s_late_n) : 0;
  s_st.late_max = s_late_max;
  s_st.rssi = s_rssi_n ? (int8_t)(s_rssi_sum / s_rssi_n) : 0;
  const Ev e = {s_cur.cyc, (uint32_t)(s_cur.t0 / 1000), s_cur.kind, (uint8_t)(s_nown > 255 ? 255 : s_nown), (uint8_t)bal};
  portENTER_CRITICAL(&s_mux);
  s_ev[s_nev % NEV] = e;
  ++s_nev;
  portEXIT_CRITICAL(&s_mux);
  s_pump_t0 = s_cur.srv_end();                  // накачка следующего цикла — после окна сервера
#ifdef WHEEL_BATCH_HZ
  if (s_c.batch) s_pump_t0 = s_cur.t0 - carry_us;
#endif
  if (rim::present() & rim::HAS_IMU) {          // датчик обода: через секунду после начала — ось вокруг этого залпа
    s_ax.cyc = s_cur.cyc;
    s_ax_t0 = s_cur.t0;
    s_ax_st = 1;
  }
}

static volatile int64_t s_sync_t = 0;           // когда пришла последняя метка ведущего (0 — не было)

#ifdef BMI_CAL
static portMUX_TYPE calMux=portMUX_INITIALIZER_UNLOCKED;
static int64_t calAt,calOffset;
static uint32_t calGroup;
#ifdef BMI_CAL_AIR
static void refreshCalClock(int64_t at, int64_t offset, uint32_t group) {
  portENTER_CRITICAL(&calMux);
  calAt=at; calOffset=offset; calGroup=group;
  portEXIT_CRITICAL(&calMux);
}
#endif
#ifdef BMI_STATIC4
// Passive listener, outside the wheel slots. Called only for the registered #10.
void staticSync(const uint8_t* data,int len,int64_t rx){
  if(len!=sizeof(Sync))return;
  Sync m;memcpy(&m,data,sizeof m);
  if(!m.vid || m.pairs || m.nslots<2 || m.nslots>12 || m.t_tx<=0)return;
  static int64_t offsets[4];
  static uint32_t index,seq;
  if(m.vid!=calGroup || rx-calAt>=1500000)index=0;
  else if(m.cyc<=seq)return;
  seq=m.cyc;
  offsets[index++%4]=m.t_tx-rx;
  int64_t best=offsets[0];
  for(unsigned j=1;j<4 && j<index;j++)if(offsets[j]>best)best=offsets[j];
  portENTER_CRITICAL(&calMux);
  calAt=rx;calOffset=best;calGroup=m.vid;
  portEXIT_CRITICAL(&calMux);
}
#endif
uint32_t calClock(int64_t& offset){
  portENTER_CRITICAL(&calMux);
  offset=calOffset;
  const uint32_t id=calGroup;
  const int64_t age=esp_timer_get_time()-calAt;
  portEXIT_CRITICAL(&calMux);
  return age>=0 && age<1500000 ? id : 0;
}
#endif
static void a_on_sync(const Sync& m, int64_t t_rx) {
  if (m.nslots == 0 || m.nslots > MAX_GROUP || m.pairs > 4) return;
  if ((m.pairs == 0) != (s_c.mode == 2)) return;   // метка «по попаданиям» (pairs = 0) — только для этого режима
  s_sync_t = t_rx ? t_rx : 1;
  s_off[s_noff % NOFF] = m.t_tx - t_rx;         // чем меньше задержка кадра, тем больше разница: берём наибольшую
  ++s_noff;
  int64_t off = s_off[0];
  for (int i = 1; i < NOFF && i < s_noff; ++i)
    if (s_off[i] > off) off = s_off[i];
  s_off_now = off;
#ifdef BMI_CAL
  portENTER_CRITICAL(&calMux);
  calAt=t_rx;calOffset=off;calGroup=m.vid;
  portEXIT_CRITICAL(&calMux);
#endif
  ++s_st.syn;
  s_miss = 0;
  if (s_c.mode == 2) return;                    // по попаданиям: метка — только время (и «ведущий слышен»)
  Plan p;
  p.ok = true;
  p.cyc = m.cyc;
  p.t0 = m.t0 - off;
  p.slot_us = m.slot_us;
  p.nslots = m.nslots;
  p.pairs = m.pairs;
  p.kind = m.kind;
  p.srv_ms = m.srv_ms;
  p.len_ms = m.len_ms;
  p.pre_us = m.pre_us > 50000 ? 0 : m.pre_us;
  if (s_cur.ok && p.cyc == s_cur.cyc) return;   // метка идущего залпа (повтор при запуске) — план уже взят
  s_next = p;
#ifdef WHEEL_BATCH_HZ
  if (s_c.batch) {
    portENTER_CRITICAL(&s_mux);
    s_new_batch_mode = true;
    s_batch = {s_c.cid, p.cyc, p.t0 - lead_us, t_rx, off, s_pump_t0,
               p.kind == 1 && p.pairs == 4 && p.nslots == 12};
    portEXIT_CRITICAL(&s_mux);
  }
#endif
}

static void a_on_vol(const Vol& v, size_t len, int8_t rssi, int64_t t_rx) {
  if (!s_cur.ok || s_final || v.cyc != s_cur.cyc || v.slot >= s_cur.nslots || v.slot >= MAX_GROUP) return;
  if (v.takt >= s_cur.takts() || (int)v.slot == s_c.slot) return;
  const uint8_t from = v.h[3];                  // номер автора — в заголовке кадра
  if(v.slot<s_c.ng && from==s_c.grp[v.slot] && v.kind==s_cur.kind && !(linkSeen[v.takt]>>v.slot&1)){
    linkSeen[v.takt]|=uint16_t(1u<<v.slot);
    auto &r=current[v.slot];++r.rx;
    if(rssi<0){++r.samples;r.signal+=rssi;}
    if(len>r.maxBytes)r.maxBytes=len;
  }
  if (repeated_check()) {
    if (v.kind != s_cur.kind || from != s_c.grp[v.slot]) return;
    if (v.takt >= 4) {
      if (v.n != 0xa5 || len < VOL_HDR + sizeof(E3)) return;
      const uint16_t bit = uint16_t(1u << v.slot);
      if ((final_seen & bit) && memcmp(s_ck[v.slot], v.data, 8)) conflict = true;
      memcpy(s_ck[v.slot], v.data, 8);
      final_seen |= bit;
    } else if (frozen || t_rx >= s_cur.t0 + s_cur.pre_us + 4*s_cur.takt_us()) return;
  }
  s_got[v.takt] |= (uint16_t)(1u << v.slot);
  const int64_t late = t_rx - (s_cur.t0 + s_cur.pre_us + v.takt * s_cur.takt_us() + (int64_t)air_slot(v.takt,v.slot) * s_cur.slot_us);
  s_late_sum += late;
  ++s_late_n;
  const int32_t al = (int32_t)(late < 0 ? -late : late);
  if (al > s_late_max) s_late_max = al;
  if (rssi) {
    s_rssi_sum += rssi;
    ++s_rssi_n;
  }
  const size_t body = len - VOL_HDR;
  if (repeated_check() && v.takt >= 2 && v.takt != 3) return;
  if (v.takt == 0) {
    const int n = first_count(v, body);
    for (int i = 0; i < n; ++i) tab_add(from, dg_of(first_entry(v, i).num));
  } else if (v.takt & 1) {
    const int n = v.n * sizeof(E2) <= body ? v.n : 0;
    for (int i = 0; i < n; ++i) tab_add(((const E2*)v.data)[i].author, ((const E2*)v.data)[i].dg);
  } else if (body >= sizeof(E3)) {
    memcpy(s_ck[v.slot], v.data, 8);
  }
}

static void a_tick(int64_t now) {
  if (s_ax_st == 1 && now >= s_ax_t0 + 1060000)   // секунда после начала залпа прошла (и запас на последний отсчёт)
    s_ax_st = rim::axis_window(s_ax_t0 - 1000000, s_ax.s, AX_N) ? 2 : 0;
  if (s_next.ok && now >= s_next.t0) {
    if (now < s_next.t0 + s_next.dur()) a_begin(now);
    else {                                      // метка пришла слишком поздно — залп пропущен
      s_next.ok = false;
      ++s_st.skip;
    }
  }
  if (s_cur.ok && !s_final) {
    const int64_t t = now - s_cur.t0;
    if (t >= s_cur.dur()) {
      a_final();
    } else if (t >= 0) {
      if (s_cur.pre_us && s_em < 3) a_emit(t);
      const int64_t tt = t - s_cur.pre_us;      // такты — после такта излучения
      if (tt >= 0) {
        const int k = (int)(tt / s_cur.takt_us());
        if (!s_sent[k] && tt >= k * s_cur.takt_us() + (int64_t)air_slot(k,s_c.slot) * s_cur.slot_us) {
          s_sent[k] = true;
          a_send(k);
        }
      }
    }
  }
  // Метка не пришла: залп — по прежней поправке и прежней длине цикла, не больше трёх раз подряд
  if (s_cur.ok && s_final && !s_next.ok && s_cur.len_ms && now > s_cur.srv_end() + 300000) {
    if (++s_miss <= 3) {
      s_next = s_cur;
      s_next.cyc = s_cur.cyc + 1;
      s_next.t0 = s_cur.t0 + (int64_t)s_cur.len_ms * 1000;
      ++s_st.miss;
    } else {
      s_cur.ok = false;                         // время потеряно: радио — как без цикла, ждём метку
    }
  }
  const bool lock = s_cur.ok || s_next.ok;
  bool srv = !lock;
  bool pump = !lock;
  if (s_cur.ok) {
    const int64_t t = now - s_cur.t0;
    srv = t >= s_cur.dur() && now < s_cur.srv_end();
    pump = now >= s_cur.srv_end() && (!s_next.ok || now < s_next.t0 - (s_c.hs ? GATE_US : GATE_RAW_US));
  } else if (s_next.ok) {                       // первый залп впереди: до него — накачка
    pump = now < s_next.t0 - (s_c.hs ? GATE_US : GATE_RAW_US);
  }
  s_active = lock;
  s_quiet = lock && !srv;
#ifdef WHEEL_BATCH_HZ
  if (s_c.batch) pump = true;  // FIFO acquisition is independent of radio silence.
#endif
  p3::gate(pump);
  s_st.lock = lock;
  s_st.cyc = s_cur.cyc;
  s_st.off = (int32_t)(s_off_now & 0x7fffffff);
  s_st.len_ms = s_cur.len_ms;
}


// ---------- по попаданиям (vl = 2) ----------

// Мкс на градус оборота: по скорости из окна, иначе по датчикам платы, иначе 0,82 с на оборот (шумовой источник).
static float p_us_deg(float w) {
  if (w >= 1.0f) return 1e6f / (w * 57.29578f);
  const uint16_t T = p3::period_ms();
  return (T ? T : 820) * 1000.0f / 360.0f;
}

// Щель для находки окна с верхом t_top. Попадания идут через pp градусов, окно у каждого ±win/2: щель k после
// своего верха — от k·pp + win/2 до (k+1)·pp − win/2. Находка уходит в щель 1 — после окна следующего попадания
// (за щель 0 агент не успевает прочитать буфер и проверить числа). Так у каждой щели один хозяин. Опоздал — в
// ближайшую следующую (это уже чужая щель: p_late). Щели нет (окно шире шага) — сразу (p_nogap).
// Находка с пачкой таблиц и запасом (P_USE_US) — посередине щели: фаза колёс гуляет на градус-два в обе стороны
// (модель tools/pass_sim.py: в начале щели кадр попадал в хвост чужого окна).
static int64_t p_slot(int64_t now, int64_t t_top, float w) {
  const float us = p_us_deg(w), pp = s_c.pp;
  const float half = s_c.wd ? s_c.wd * 500.0f / us : s_c.win * 0.5f;   // окно по времени: полуширина в градусах на этой скорости
  if (pp - 2.0f * half < 1.0f) {
    ++s_st.p_nogap;
    return now;
  }
  const int64_t gap = (int64_t)((pp - 2.0f * half) * us);
  int64_t mid = (gap - P_USE_US) / 2;
  if (mid < P_MARGIN_US) mid = P_MARGIN_US;
  for (int k = 1; k < 48; ++k) {
    const int64_t a = t_top + (int64_t)((k * pp + half) * us) + mid;
    if (a >= now) {
      if (k > 1) ++s_st.p_late;
      return a;
    }
  }
  ++s_st.p_late;
  return now;
}

static void p_prune(int64_t now) {              // в таблице — находки за последний оборот
  const uint16_t T = p3::period_ms();
  const int64_t keep = (int64_t)(T ? T : 820) * 1000;
  int j = 0;
  for (int i = 0; i < s_nprow; ++i)
    if (now - s_prow[i].t <= keep) s_prow[j++] = s_prow[i];
  s_nprow = j;
}

static void p_row(uint8_t k, uint32_t seq, const uint8_t* num, int64_t now) {
  num = dg_of(num);
  for (int i = 0; i < s_nprow; ++i)
    if (s_prow[i].k == k && s_prow[i].seq == (uint16_t)seq && memcmp(s_prow[i].dg, num, 8) == 0) return;
  if (s_nprow == P_KEEP) {
    memmove(s_prow, s_prow + 1, sizeof(PTRow) * (P_KEEP - 1));
    --s_nprow;
  }
  PTRow& r = s_prow[s_nprow++];
  r.k = k;
  r.seq = (uint16_t)seq;
  memcpy(r.dg, num, 8);
  r.t = now;
}

static void p_tab_settle() {                    // прошлое излучение: ушёл ли кадр
  if (!s_tab_wait) return;
  uint32_t cb, fail;
  group::vl_tx_counts(cb, fail);
  if (fail == s_tab_fail0) ++s_st.p_tx;
  else ++s_st.p_skip;
  s_tab_wait = false;
}

// Излучить свою таблицу целиком (повод — находка К k, окно seq). Окно своего датчика идёт — молчать.
static void p_emit(uint8_t k, uint32_t seq, int64_t now) {
  ++s_st.p_trig;
  if (p3::window_open()) {
    ++s_st.p_skip;
    return;
  }
  p_tab_settle();
  p_prune(now);
  static uint8_t buf[sizeof(Tab)];
  Tab& t = *(Tab*)buf;
  memset(buf, 0, TAB_HDR);
  t.vid = s_c.vid;
  t.k = k;
  t.seq = (uint16_t)seq;
  int n = 0;
  for (int i = s_nprow - 1; i >= 0 && n < P_ROWS; --i, ++n) {   // свежие — первыми
    t.row[n].k = s_prow[i].k;
    t.row[n].seq = s_prow[i].seq;
    memcpy(t.row[n].dg, s_prow[i].dg, 8);
  }
  t.n = (uint8_t)n;
  group::vl_tx_counts(s_tab_cb0, s_tab_fail0);
  group::vl_send(M_TAB, buf, TAB_HDR + sizeof(PRow) * n);
  s_tab_wait = true;
}

static void p_send_find(PPend& p, int64_t now) {
  static uint8_t buf[sizeof(Pass)];
  Pass& f = *(Pass*)buf;
  memset(buf, 0, PASS_HDR);
  f.vid = s_c.vid;
  f.k = p.k;
  f.sensor = p.sensor;
  f.n = p.n;
  f.kind = p.kind;
  f.seq = p.seq;
  f.fmt = p.fmt;
  f.t_top = s_noff ? p.t_top + s_off_now : 0;   // в часы ведущего
  f.rev_ms = p3::period_ms();
  fill_status(f.st);
  const size_t es = p.fmt ? 4 : 32;
  memcpy(f.body, p.body, es * p.n);
  group::vl_send(M_PASS, buf, PASS_HDR + es * p.n);
  ++s_st.p_fx;
  s_p_find = now;
  if (s_c.va) {                                 // накопление: в таблицу — и сам излучает её целиком
    c_take(p.k, p.fmt, p.body, p.n);
    c_emit_start(p.k, p.seq);
    return;
  }
  uint8_t num[32];
  for (int i = 0; i < p.n; ++i) {
    entry_num(p.fmt, p.body, i, num);
    p_row(p.k, p.seq, num, now);
  }
  p_emit(p.k, p.seq, now);                      // и сам излучает свою таблицу
}

static void p_take(int64_t now) {               // посчитанные окна — в очередь щелей
  for (;;) {
    PWin x;
    portENTER_CRITICAL(&s_mux);
    const bool have = s_pw_r != s_pw_w;
    if (have) x = s_pw[s_pw_r++ % 8];
    portEXIT_CRITICAL(&s_mux);
    if (!have) return;
    int at = -1;
    for (int i = 0; i < P_PEND && at < 0; ++i)
      if (!s_pend[i].on) at = i;
    if (at < 0) {
      ++s_st.p_late;
      continue;
    }
    PPend& p = s_pend[at];
    p.on = true;
    p.sensor = x.sensor;
    p.seq = x.seq;
    p.t_top = x.t_top;
    p.k = s_c.kn ? (uint8_t)(s_c.kn + x.sensor) : 0;
    p.kind = pick_kind(s_c);
    p.fmt = s_c.va && !s_c.hs ? 1 : 0;          // накопление без хеша: по 4 байта, все простые окна
    p.n = 0;
    static p3::Find* f = (p3::Find*)ps_zalloc(sizeof(p3::Find) * 64);
    const int nf = p3::finds(f,64);
    for (int i = 0; i < nf; ++i) {
      if (f[i].sensor != x.sensor || f[i].seq != x.seq) continue;
      const uint8_t* src = p.kind ? f[i].sham : f[i].num;
      if (p.fmt) {
        if (p.n >= C_NUMS) {
          ++s_st.c_ndrop;
          continue;
        }
        uint8_t* e = p.body + 4 * p.n++;
        e[0] = (uint8_t)((f[i].idx > 31 ? 31 : f[i].idx) << 3 | (f[i].ax & 7));
        memcpy(e + 1, src + 29, 3);
      } else if (p.n < P_NUMS) {
        memcpy(p.body + 32 * p.n++, src, 32);
      }
    }
    // накопление: сразу после своего окна (числа уже проверены); иначе — в щель по шагу попаданий; без номера
    // датчика (kn=0: заземление, не на колесе) своей щели нет — в запас щели после чужой находки
    p.t_send = s_c.va ? now : s_c.kn ? p_slot(now, x.t_top, x.w) : -1;
  }
}

static void p_tick(int64_t now) {               // участник
  p_take(now);
  for (PPend& p : s_pend)
    if (p.on && (p.t_send >= 0 ? now >= p.t_send : p_air(now))) {
      p.on = false;
      p_send_find(p, now);
    }
  if (s_c.va) c_emit_tick(now);
  else if (s_tab_wait && group::vl_tx_idle()) p_tab_settle();
}

static int pass_n(const Pass& f, size_t len) {  // сколько чисел в кадре находки (кадр короче — ни одного)
  const size_t es = f.fmt ? 4 : 32;
  const int cap = f.fmt ? C_NUMS : P_NUMS;
  return f.n <= cap && len >= PASS_HDR + es * f.n ? f.n : 0;
}

static void p_on_pass(const Pass& f, size_t len, int64_t t_rx) {
  const int n = pass_n(f, len);
  ++s_st.p_heard;
  s_p_find = t_rx;
  if (s_c.va) {                                 // накопление: в таблицу — и тут же излучить её целиком
    c_take(f.k, f.fmt, f.body, n);
    c_emit_start(f.k, f.seq);
    return;
  }
  uint8_t num[32];
  for (int i = 0; i < n; ++i) {
    entry_num(f.fmt, f.body, i, num);
    p_row(f.k, f.seq, num, t_rx);
  }
  p_emit(f.k, f.seq, t_rx);                     // принял — тут же излучил свою таблицу
}

// ---- ведущий: метки верха → фаза колёс ----
static void m_mark(uint8_t k, int64_t t) {
  if (!k || k > 24) return;
  const int w = k <= 12 ? 0 : 1, j = (k - 1) % 12;
  WPh& p = m_ph[w];
  if (p.t_k[j]) {                               // оборот — по повторному верху того же датчика (углы датчиков не важны)
    const int64_t d = t - p.t_k[j];
    if (d > 300000 && d < 3000000) p.T_us = p.T_us > 0 ? 0.7f * p.T_us + 0.3f * (float)d : (float)d;
  }
  p.t_k[j] = t;
  if (p.t_prev && p.T_us > 0 && t - p.t_prev < (int64_t)(p.T_us / 8)) {   // соседние попадания колеса: +1 или −1 по номеру
    const int dj = ((j - p.j_prev) % 12 + 12) % 12;
    if (dj == 1 && p.dir < 10) ++p.dir;
    else if (dj == 11 && p.dir > -10) --p.dir;
  }
  p.t_prev = t;
  p.j_prev = j;
  ++p.n;
  p.phi = (p.dir < 0 ? -30.0f : 30.0f) * (float)j;   // угол колеса, когда датчик j наверху (датчик 0 — ноль)
  p.t_last = t;
  const WPh& o = m_ph[w ^ 1];
  if (p.T_us <= 0 || o.T_us <= 0 || !o.t_last || t - o.t_last > 2000000) return;
  const float phi_o = o.phi + 360.0f * (float)(t - o.t_last) / o.T_us;   // другое колесо — от его последней метки
  float d = w == 0 ? p.phi - phi_o : phi_o - p.phi;
  d = fmodf(d, 360.0f);
  if (d < 0) d += 360.0f;
  portENTER_CRITICAL(&s_mux);
  m_d12 = d;
  m_d12_t = t;
  portEXIT_CRITICAL(&s_mux);
}

static int m_slot_of(uint8_t id) {
  for (int i = 0; i < s_c.ng && i < MAX_GROUP; ++i)
    if (s_c.grp[i] == id) return i;
  return -1;
}

static void m_on_pass(const Pass& f, size_t len, int8_t rssi, int64_t t_rx) {
  s_p_find = t_rx;
  const int s = m_slot_of(f.h[3]);
  if (s < 0) return;
  ++m_p_heard[s];
  if (len >= PASS_HDR) {
    memcpy(&m_rep.st[s], &f.st, sizeof(Status));
    m_rep.st_id[s] = f.h[3];
    m_rep.st_rssi[s] = rssi;
    m_rep.st_mask |= (uint16_t)(1u << s);
  }
  const int n = pass_n(f, len);
  for (int i = 0; i < n && m_rep.nf < REP_FINDS; ++i) {
    RepFind& r = m_rep.f[m_rep.nf++];
    r.author = f.h[3];
    r.sensor = f.sensor;
    const int64_t dt = (t_rx - m_rep_t0) / 1000;
    r.dt_ms = dt < 0 ? 0 : dt > 65535 ? 65535 : (uint16_t)dt;
    entry_num(f.fmt, f.body, i, r.num);
  }
  if (f.t_top) m_mark(f.k, f.t_top);
}

static void m_p_tick(int64_t now) {             // ведущий: метка раз в секунду в запасе щели, отчёт раз в секунду
  if (!m_rep_t0) {
    m_rep_t0 = now;
    m_rep.nf = 0;
    m_rep.st_mask = 0;
    m_rep.ax_mask = 0;
  }
  // Phase walks across the 1 s telemetry bursts. Four missing beacons
  // still leave the previous timestamp valid for a 1500 ms freshness gate.
  const int64_t interval = s_c.calBeacons ? 271000 : P_SYNC_US;
  if (now - m_p_sync >= interval && p_air(now)) {
    m_p_sync = now;
    ++m_cyc;
    m_nslots = s_c.ng;
    m_pairs = 0;                                // метка «по попаданиям»: только время
    m_kind = 0;
    m_t0 = 0;
    m_len_ms = 0;
    m_pre = 0;
    m_send_sync(now);
    if (m_rl_i < 0) { m_rl_i = 0; m_rl_f = 0; m_rl_next = now; }   // и команды участникам — в запасах щелей
  }
  m_relay_tick(now);
  if (now - m_rep_t0 < P_REP_US) return;
  static uint32_t rep_n = 0;
  m_rep.cid = s_c.cid;
  m_rep.cyc = ++rep_n;
  m_rep.kind = 0;
  m_rep.bal = 0;
  m_rep.nslots = s_c.ng;
  m_rep.pm = 1;
  m_rep.t_ms = (uint16_t)((now - m_rep_t0) / 1000);
  int hp = 0, ht = 0;
  for (int i = 0; i < MAX_GROUP; ++i) {
    hp += m_p_heard[i] ? 1 : 0;
    ht += m_t_heard[i] ? 1 : 0;
  }
  m_rep.heard[0] = (uint8_t)hp;
  m_rep.heard[1] = (uint8_t)ht;
  m_rep.heard[2] = 0;
  memcpy(m_rep.p_heard, m_p_heard, sizeof m_p_heard);
  memcpy(m_rep.t_heard, m_t_heard, sizeof m_t_heard);
  float d12;
  int64_t td;
  portENTER_CRITICAL(&s_mux);
  d12 = m_d12;
  td = m_d12_t;
  portEXIT_CRITICAL(&s_mux);
  for (int w = 0; w < 2; ++w) {
    const bool fresh = m_ph[w].T_us > 0 && m_ph[w].t_last && now - m_ph[w].t_last < 2000000;
    m_rep.rpm100[w] = fresh ? (uint16_t)lroundf(6e9f / m_ph[w].T_us) : 0;
    m_rep.nmk[w] = m_ph[w].n;
    m_ph[w].n = 0;
  }
  m_rep.d12_10 = td && now - td < 2000000 ? (int16_t)lroundf(d12 * 10.0f) : -1;
  m_rep.rev_ms = m_ph[0].T_us > 0 ? (uint16_t)(m_ph[0].T_us / 1000) : 0;
  if (!s_rep_ready) {
    { auto spare=s_rep.extra; memcpy(&s_rep, &m_rep, sizeof s_rep); m_rep.extra=spare; }
    s_rep_ready = true;
  } else {
    ++s_rep_lost;
  }
  memset(m_p_heard, 0, sizeof m_p_heard);
  memset(m_t_heard, 0, sizeof m_t_heard);
  m_rep.nf = 0;
  m_rep.st_mask = 0;
  m_rep_t0 = now;
}

// ---------- снаружи ----------
void configure(const GenConfig& c, int my_id) {
  Cfg n;
  n.on = c.vl && c.run && c.ng > 0 && s_tab && sortedTab && s_own;
  n.mode = c.vl == 2 ? 2 : 1;
  n.win = c.win;
  n.wd = c.wd;
  n.hs = c.hs;
#ifdef WHEEL_BATCH_HZ
  n.batch = c.p3 == 1 && c.vl == 1 && !c.hs && c.nx == 1 && c.ea;
#endif
  n.va = c.vl == 2 ? c.va : 0;                 // 1 — таблица за весь опыт, 2 — только свежие (17.12 вечер)
  n.pp = c.pp;
  n.kn = c.kn;
  n.master = c.vm;
#ifdef MPU_FAST_CLOCK
  n.calBeacons = c.vm && c.pc && c.vl==2 && c.p3 && !c.va && my_id==24;
#endif
#ifdef BMI_CAL_AIR
  n.calBeacons = c.vm && c.pc && c.vl==2 && c.p3 && !c.va;
#endif
  n.ve = c.ve;
  n.vn = c.vn;
  n.vr = c.vr;
  n.vc = c.vc;
  n.vj = c.vj;
  n.vs = c.vs;
  n.ng = c.ng;
  memcpy(n.grp, c.grp, sizeof n.grp);
  n.cid = c.cid;
  n.vid = 2166136261u ^ c.ng;                   // FNV-1a по списку участников
  for (int i = 0; i < c.ng && i < MAX_GROUP; ++i) n.vid = (n.vid ^ c.grp[i]) * 16777619u;
  n.me = my_id;
  n.slot = -1;
  for (int i = 0; i < c.ng && i < MAX_GROUP; ++i)
    if (c.grp[i] == my_id) n.slot = i;
  portENTER_CRITICAL(&s_mux);
  s_new = n;
  s_new_set = true;
  portEXIT_CRITICAL(&s_mux);
}

void tick(int64_t now) {
  if (s_new_set) {
    Cfg n;
    portENTER_CRITICAL(&s_mux);
    n = s_new;
    s_new_set = false;
    portEXIT_CRITICAL(&s_mux);
    // те же участники и роль, новый номер настройки — цикл не рвём (сменились параметры «на ходу»)
    const bool same_set = n.on == s_c.on && n.master == s_c.master && n.ng == s_c.ng && n.slot == s_c.slot &&
                          n.mode == s_c.mode && memcmp(n.grp, s_c.grp, sizeof n.grp) == 0;
    const bool same = same_set && n.cid == s_c.cid;
    const bool keep_ct = same_set && n.va == 1 && s_c.va == 1;   // накопление: та же группа — таблица остаётся (шаги опыта)
    s_c = n;
    if (!keep_ct) s_nct = 0;
    // Новый номер настройки при тех же участниках: цикл начинается заново, но «ведущий слышен» остаётся — иначе
    // участник без роутера уходил бы на роутер после каждой настройки, принятой через посредника.
    if (!same) { reset_all(); if (!same_set) s_sync_t = 0; }
    s_st.on = s_c.on;
    s_st.master = s_c.master;
    s_st.slot = (int8_t)s_c.slot;
  }
  if (!s_c.on) return;
  if (s_c.mode == 2) {                          // по попаданиям: окна всегда открыты, эфир — в щелях
    p3::gate(true);
    if (s_c.master) m_p_tick(now);
    else if (s_c.slot >= 0) p_tick(now);        // ведущий в таблицах не участвует
    const bool air = p_air(now);
    s_active = true;
    s_quiet = !air;
    s_st.lock = s_noff > 0 || s_c.master;
    s_st.off = (int32_t)(s_off_now & 0x7fffffff);
    s_st.c_rows = (uint16_t)s_nct;
  } else {
    if (s_c.master) m_tick(now);
    if (s_c.slot >= 0) a_tick(now);
  }
  static int64_t last = 0;
  if (now - last >= 50000) {
    last = now;
    portENTER_CRITICAL(&s_mux);
    s_pub = s_st;
    portEXIT_CRITICAL(&s_mux);
  }
}

static void a_on_rly(const Rly& r, size_t len) {
  if (r.to != s_c.me || !r.seq || r.seq == s_rdone) return;        // не мне или уже принято
  if (r.cnt < 1 || r.cnt > 3 || r.idx >= r.cnt || r.total > RLY_TEXT) return;
  if (r.seq != s_ra.seq) {
    s_ra.seq = r.seq;
    s_ra.cnt = r.cnt;
    s_ra.total = r.total;
    s_ra.mask = 0;
  }
  const size_t n = len - RLY_HDR, o = (size_t)r.idx * RLY_FRAG;
  if (n > (size_t)RLY_FRAG || o + n > (size_t)RLY_TEXT) return;
  memcpy(s_ra.buf + o, r.data, n);
  s_ra.mask |= (uint8_t)(1u << r.idx);
  if (s_ra.mask != (uint8_t)((1u << s_ra.cnt) - 1) || s_rready) return;
  s_ra.buf[s_ra.total] = 0;
  memcpy(s_rtext, s_ra.buf, s_ra.total + 1);
  s_rready_seq = r.seq;
  s_rdone = r.seq;
  s_rok = 0;
  s_rready = true;
}

void on_rx(uint8_t type, const uint8_t* d, size_t len, int8_t rssi, int64_t t_rx) {
  if (type == M_RLY) {                          // команда от посредника — и когда свой цикл ещё не идёт
    if (len > RLY_HDR && !s_c.master) a_on_rly(*(const Rly*)d, len);
    return;
  }
  if (!s_c.on) return;
  if (type == M_SYNC) {
    if (len < sizeof(Sync)) return;
    const Sync& m = *(const Sync*)d;
    if (m.vid != s_c.vid || s_c.slot < 0) return;
#ifdef BMI_CAL_AIR
    if (s_c.calBeacons && s_c.master) return;
#endif
    a_on_sync(m, t_rx);
  } else if (type == M_VOL) {
    if (len < VOL_HDR || s_c.mode != 1) return;
    const Vol& v = *(const Vol*)d;
    if (v.vid != s_c.vid) return;
    if (s_c.master) m_on_vol(v, len, rssi);
    if (s_c.slot >= 0) a_on_vol(v, len, rssi, t_rx);
  } else if (type == M_PASS) {
    if (len < PASS_HDR - sizeof(Status) || s_c.mode != 2) return;
    const Pass& f = *(const Pass*)d;
    if (f.vid != s_c.vid) return;
    if (s_c.master) m_on_pass(f, len, rssi, t_rx);
    else if (s_c.slot >= 0) p_on_pass(f, len, t_rx);
  } else if (type == M_TAB) {
    if (len < TAB_HDR || s_c.mode != 2) return;
    const Tab& t = *(const Tab*)d;
    if (t.vid != s_c.vid) return;
    if (s_c.master) {
      const int s = m_slot_of(t.h[3]);
      if (s >= 0) ++m_t_heard[s];
    } else {
      ++s_st.p_tabs;
    }
  } else if (type == M_CTAB) {
    if (len < CTAB_HDR || s_c.mode != 2) return;
    const CTab& t = *(const CTab*)d;
    if (t.vid != s_c.vid) return;
    s_ct_air = t_rx;
    if (s_c.master) {
      const int s = m_slot_of(t.h[3]);
      if (s >= 0 && t.part == 0) ++m_t_heard[s];
    } else {
      ++s_st.c_rx;
      if (t.part == 0) ++s_st.p_tabs;
    }
  }
}

bool active() { return s_active; }
bool quiet() { return s_quiet; }
bool air_ok() { return !s_quiet; }

void set_info(const Info& i) {
  portENTER_CRITICAL(&s_mux);
  s_info = i;
  portEXIT_CRITICAL(&s_mux);
}

const Report* report_take() { return s_rep_ready ? &s_rep : nullptr; }
void report_done() { s_rep_ready = false; }
uint32_t report_lost() { return s_rep_lost; }

bool relay(uint8_t to, const char* text) {
  const size_t n = strlen(text);
  if (!to || !n || n >= (size_t)RLY_TEXT) return false;
  if (!s_rq) s_rq = xQueueCreate(MAX_GROUP, sizeof(RlyMsg*));
  RlyMsg* m = (RlyMsg*)malloc(sizeof(RlyMsg));
  if (!s_rq || !m) { free(m); return false; }
  m->to = to;
  m->left = 0;
  m->seq = 0;
  m->len = (uint16_t)n;
  memcpy(m->text, text, n + 1);
  if (xQueueSend(s_rq, &m, 0) != pdTRUE) { free(m); return false; }
  return true;
}

bool relay_take(char* out, size_t cap, uint16_t& seq) {
  if (!s_rready) return false;
  strlcpy(out, s_rtext, cap);
  seq = s_rready_seq;
  s_rready = false;
  return true;
}

void relay_result(uint16_t seq, bool ok) {
  if (seq == s_rdone) s_rok = ok ? 1 : 2;
}

uint32_t sync_age_ms() {
  const int64_t t = s_sync_t;
  if (!t) return 0xffffffffu;
  const int64_t d = (esp_timer_get_time() - t) / 1000;
  return d < 0 ? 0 : d > 0x7fffffff ? 0x7fffffffu : (uint32_t)d;
}

bool add_links(Out& o) {
  portENTER_CRITICAL(&s_mux);
  const LinkMap m=links.cycles?links:lastLinks;
  portEXIT_CRITICAL(&s_mux);
  if(!m.cycles || esp_timer_get_time()-m.finished>600000000LL)return false;
  uint32_t version=0;
  if(esp_now_get_version(&version)!=ESP_OK) version=0;
  add(o,",\"cid\":%u,\"vid\":%u,\"cycle\":%u,\"cycles\":%u,\"expected\":%u,\"age\":%u,"
        "\"espnow\":%u,\"rateErrors\":%u,\"links\":[",m.cid,m.vid,m.cycle,m.cycles,m.expected,
        (uint32_t)((esp_timer_get_time()-m.finished)/1000000),version,group::rate_errors());
  bool comma=false;
  for(auto &r:m.row)if(r.id){
    add(o,"%s[%u,%u,%u,%d,%u]",comma?",":"",r.id,r.rx,r.checks,
        r.samples ? int(r.signal/int64_t(r.samples)):0,r.maxBytes);
    comma=true;
  }
  add(o,"]");
  return true;
}

void add_tel(Out& o) {
  Stats s;
  Ev ev[NEV];
  portENTER_CRITICAL(&s_mux);
  s = s_pub;
#ifdef WHEEL_BATCH_HZ
  const bool batch = s_new_batch_mode;
  Audit19 log19[4];
  memcpy(log19,audit19,sizeof log19);
  const uint32_t cyc = s_ready_cycle, seq = s_ready_seq, rejected = s_reject;
  const uint32_t hits = s_hits, rows = s_records;
  const int32_t start = s_start, finish = s_finish;
#endif
  const uint32_t nev = s_nev;
  memcpy(ev, s_ev, sizeof ev);
  portEXIT_CRITICAL(&s_mux);
  add(o, ",\"on\":%u,\"m\":%u,\"lock\":%u,\"slot\":%d,\"cyc\":%lu,\"off\":%ld,\"syn\":%lu,\"miss\":%lu,\"skip\":%lu,"
         "\"vol\":%lu,\"bal\":%lu,\"lbal\":%u,\"kind\":%u,\"own\":%u,\"tab\":%u,\"h\":[%u,%u,%u],\"late\":[%ld,%ld],"
         "\"rssi\":%d,\"len\":%lu,\"tx\":%lu,\"odrop\":%lu,\"tfull\":%lu,\"em\":[%lu,%lu,%lu]",
      s.on, s.master, s.lock, (int)s.slot, (unsigned long)s.cyc, (long)s.off, (unsigned long)s.syn, (unsigned long)s.miss,
      (unsigned long)s.skip, (unsigned long)s.vol, (unsigned long)s.bal, s.lbal, s.kind, s.own, s.tab, s.heard[0],
      s.heard[1], s.heard[2], (long)s.late_mean, (long)s.late_max, (int)s.rssi, (unsigned long)s.len_ms,
      (unsigned long)s.tx, (unsigned long)s.own_drop, (unsigned long)s.tab_full, (unsigned long)s.em,
      (unsigned long)s.em_late, (unsigned long)s.em_skip);
#ifdef WHEEL_BATCH_HZ
  if (batch) {
    add(o,",\"audit19\":[");
    bool comma=false;
    for (const auto& a : log19) if (a.cycle) {
      add(o,"%s[%lu,%lu,%lu,%lu,%lu,%lu]",comma?",":"",(unsigned long)a.cycle,
        (unsigned long)a.seq,(unsigned long)a.replay,(unsigned long)a.samples,
        (unsigned long)a.checks,(unsigned long)a.found);
      comma=true;
    }
    add(o,"]");
  }
  if (batch) add(o, ",\"batch\":[%lu,%lu,%ld,%ld,%lu,%lu,%lu]", (unsigned long)cyc,
       (unsigned long)seq, (long)start, (long)finish, (unsigned long)rows, (unsigned long)hits, (unsigned long)rejected);
#endif
  if (nev) {                                     // последние залпы: [цикл, начало мс, вид, своих, сошлись]
    add(o, ",\"ev\":[");
    const uint32_t n = nev < (uint32_t)NEV ? nev : (uint32_t)NEV;
    for (uint32_t j = 0; j < n; ++j) {
      const Ev& e = ev[(nev - n + j) % NEV];
      add(o, "%s[%lu,%lu,%u,%u,%u]", j ? "," : "", (unsigned long)e.cyc, (unsigned long)e.t_ms, e.kind, e.own, e.bal);
    }
    add(o, "]");
  }
  if (s_c.mode == 2)   // по попаданиям: [кадров находки, поводов излучить, излучил, не излучил, принял находок,
                       //  услышал таблиц, не в своей щели, щели нет, очередь окон полна]
    add(o, ",\"pm\":[%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu]", (unsigned long)s.p_fx, (unsigned long)s.p_trig,
        (unsigned long)s.p_tx, (unsigned long)s.p_skip, (unsigned long)s.p_heard, (unsigned long)s.p_tabs,
        (unsigned long)s.p_late, (unsigned long)s.p_nogap, (unsigned long)s.p_qdrop);
  if (s_c.mode == 2 && s_c.va)   // накопление: [строк в таблице, не влезло, излучений начато, докончено, прервано новой
                                 //  находкой, кадров таблицы, ждали своего окна, чужих кусков, чисел не влезло, радио не взяло,
                                 //  строк принято за всё время, режим 1 — весь опыт / 2 — только свежие]
    add(o, ",\"ct\":[%u,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%u]", s.c_rows, (unsigned long)s.c_full,
        (unsigned long)s.c_start, (unsigned long)s.c_done, (unsigned long)s.c_cut, (unsigned long)s.c_frames,
        (unsigned long)s.c_wait, (unsigned long)s.c_rx, (unsigned long)s.c_ndrop, (unsigned long)s.c_fail,
        (unsigned long)s.c_tot, (unsigned)s_c.va);
  if (s.master)
    add(o, ",\"mc\":%lu,\"ms\":%lu,\"mb\":%lu,\"mlb\":%u,\"mk\":%u,\"mrev\":%u,\"mh\":[%u,%u,%u]", (unsigned long)s.m_cyc,
        (unsigned long)s.m_sync, (unsigned long)s.m_bal, s.m_lbal, s.m_kind, s.m_rev, s.m_heard[0], s.m_heard[1],
        s.m_heard[2]);
}

void window_done(const p3::Window& w) {        // ядро счёта
  if (s_c.mode != 2 || !s_c.on) return;
  const PWin x = {w.sensor, w.seq, w.t_top_us, w.w};
  portENTER_CRITICAL(&s_mux);
  if (s_pw_w - s_pw_r < 8) s_pw[s_pw_w++ % 8] = x;
  else ++s_st.p_qdrop;
  portEXIT_CRITICAL(&s_mux);
}

bool wheel_phase(float& d12, float& t1_ms, float& t2_ms, uint32_t& age_ms) {
  int64_t t;
  portENTER_CRITICAL(&s_mux);
  d12 = m_d12;
  t = m_d12_t;
  portEXIT_CRITICAL(&s_mux);
  if (!t || s_c.mode != 2 || !s_c.master) return false;
  t1_ms = m_ph[0].T_us / 1000.0f;
  t2_ms = m_ph[1].T_us / 1000.0f;
  const int64_t a = (esp_timer_get_time() - t) / 1000;
  age_ms = a < 0 ? 0 : a > 0x7fffffff ? 0x7fffffffu : (uint32_t)a;
  return true;
}

}  // namespace vl
