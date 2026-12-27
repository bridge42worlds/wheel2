#pragma once
#ifdef BMI_MOTOR_BRIDGE
#include "jsonout.h"

namespace wheelBridge {
void begin();
bool command(const char* line, uint32_t server);
void receive(const uint8_t* src, const uint8_t* data, int len);
void telemetry(Out& out);
}
#endif
