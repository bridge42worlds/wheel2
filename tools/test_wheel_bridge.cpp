// Offline only. Build with: c++ -std=c++17 tools/test_wheel_bridge.cpp
#include "../firmware/prime_lab/wheel_bridge_wire.h"
#include <assert.h>
#include <stdio.h>

static const char* request = "BWM1 42 60 E 020000000001 020000000002 020000000003 020000000004 020000000005 02000000000A";

static void controls() {
  bwt::Lease lease;
  bwt::Session cfg;
  assert(!lease.active(0));
  assert(bwt::parse(request,cfg));
  assert(cfg.rev == 42 && cfg.ttl == 60 && cfg.mac[5][5] == 10);
  char truncated[128]{};
  for (unsigned i=0; i<strlen(request); i++) {
    memcpy(truncated, request, i);
    truncated[i] = 0;
    assert(!bwt::parse(truncated, cfg));
  }
  const char* invalid[] = {
      "BWM1 0 ", "BWM1 4294967297 1 E 020000000001 020000000002 020000000003 020000000004 020000000005 020000000006",
      "BWM1 1 7201 E 020000000001 020000000002 020000000003 020000000004 020000000005 020000000006",
      "BWM1 1 60 U 020000000001 020000000002 020000000003 020000000004 020000000005 020000000006",
      "BWM1 1 60 E 020000000001 020000000002 020000000003 020000000004 020000000005 020000000001",
      "BWM1 1 60 E 020000000001 020000000002 020000000003 020000000004 020000000005 010000000008",
      "BWM1 1 60 E 020000000001 020000000002 020000000003 020000000004 020000000005 000000000000",
      "BWM1 1 60 E 020000000001 020000000002 020000000003 020000000004 020000000005 02000000000X",
  };
  for (const char* s : invalid) assert(!bwt::parse(s,cfg));
  assert(lease.apply(cfg,123,0xfffffff0));
  assert(lease.active(0xfffffff1) && lease.active(1000));
  uint32_t generation = lease.generation;
  assert(!lease.apply(cfg,456,1000));
  assert(lease.apply(cfg,123,1000) && lease.generation == generation);
  assert(lease.active(60999) && !lease.active(61000) && !lease.active(500));
  assert(lease.apply(cfg,123,62000) && lease.generation != generation);
  assert(bwt::parse("BWM1 0",cfg));
  assert(lease.apply(cfg,123,62001) && !lease.active(62001));
}

static void frames() {
  bwt::Session s;
  assert(bwt::parse(request,s));
  bwt::Key key{};
  bwt::Sent sent{};
  uint8_t packet[bwt::frameLimit]{'B','W','T','1',42};
  auto set = [&](unsigned offset, unsigned value) {
    packet[offset] = uint8_t(value);
    packet[offset+1] = uint8_t(value>>8);
  };
  static_assert(sizeof packet == 1470, "wire limit");
  auto accept = [&](int len) {
    return bwt::localFrame(s, s.mac[packet[18]], packet, len, key);
  };
  unsigned unique = 0;
  for (unsigned t=1; t<=3000; t++) {
    set(8,t);
    set(16,1); set(18,5); set(20,0); set(22,0); set(26,0);
    assert(accept(28) && !sent.seen(key));
    sent.mark(key);
    ++unique;
    set(24,10);
    assert(accept(28) && sent.seen(key));
    set(16,2); set(22,2163); set(26,721);
    for (unsigned slot=0; slot<6; slot++) {
      set(18,slot);
      for (unsigned part=0; part<3; part++) {
        set(20,part);
        assert(accept(1470) && !sent.seen(key));
        sent.mark(key);
        ++unique;
        assert(accept(1470) && sent.seen(key));
      }
    }
  }
  assert(unique == 57000);
  assert(!accept(1460) && !accept(1471));
  assert(!bwt::localFrame(s, s.mac[0], packet, 1470, key));
  set(8,3001); assert(!accept(1470));
  set(8,1); assert(accept(1470) && sent.seen(key));
  set(4,43); assert(!accept(1470));
  set(4,42); set(16,4); assert(!accept(1470));
  set(16,2); set(22,2164); assert(!accept(1470));
  set(22,1443); set(26,1); assert(accept(30));
  set(26,0); set(22,0); assert(!accept(28));
  set(20,0); assert(accept(28));
  set(16,1); set(24,17); assert(!accept(28));
  set(24,0); set(22,1); assert(!accept(28));
  set(22,0); set(18,0); assert(!accept(28));
  packet[0]='X'; assert(!accept(28));
}

int main() {
  controls();
  frames();
  puts("Bridge wire checks passed: leases, MAC filters, 3000 turns, 57000 unique frames, duplicates and malformed packets.");
}
