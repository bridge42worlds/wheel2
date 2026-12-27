#pragma once
// Wire-only helpers shared by the callback, motor bridge and host tests.
#include <stdint.h>
#include <string.h>

namespace bwt {
constexpr unsigned header = 28, chunk = 721, frameLimit = header + 2*chunk;
constexpr unsigned maxTurns = 3000;

inline bool isFrame(const uint8_t* p, int len) {
  return p && len >= int(header) && len <= int(frameLimit) && !memcmp(p,"BWT1",4);
}

inline uint16_t word(const uint8_t* p) {
  return uint16_t(p[0]) | uint16_t(p[1]) << 8;
}
inline uint32_t dword(const uint8_t* p) {
  return uint32_t(word(p)) | uint32_t(word(p+2)) << 16;
}

struct Session {
  uint32_t rev, ttl;
  uint8_t mac[6][6];
};

inline bool decimal(const char*& p, uint32_t maxValue, uint32_t& value) {
  value = 0;
  if (*p < '0' || *p > '9') return false;
  do {
    unsigned d = *p++ - '0';
    if (value > (maxValue - d)/10) return false;
    value = value*10 + d;
  } while (*p >= '0' && *p <= '9');
  return value > 0;
}

inline int hexDigit(char c) {
  if (c >= '0' && c <= '9') return c-'0';
  if (c >= 'a' && c <= 'f') return c-'a'+10;
  if (c >= 'A' && c <= 'F') return c-'A'+10;
  return -1;
}

// BWM1 <revision> <seconds> E <12 hex digits per slot, separated by spaces>
inline bool parse(const char* line, Session& result) {
  if (strncmp(line, "BWM1 ", 5)) return false;
  const char* p = line+5;
  if (!strcmp(p, "0")) { result = {}; return true; }
  Session next{};
  if (!decimal(p, 0x7fffffffu, next.rev) || *p++ != ' '
      || !decimal(p, 7200, next.ttl) || strncmp(p, " E ", 3)) return false;
  p += 2;
  for (int i=0; i<6; i++) {
    if (*p++ != ' ') return false;
    bool any = false;
    for (auto& octet : next.mac[i]) {
      int hi = hexDigit(*p++);
      if (hi < 0) return false;
      int lo = hexDigit(*p++);
      if (lo < 0) return false;
      octet = uint8_t(hi*16 + lo);
      any |= octet != 0;
    }
    if (!any || (next.mac[i][0] & 1)) return false;
    for (int j=0; j<i; j++)
      if (!memcmp(next.mac[j], next.mac[i], 6)) return false;
  }
  if (*p) return false;
  result = next;
  return true;
}

struct Lease {
  Session session{};
  uint32_t host = 0, generation = 0, expiry = 0;

  bool active(uint32_t now) {
    // Clear an expired lease permanently, even after the next millis() wrap.
    if (session.rev && int32_t(expiry-now) <= 0) session.rev = 0;
    return session.rev != 0;
  }

  bool apply(const Session& next, uint32_t server, uint32_t now) {
    if (next.rev && active(now) && next.rev == session.rev) {
      // Repeated commands extend the lease without invalidating deduplication.
      if (server != host || memcmp(next.mac, session.mac, sizeof next.mac)) return false;
    } else {
      session = next;
      host = server;
      ++generation;
    }
    expiry = now + 1000*next.ttl;
    return true;
  }
};

struct Key {
  uint32_t turn, bit;
};

// A turn has one START and at most three DATA parts from each of six senders.
inline bool localFrame(const Session& s, const uint8_t* src, const uint8_t* p, int len, Key& key) {
  if (!isFrame(p, len) || !s.rev || dword(p+4) != s.rev || !src) return false;
  const uint32_t turn = dword(p+8);
  const unsigned kind = word(p+16), slot = word(p+18), part = word(p+20);
  const unsigned total = word(p+22), stamp = word(p+24), n = word(p+26);
  if (!turn || turn > maxTurns || slot >= 6 || memcmp(src, s.mac[slot], 6)
      || len != int(header + 2*n)) return false;
  if (kind == 1) {
    if (slot != 5 || part || total || n || stamp > 16) return false;
    key = {turn, 1u << 18};
    return true;
  }
  if (kind != 2 || total > 3*chunk || part >= 3) return false;
  if (total == 0) {
    if (part || n) return false;
  } else {
    if (part*chunk >= total) return false;
    const unsigned remaining = total - part*chunk;
    if (n != (remaining < chunk ? remaining : chunk)) return false;
  }
  key = {turn, 1u << (3*slot + part)};
  return true;
}

struct Sent {
  uint32_t mask[maxTurns];
  bool seen(Key key) const { return mask[key.turn-1] & key.bit; }
  void mark(Key key) { mask[key.turn-1] |= key.bit; }
};
}  // namespace bwt
