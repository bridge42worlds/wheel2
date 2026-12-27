#pragma once
#ifdef BMI_MOTOR_BRIDGE
#include "jsonout.h"

namespace wheelBridge {
void clockBegin(bool motor);
void clockReceive(const uint8_t* src, const uint8_t* data, int len, uint32_t local);
void clockTemperature(float temp, uint32_t at);
void clockTelemetry(Out& out);
bool command(const char* line, uint32_t server);
void receive(const uint8_t* src, const uint8_t* data, int len);
void telemetry(Out& out);
}
#endif
