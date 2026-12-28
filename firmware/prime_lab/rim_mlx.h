#pragma once
#include <mlx90393.h>

// Dedicated open-drain bus. Never reassign either accelerometer controller.
namespace rimMlx {
constexpr int dataPin = D3, clockPin = D10;
static_assert(dataPin == 4 && clockPin == 9, "Check XIAO ESP32-S3 pinout");
static void waitHalf() { delayMicroseconds(5); }
static bool rise() {
  digitalWrite(clockPin, HIGH);
  const uint32_t start = micros();
  while (!digitalRead(clockPin)) if (micros() - start >= 500) return false;
  waitHalf();
  return true;
}
static bool startBus() {
  digitalWrite(dataPin, HIGH);
  waitHalf();
  if (!rise() || !digitalRead(dataPin)) return false;
  digitalWrite(dataPin, LOW);
  waitHalf();
  digitalWrite(clockPin, LOW);
  return true;
}
static int bitCycle(bool release) {
  digitalWrite(dataPin, release ? HIGH : LOW);
  waitHalf();
  if (!rise()) return -1;
  int bit = digitalRead(dataPin);
  digitalWrite(clockPin, LOW);
  return bit;
}
static bool putByte(uint8_t value) {
  for (int i=7; i>=0; --i) if (bitCycle((value >> i) & 1) < 0) return false;
  return bitCycle(true) == 0;
}
static bool transfer(uint8_t addr, const uint8_t* tx, size_t nt, uint8_t* rx, size_t nr) {
  bool ok = startBus() && putByte(addr << 1);
  for (size_t i=0; ok && i<nt; ++i) ok = putByte(tx[i]);
  if (ok && nr) ok = startBus() && putByte((addr << 1) | 1);
  for (size_t i=0; ok && i<nr; ++i) {
    uint8_t v = 0;
    for (int j=0; j<8; ++j) {
      int b = bitCycle(true);
      if (b < 0) { ok=false; break; }
      v = (v << 1) | b;
    }
    if (ok) ok = bitCycle(i+1 == nr) >= 0;
    rx[i] = v;
  }
  digitalWrite(clockPin, LOW);
  digitalWrite(dataPin, LOW);
  waitHalf();
  bool stopped = rise();
  digitalWrite(dataPin, HIGH);
  waitHalf();
  return ok && stopped && digitalRead(dataPin);
}

struct Reading { Mlx90393::Sample sample; uint32_t at; uint8_t address; };
static QueueHandle_t pending;
static void worker(void*) {
  Mlx90393 sensor;
  bool found = false;
  for (;;) {
    const uint32_t tick = millis();
    if (!found) {
      for (uint8_t addr=0x0c; addr<=0x0f; ++addr) {
        if (transfer(addr,nullptr,0,nullptr,0) && sensor.begin(transfer,addr)) {
          found = true;
          break;
        }
      }
    }
    if (found) {
      Reading r{};
      r.address = sensor.addr();
      r.at = millis();
      found = sensor.start();
      if (found) {
        delay(30);
        found = sensor.fetch(r.sample);
        if (found) {
          xQueueOverwrite(pending,&r);
          sensor.auto_gain(r.sample);
        }
      }
    }
    uint32_t elapsed = millis()-tick;
    delay(elapsed < 5000 ? 5000-elapsed : 5000);
  }
}
static void begin() {
  for (int pin : {dataPin,clockPin}) {
    pinMode(pin,OUTPUT_OPEN_DRAIN | PULLUP);
    digitalWrite(pin,HIGH);
  }
  pending = xQueueCreate(1,sizeof(Reading));
  if (pending && xTaskCreatePinnedToCore(worker,"rimMlx",4096,nullptr,1,nullptr,1)!=pdPASS) {
    vQueueDelete(pending);
    pending = nullptr;
  }
}
} // namespace rimMlx
