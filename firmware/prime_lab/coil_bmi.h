#pragma once
#include <Wire.h>
#include "coil_speed.h"

namespace coilBmi {
static uint8_t address = 0x68;
struct Reading {
  uint32_t at, samples, errors;
  float gyro, period;
  bool online;
  uint8_t detected;
};
static Reading latest{};
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

static bool readBytes(uint8_t reg, uint8_t *data, size_t size) {
  Wire1.beginTransmission(address);
  Wire1.write(reg);
  if (Wire1.endTransmission(false) || Wire1.requestFrom(address,size)!=size) return false;
  for (size_t i=0; i<size; ++i) data[i] = Wire1.read();
  return true;
}
static bool writeByte(uint8_t reg, uint8_t value) {
  Wire1.beginTransmission(address);
  Wire1.write(reg);
  Wire1.write(value);
  return Wire1.endTransmission()==0;
}
static bool configure() {
  uint8_t value;
  // Detect SDO high or low. Only configure a verified BMI160.
  address=0x69;
  if (!readBytes(0,&value,1) || value!=0xd1) {
    address=0x68;
    if (!readBytes(0,&value,1) || value!=0xd1) return false;
  }
  if (!writeByte(0x7e,0x11)) return false;
  delay(10);
  if (!writeByte(0x7e,0x15)) return false;
  delay(100);
  // 100 Hz, ±4 g, ±1000 degrees per second.
  return writeByte(0x40,0x28) && writeByte(0x41,5) && writeByte(0x42,0x28) &&
         writeByte(0x43,1) && readBytes(3,&value,1) && (value&0x3c)==0x14;
}
static void task(void*) {
  Reading r{};
  coilSpeed::Meter meter;
  for (;;) {
    if (!r.online) {
      if (!configure()) { delay(2000); continue; }
      meter = coilSpeed::Meter{};
    }
    uint8_t raw[12];
    r.online = readBytes(0x0c,raw,sizeof raw);
    if (r.online) {
      int16_t v[6];
      for (int i=0; i<6; ++i) v[i]=int16_t(raw[2*i] | uint16_t(raw[2*i+1])<<8);
      r.detected = address;
      r.at = millis();
      meter.sample(v+3,v,r.at);
      r.gyro = meter.gyro;
      r.period = meter.periodic();
      r.samples = meter.count;
    } else ++r.errors;
    portENTER_CRITICAL(&mux);
    latest = r;
    portEXIT_CRITICAL(&mux);
    delay(r.online ? 20 : 2000);
  }
}
static void begin() {
#ifdef COIL_BMI
  if (agent::device_id()!=13 && agent::device_id()!=21) return;
#endif
  xTaskCreatePinnedToCore(task,"coil-bmi",4096,nullptr,1,nullptr,1);
}
static void telemetry(Out& o) {
  portENTER_CRITICAL(&mux);
  const Reading r = latest;
  portEXIT_CRITICAL(&mux);
  add(o,",\"tach_addr\":%u",r.online ? unsigned(r.detected) : 0u);
  add(o,",\"tach\":[%u,%u,%u,%u,%.3f,%.3f]",unsigned(r.online),millis()-r.at,
      r.samples,r.errors,r.gyro,r.period);
}
}
