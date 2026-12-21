// MPU-6050 (TDK InvenSense) на модуле GY-521 (HW-123): акселерометр и гироскоп, I2C, без магнитометра.
//
// Замена ICM-20948 в фазе 3 (docs/wiring.md, «Окна: GY-521 MPU6050»): тот же порядок работы, что у Icm20948, —
// режим читается обратно (readback), записи ускорения и вращения по 12 байт пишет в буфер сам датчик по своим
// часам; агент сбрасывает буфер при входе датчика в окно и забирает после окна.
//
// Отличия от ICM-20948, которые видит прошивка окон:
//   * буфер 1024 байта (85 записей), при заполнении датчик затирает старое — и запись теряет границу (1024 не
//     делится на 12). Поэтому окно не длиннее, чем влезает в буфер (fifo_safe_us), а переполнение
//     (INT_STATUS.FIFO_OFLOW) — ошибка чтения окна, а не «обрезанное окно»;
//   * после включения и сброса датчик спит — begin будит его и берёт такт от гироскопа X (точнее внутреннего);
//   * WHO_AM_I настоящего чипа — 0x68 при любом AD0. Клоны отвечают иначе (0x70, 0x72, 0x98…) и обычно работают —
//     begin их принимает, код остаётся в who() и в телеметрии (genuine() — настоящий ли).
#pragma once
#include <Arduino.h>
#include <Wire.h>

class Mpu6050 {
 public:
  enum AccelFs : uint8_t { A2G = 0, A4G = 1, A8G = 2, A16G = 3 };          // ACCEL_CONFIG[4:3]
  enum GyroFs : uint8_t { G250 = 0, G500 = 1, G1000 = 2, G2000 = 3 };      // GYRO_CONFIG[4:3]
  static const uint8_t WHO = 0x68;      // WHO_AM_I настоящего MPU-6050
  static const int REC = 12;            // запись буфера: ax ay az gx gy gz, старшим байтом вперёд
  static const int FIFO_BYTES = 1024;

  struct Sample {
    float   a[3];                       // ускорение, g
    float   w[3];                       // угловая скорость, рад/с
    float   temp;                       // °C
    int16_t raw[6];                     // сырые отсчёты: ax ay az gx gy gz
  };

  // Найти датчик по адресу (0x68 — AD0 на GND, 0x69 — AD0 на VCC), сбросить, разбудить.
  // false — не ответил или ответил кодом, который точно не MPU-6050/6500-семейства (0x00, 0xFF).
  bool begin(TwoWire& w, uint8_t addr);
  // Пределы, полоса и частота. dlpf 0..6 (CONFIG.DLPF_CFG): 0 — самая широкая (ускорение 260 Гц, вращение 256 Гц),
  // такт вращения 8 кГц; 1..6 — 184…5 Гц, такт 1 кГц. Записей в секунду: такт / (1 + div). Ускорение датчик
  // обновляет не чаще 1 кГц — выше 1000 записей в секунду ускорение в записях повторяется.
  bool configure(AccelFs afs, GyroFs gfs, uint8_t div, uint8_t dlpf);
  bool read(Sample& s);                 // ускорение, температура, вращение — одним чтением (14 байт)
  bool read_accel(int16_t a[3]);        // только ускорение (6 байт) — быстрый опрос в ожидании окна
  // Что записано в регистры: PWR_MGMT_1, SMPLRT_DIV, CONFIG, GYRO_CONFIG, ACCEL_CONFIG, FIFO_EN.
  void readback(uint8_t out[6]);

  // ---- буфер датчика ----
  bool fifo_begin();                    // ускорение и три оси вращения в буфер (12 байт на запись)
  bool fifo_reset();                    // опустошить: с этого момента в буфере только новые записи
  int  fifo_count();                    // байт в буфере; -1 — ошибка шины
  // Забрать целые записи, не больше max. n — сколько забрано. false — ошибка шины или буфер переполнялся с
  // последнего сброса (записи сдвинуты — окно не годится); тогда буфер сброшен.
  bool fifo_read(int16_t (*rec)[6], int max, int& n);
  // Измерить размер буфера: сбросить, ждать до wait_ms, пока счётчик не перестанет расти. Байт; 0 — ошибка.
  int  fifo_measure(uint32_t wait_ms);
  // Сколько мкс можно не трогать буфер после сброса, чтобы он точно не переполнился (запас — 4 записи)
  uint32_t fifo_safe_us() const;

  bool has_mag() const { return false; }
  bool genuine() const { return who_ == WHO; }
  uint8_t  addr() const { return addr_; }
  uint8_t  who() const { return who_; }
  float    accel_lsb() const { return a_lsb_; }   // отсчётов на g
  float    gyro_lsb() const { return g_lsb_; }    // отсчётов на °/с
  float    odr_hz() const { return odr_; }        // записей в секунду
  uint32_t errors() const { return err_; }
  uint32_t overflows() const { return ovf_; }

 private:
  bool wr(uint8_t reg, uint8_t v);
  bool rd(uint8_t reg, uint8_t* buf, size_t n);
  TwoWire* w_ = nullptr;
  uint8_t  addr_ = 0, who_ = 0;
  float    a_lsb_ = 8192.0f, g_lsb_ = 32.8f, odr_ = 1000.0f;
  int      fsize_ = FIFO_BYTES;          // размер буфера: измеренный (fifo_measure)
  uint32_t err_ = 0, ovf_ = 0;
};
