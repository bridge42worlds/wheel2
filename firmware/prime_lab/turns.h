#pragma once
#ifdef WHEEL_TURNS
#ifndef WHEEL_BATCH_HZ
#error WHEEL_TURNS requires WHEEL_BATCH_HZ
#endif
#include "primes.h"
#include "jsonout.h"
namespace turns {
bool init();
void request(const GenConfig&);
uint32_t requested(uint16_t &hz);
void sample(uint32_t cid, int64_t t, const int32_t *raw);
void mark(uint32_t cid, int64_t top);
void fail(uint32_t cid, int code);
void consume(const GenConfig&, PrimeStats&, const volatile bool &cancel);
void telemetry(Out&,const GenConfig&);
}
#endif
