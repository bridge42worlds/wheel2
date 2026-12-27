// zig c++ -std=c++17 -O2 tools/test_bmi_defer.cpp -o build/test_bmi_defer.exe
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "../firmware/prime_lab/bmi_defer.h"
#include <cassert>
#include <chrono>
#include <cstdio>
#include <thread>
#include <vector>

static bd::Queue q;
static bool prime[65536];
static void sieve() {
  for (unsigned n = 2; n < 65536; ++n) prime[n] = true;
  for (unsigned n = 2; n < 256; ++n)
    if (prime[n])
      for (unsigned k = n*n; k < 65536; k += n) prime[k] = false;
}

struct Input {
  uint8_t bytes[4][6 * bd::kFrames];
  uint16_t counts[4];
  const uint8_t* p[4] = {bytes[0],bytes[1],bytes[2],bytes[3]};
  void fill(uint32_t code, bool sequence = false, bool varying = false) {
    for (unsigned i = 0; i < 4; ++i) {
      counts[i] = varying ? 63 + ((code + i) % 4) : bd::kFrames;
      for (unsigned j = 0; j < counts[i] * 3u; ++j) {
        bytes[i][2*j] = uint8_t(code);
        bytes[i][2*j + 1] = uint8_t(code >> 8);
        if (sequence) ++code;
      }
    }
  }
};

struct Expected {
  std::vector<uint16_t> abs;
  uint32_t raw = 0, words = 0;
  void add(const Input& in) {
    for (unsigned i = 0; i < 4; ++i) {
      for (unsigned j = 0; j < in.counts[i] * 6u; j += 2) {
        ++words;
        int n = in.bytes[i][j] + 256 * in.bytes[i][j+1];
        int magnitude = n < 32768 ? n : 65536 - n;
        for (int delta : {0, -1, 1}) {
          if (delta && n%2) continue;
          if (n + delta >= 2 && prime[n+delta]) ++raw;
          if (magnitude + delta >= 2 && prime[magnitude+delta])
            abs.push_back(uint16_t(magnitude + delta));
        }
      }
    }
  }
  void verify(uint32_t first, uint32_t last) const {
    assert(q.consumed() == last);
    const auto& r = q.result;
    assert(r.first == first && r.last == last);
    assert(r.words == words && r.rawHits == raw && r.n == abs.size());
    for (unsigned i = 0; i < r.n; ++i) assert(r.values[i] == abs[i]);
  }
};

static void boundaryTests() {
  q.reset();
  Input in;
  in.fill(0);
  assert(!q.push(0, in.p, in.counts));
  assert(!q.push(2, in.p, in.counts));
  assert(!q.push(1, nullptr, in.counts));
  assert(!q.push(1, in.p, nullptr));
  in.counts[3] = bd::kFrames+1;
  assert(!q.push(1, in.p, in.counts));
  in.counts[3] = 0;
  assert(!q.push(1, in.p, in.counts));
  in.counts[3] = 1;
  assert(q.ready() == 0 && q.peak() == 0 && q.consumed() == 0);
  assert(q.push(1, in.p, in.counts));
  assert(!q.push(1, in.p, in.counts));
  assert(!q.compute(0, 1) && !q.compute(1, 0) && !q.compute(1, 2));
  assert(q.compute(1, 1));
  assert(q.result.n == 0 && q.result.rawHits == 0);
  assert(q.result.words == 3*(3*bd::kFrames + 1));
  in.fill(2);
  for (unsigned i = 2; i <= bd::kTurns + 1; ++i)
    assert(q.push(i, in.p, in.counts));
  in.fill(4);
  assert(!q.push(bd::kTurns+2, in.p, in.counts));
  assert(q.peak() == bd::kTurns && q.ready() == bd::kTurns + 1);
  assert(!q.compute(3, bd::kTurns + 1));
  assert(q.compute(2, bd::kTurns + 1));
  assert(!q.compute(2, bd::kTurns + 1)); // duplicate leaves result alone
  assert(q.push(bd::kTurns+2, in.p, in.counts));
  assert(q.result.n == bd::kValues && q.result.rawHits == bd::kValues);
  for (unsigned i = 0; i < bd::kValues; ++i) assert(q.result.values[i] == 2+i%2);
}

static void everyCode() {
  q.reset();
  Input in;
  uint32_t code = 0;
  for (unsigned first = 1; code < 65536; first += 10) {
    Expected expected;
    for (unsigned i = first; i < first+10; ++i) {
      in.fill(code, true);
      code += 4 * bd::kFrames * 3;
      expected.add(in);
      assert(q.push(i, in.p, in.counts));
    }
    memset(in.bytes, 0, sizeof in.bytes); // the next acquisition reuses FIFO memory
    assert(q.compute(first, first+9));
    expected.verify(first, first+9);
  }
}

static void concurrent(unsigned size) {
  q.reset();
  constexpr unsigned turns = 800;
  std::thread producer([]{
    Input in;
    for (unsigned turn = 1; turn <= turns; ++turn) {
      in.fill(1231*turn, true, true);
      while (!q.push(turn, in.p, in.counts)) std::this_thread::yield();
    }
  });
  using Clock = std::chrono::steady_clock;
  Clock::duration elapsed{};
  Input in;
  for (unsigned first = 1; first <= turns; first += size) {
    unsigned last = first + size - 1;
    while (q.ready() < last) std::this_thread::yield();
    auto before = Clock::now();
    assert(q.compute(first, last));
    elapsed += Clock::now() - before;
    Expected expected;
    for (unsigned i = first; i <= last; ++i) {
      in.fill(1231*i, true, true);
      expected.add(in);
    }
    expected.verify(first, last);
  }
  producer.join();
  assert(q.ready() == turns && q.consumed() == turns && q.peak() <= bd::kTurns);
  std::printf("N=%u turns=%u peak=%u mean host compute=%.1f us\n",
    size, turns, q.peak(), std::chrono::duration<double, std::micro>(elapsed).count()*size/turns);
}

int main() {
  sieve();
  boundaryTests();
  everyCode();
  concurrent(1);
  concurrent(10);
  std::printf("ok, sizeof(bd::Queue)=%zu bytes on host\n", sizeof(q));
}
