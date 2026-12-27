#pragma once
// One acquisition task publishes complete turns. One computation task
// owns the result and returns storage only after finishing the whole group.
#include <stdint.h>
#include <string.h>
#ifdef ARDUINO
#include "primes.h"
#endif

namespace bd {
constexpr uint32_t kTurns = 32;
#ifdef MPU_DUAL
constexpr uint32_t kFrames = 448; // Multiple FIFO drains, 18 degrees at 8 kHz.
#else
constexpr uint32_t kFrames = 170; // XYZ frames per sensor, 1024-byte FIFO
#endif
constexpr uint32_t kSensors = 4;
// An odd code gives at most one hit. For even codes only 2 can itself
// be prime, in which case the lower neighbour is 1. Hence at most two.
constexpr uint32_t kValues = kTurns * kSensors * kFrames * 3 * 2;

struct Result {
  uint32_t first, last, words, rawHits, n;
  uint16_t values[kValues]; // ABS with neighbours, including repeats
};

// Allocate once in PSRAM and call reset() before first use. Neither task
// allocates memory at the barrier or during acquisition.
class Queue {
#ifndef ARDUINO
  friend struct QueueProbe; // host-only byte-for-byte replay
#endif
  struct Turn {
    uint16_t counts[kSensors];
    uint8_t bytes[kSensors][kFrames * 6];
  } ring[kTurns];
  uint32_t written, released, high;
#ifdef ARDUINO
  PrimeStats checks;
  bool prime(uint32_t n) { return prime_small(n, checks); }
#else
  // Standalone host equivalent for the uint16_t domain.
  static bool prime(uint32_t n) {
    if (n < 4) return n >= 2;
    if (!(n & 1)) return false;
    for (uint32_t q = 3; q*q <= n; q += 2) if (!(n % q)) return false;
    return true;
  }
#endif

  void check(uint32_t n, bool magnitude) {
    if (!prime(n)) return;
    if (magnitude) result.values[result.n++] = uint16_t(n);
    else ++result.rawHits;
  }
  void count(uint32_t n, bool magnitude) {
    check(n, magnitude);
    if (n & 1) return;
    if (n) check(n-1, magnitude);
    check(n+1, magnitude);
  }

public:
  Result result;

  // Exclusive, between runs. Buffers outside their published lengths
  // are deliberately left untouched.
  void reset() {
    written = released = high = 0;
    result.first = result.last = result.words = result.rawHits = result.n = 0;
#ifdef ARDUINO
    checks = {};
#endif
  }
  uint32_t ready() const { return __atomic_load_n(&written, __ATOMIC_ACQUIRE); }
  uint32_t consumed() const { return __atomic_load_n(&released, __ATOMIC_ACQUIRE); }
  uint32_t peak() const { return __atomic_load_n(&high, __ATOMIC_RELAXED); }

  // Acquisition only. The caller supplies four trimmed windows in order of
  // passage. A gap, a partial turn or a full ring never advances the cursor.
  bool push(uint32_t turn, const uint8_t* const frames[kSensors],
            const uint16_t counts[kSensors]) {
    if (!turn || turn - 1 != ready() || !frames || !counts) return false;
    const uint32_t depth = turn - consumed();
    if (depth > kTurns) return false;
    for (unsigned i = 0; i < kSensors; ++i)
      if (!frames[i] || !counts[i] || counts[i] > kFrames) return false;
    Turn& t = ring[(turn - 1) % kTurns];
    for (unsigned i = 0; i < kSensors; ++i) {
      t.counts[i] = counts[i];
      memcpy(t.bytes[i], frames[i], 6u * counts[i]);
    }
    if (depth > peak()) __atomic_store_n(&high, depth, __ATOMIC_RELAXED);
    __atomic_store_n(&written, turn, __ATOMIC_RELEASE);
    return true;
  }

  // Computation task only, at the common deadline. A repeated command is
  // rejected without touching result. Keep result until the next compute.
  bool compute(uint32_t first, uint32_t last) {
    if (!first || first > last || first - 1 != consumed() || last > ready())
      return false;
    result.first = first;
    result.last = last;
    result.words = result.rawHits = result.n = 0;
    for (uint32_t index = first - 1; index < last; ++index) {
      const Turn& t = ring[index % kTurns];
      for (unsigned i = 0; i < kSensors; ++i) {
        const uint8_t* p = t.bytes[i];
        const uint32_t words = 3u * t.counts[i];
        result.words += words;
        for (uint32_t j = 0; j < words; ++j, p += 2) {
          const uint32_t raw = p[0] | (uint32_t(p[1]) << 8);
          count(raw, false);
          count(raw >= 32768 ? 65536u - raw : raw, true);
        }
      }
    }
    __atomic_store_n(&released, last, __ATOMIC_RELEASE);
    return true;
  }
};
} // namespace bd
