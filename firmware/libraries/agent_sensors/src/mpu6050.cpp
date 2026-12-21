#include "mpu6050.h"

// Регистры MPU-6050 (RM-MPU-6000A-00 rev 4.2)
static const uint8_t R_SMPLRT_DIV = 0x19;
static const uint8_t R_CONFIG = 0x1A;           // [2:0] DLPF_CFG
static const uint8_t R_GYRO_CONFIG = 0x1B;      // [4:3] FS_SEL
static const uint8_t R_ACCEL_CONFIG = 0x1C;     // [4:3] AFS_SEL
static const uint8_t R_FIFO_EN = 0x23;          // [7] темп., [6:4] вращение x y z, [3] ускорение
static const uint8_t R_INT_ENABLE = 0x38;       // [4] FIFO_OFLOW_EN
static const uint8_t R_INT_STATUS = 0x3A;       // [4] FIFO_OFLOW_INT; чтение сбрасывает
static const uint8_t R_ACCEL_XOUT_H = 0x3B;     // ax ay az, температура, gx gy gz — 14 байт, старшим вперёд
static const uint8_t R_SIGNAL_PATH_RESET = 0x68;
static const uint8_t R_USER_CTRL = 0x6A;        // [6] FIFO_EN, [2] FIFO_RESET (сам гаснет)
static const uint8_t R_PWR_MGMT_1 = 0x6B;       // [7] сброс, [6] сон, [2:0] такт (1 — гироскоп X)
static const uint8_t R_PWR_MGMT_2 = 0x6C;       // 0 — все оси включены
static const uint8_t R_FIFO_COUNTH = 0x72;      // далее FIFO_COUNTL
static const uint8_t R_FIFO_R_W = 0x74;
static const uint8_t R_WHO_AM_I = 0x75;

static const uint8_t FIFO_ACCEL_GYRO = 0x78;    // в буфере: ax ay az gx gy gz (порядок — по номерам регистров)
static const int CHUNK = 120;                   // байт за одно чтение буфера: 10 записей (буфер Wire — 128)

bool Mpu6050::wr(uint8_t reg, uint8_t v) {
  w_->beginTransmission(addr_);
  w_->write(reg);
  w_->write(v);
  if (w_->endTransmission() != 0) {
    ++err_;
    return false;
  }
  return true;
}

bool Mpu6050::rd(uint8_t reg, uint8_t* buf, size_t n) {
  w_->beginTransmission(addr_);
  w_->write(reg);
  if (w_->endTransmission(false) != 0) {
    ++err_;
    return false;
  }
  if (w_->requestFrom((int)addr_, (int)n) != (int)n) {
    ++err_;
    return false;
  }
  for (size_t i = 0; i < n; ++i) buf[i] = (uint8_t)w_->read();
  return true;
}

bool Mpu6050::begin(TwoWire& w, uint8_t addr) {
  w_ = &w;
  addr_ = addr;
  uint8_t id = 0;
  if (!rd(R_WHO_AM_I, &id, 1)) return false;
  who_ = id;
  // 0x00/0xFF — пустая шина или не тот чип; 0x47 — ICM-42688 (тот же адрес и регистр номера)
  if (id == 0x00 || id == 0xFF || id == 0x47) return false;
  wr(R_PWR_MGMT_1, 0x80);               // сброс: регистры в исходное, датчик засыпает
  delay(100);
  wr(R_SIGNAL_PATH_RESET, 0x07);        // сброс трактов гироскопа, акселерометра, термометра
  delay(100);
  if (!wr(R_PWR_MGMT_1, 0x01)) return false;   // проснуться, такт — от гироскопа X
  delay(30);
  wr(R_PWR_MGMT_2, 0x00);
  wr(R_INT_ENABLE, 0x10);               // флаг переполнения буфера (вывод INT не подключён)
  return rd(R_WHO_AM_I, &id, 1) && id == who_;
}

bool Mpu6050::configure(AccelFs afs, GyroFs gfs, uint8_t div, uint8_t dlpf) {
  static const float A_LSB[4] = {16384.0f, 8192.0f, 4096.0f, 2048.0f};
  static const float G_LSB[4] = {131.0f, 65.5f, 32.8f, 16.4f};
  if (dlpf > 6) dlpf = 6;
  bool ok = wr(R_CONFIG, dlpf);
  ok = ok && wr(R_SMPLRT_DIV, div);
  ok = ok && wr(R_GYRO_CONFIG, (uint8_t)(gfs << 3));
  ok = ok && wr(R_ACCEL_CONFIG, (uint8_t)(afs << 3));
  if (ok) {
    a_lsb_ = A_LSB[afs & 3];
    g_lsb_ = G_LSB[gfs & 3];
    odr_ = (dlpf == 0 ? 8000.0f : 1000.0f) / (1.0f + div);
  }
  return ok;
}

