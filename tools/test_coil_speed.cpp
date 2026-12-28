#include "../firmware/prime_lab/coil_speed.h"
#include <cassert>
#include <cstdio>

int main() {
  const double speeds[] = {0, 20, 50, 68, 75, 80, 90};
  for (double rpm: speeds) {
    coilSpeed::Meter meter;
    double omega = rpm * 2 * 3.141592653589793 / 60;
    int16_t gyro[3] = {0,0,int16_t(-rpm*6*32.8)};
    for (unsigned i=0; i<800; ++i) {
      unsigned ms=i*20+i%3;
      double angle=omega*ms/1000;
      int16_t acc[3] = {int16_t(8192*(cos(angle)+.14*omega*omega/9.80665)+40*sin(i)),
                        int16_t(8192*sin(angle)+50*cos(i)),12};
      meter.sample(acc,gyro,ms);
    }
    printf("%.0f rpm: gyro %.3f, period %.3f\n",rpm,meter.gyro,meter.periodic());
    assert(fabs(meter.gyro-rpm)<.02);
    if (rpm) assert(fabs(meter.periodic()-rpm)<1.5);
    else assert(meter.periodic()<0);
    int16_t zero[3]={};
    meter.sample(zero,zero,18000);
    assert(meter.periodic()<0 && meter.count==1);
  }
}
