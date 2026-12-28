#pragma once
#include <stdint.h>
#include <math.h>

namespace coilSpeed {
struct Axis {
  int previous = 0;
  uint32_t crossing = 0;
  uint32_t period = 0;
  bool armed = false;

  void sample(int value, uint32_t now, uint32_t elapsed) {
    // A 100 ms difference cancels gravity bias and constant centripetal acceleration.
    if (value < -1300) armed = true;
    if (armed && previous < 0 && value >= 0) {
      const uint32_t edge = now - elapsed * uint32_t(value) / uint32_t(value - previous);
      period = crossing ? edge - crossing : 0;
      crossing = edge;
      armed = false;
    }
    previous = value;
  }
};

struct Meter {
  Axis axes[3];
  int16_t history[5][3] = {};
  uint32_t count = 0, last = 0;
  float gyro = 0;

  void sample(const int16_t *xyz, const int16_t *rotation, uint32_t now) {
    if (count && now-last > 60) *this = Meter{};
    float square = 0;
    for (unsigned i=0; i<3; ++i) {
      int16_t &old = history[count%5][i];
      if (count>=5) axes[i].sample(int(xyz[i])-old,now,now-last);
      old = xyz[i];
      square += float(rotation[i])*rotation[i];
    }
    const float rpm = sqrtf(square) / (32.8f * 6.f);
    gyro = count ? gyro + .2f*(rpm-gyro) : rpm;
    last = now;
    ++count;
  }

  float periodic() const {
    float sum = 0;
    int matches = 0;
    for (const auto &axis: axes) {
      if (axis.period<400 || axis.period>6000 || last-axis.crossing>axis.period+100) continue;
      const float rpm = 60000.f/axis.period;
      if (fabsf(rpm-gyro) > fmaxf(2.f,gyro*.06f)) continue;
      sum += rpm;
      ++matches;
    }
    return matches>=2 ? sum/matches : -1;
  }
};
}