bool Mpu6050::read(Sample& s) {
  uint8_t b[14];
  if (!rd(R_ACCEL_XOUT_H, b, sizeof b)) return false;
  int16_t v[7];
  for (int i = 0; i < 7; ++i) v[i] = (int16_t)((uint16_t)b[2 * i] << 8 | b[2 * i + 1]);
  for (int i = 0; i < 3; ++i) {
    s.raw[i] = v[i];                    // ускорение — слова 0..2
    s.raw[3 + i] = v[4 + i];            // вращение — слова 4..6 (слово 3 — температура)
    s.a[i] = v[i] / a_lsb_;
    s.w[i] = v[4 + i] / g_lsb_ * (float)(PI / 180.0);
  }
  s.temp = v[3] / 340.0f + 36.53f;
  return true;
}

bool Mpu6050::read_accel(int16_t a[3]) {
  uint8_t b[6];
  if (!rd(R_ACCEL_XOUT_H, b, sizeof b)) return false;
  for (int i = 0; i < 3; ++i) a[i] = (int16_t)((uint16_t)b[2 * i] << 8 | b[2 * i + 1]);
  return true;
}

void Mpu6050::readback(uint8_t out[6]) {
  memset(out, 0, 6);
  rd(R_PWR_MGMT_1, &out[0], 1);
  rd(R_SMPLRT_DIV, &out[1], 1);
  rd(R_CONFIG, &out[2], 1);
  rd(R_GYRO_CONFIG, &out[3], 1);
  rd(R_ACCEL_CONFIG, &out[4], 1);
  rd(R_FIFO_EN, &out[5], 1);
}

bool Mpu6050::fifo_begin() {
  bool ok = wr(R_FIFO_EN, 0x00);        // пока настраиваем — ничего не писать
  ok = ok && fifo_reset();
  ok = ok && wr(R_FIFO_EN, FIFO_ACCEL_GYRO);
  return ok;
}

bool Mpu6050::fifo_reset() {
  uint8_t st;
  // FIFO_EN снять и сбросить одной записью, потом включить: первая запись после сброса — с начала
  return wr(R_USER_CTRL, 0x04) && wr(R_USER_CTRL, 0x40) && rd(R_INT_STATUS, &st, 1);   // чтение гасит старый флаг
}

int Mpu6050::fifo_count() {
  uint8_t b[2];
  if (!rd(R_FIFO_COUNTH, b, 2)) return -1;
  return (int)((uint16_t)b[0] << 8 | b[1]);
}

bool Mpu6050::fifo_read(int16_t (*rec)[6], int max, int& n) {
  n = 0;
  uint8_t st = 0;
  if (!rd(R_INT_STATUS, &st, 1)) return false;
  const int cnt = fifo_count();
  if (cnt < 0) return false;
  if ((st & 0x10) || cnt >= fsize_) {   // буфер переполнялся: старое затёрто, граница записей потеряна
    ++ovf_;
    fifo_reset();
    return false;
  }
  int left = cnt / REC;
  if (left > max) left = max;
  uint8_t b[CHUNK];
  while (left > 0) {
    const int k = left * REC > CHUNK ? CHUNK / REC : left;
    if (!rd(R_FIFO_R_W, b, (size_t)(k * REC))) return false;
    for (int i = 0; i < k; ++i)
      for (int j = 0; j < 6; ++j)
        rec[n + i][j] = (int16_t)((uint16_t)b[i * REC + 2 * j] << 8 | b[i * REC + 2 * j + 1]);
    n += k;
    left -= k;
  }
  return true;
}

int Mpu6050::fifo_measure(uint32_t wait_ms) {
  if (!fifo_reset()) return 0;
  int last = -1, same = 0;
  const uint32_t t0 = millis();
  while (millis() - t0 < wait_ms) {
    delay(20);
    const int c = fifo_count();
    if (c < 0) return 0;
    if (c == last) {
      if (++same >= 3) break;           // три раза подряд одно число — буфер полон
    } else {
      same = 0;
      last = c;
    }
  }
  fifo_reset();
  if (last >= 8 * REC) fsize_ = last;   // клоны (MPU-6500-семейство) бывают с буфером 512 байт
  return last < 0 ? 0 : last;
}

uint32_t Mpu6050::fifo_safe_us() const {
  const float recs = (float)(fsize_ / REC - 4);       // 1024 байта — 81 запись
  return (uint32_t)(recs / odr_ * 1e6f);
}
