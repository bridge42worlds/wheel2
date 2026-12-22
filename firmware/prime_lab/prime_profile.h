#pragma once
// Included after primes.h/jsonout.h. No change to the raw result or its counters.
template<unsigned Bits> struct PrimeProfile {
  struct Model {
    uint64_t odd[Bits], twos;
    void count(uint32_t v) {
      if (v & 1) ++odd[31 - __builtin_clz(v)];
      else if (v == 2) ++twos;
    }
    void emit(Out& out) const {
      add(out,"[%llu",twos);
      for(auto n:odd) add(out,",%llu",n);
      add(out,"]");
    }
  } raw, magnitude;
  bool enabled;
  uint64_t negative, absHits, below, above, both;
  void observe(uint32_t v, bool hit, PrimeStats& diagnostic, bool include=true) {
    raw.count(v);
    enabled=include;
    if(include && !(v&1)){
      // Unsigned raw code. Zero has neighbours -1 and 1, neither prime.
      const bool lo=v!=0 && prime_small(v-1,diagnostic);
      const bool hi=prime_small(v+1,diagnostic);
      below+=lo;
      above+=hi;
      both+=lo && hi;
    }
    if(v >= (1u << (Bits-1))) {
      ++negative;
      v=(1u<<Bits)-v;
      hit=prime_small(v,diagnostic);
    }
    magnitude.count(v);
    absHits+=hit;
  }
  void emit(Out& out) const {
    add(out,",\"profile\":{\"bits\":%u,\"neg\":%llu,\"absHits\":%llu,\"raw\":",Bits,negative,absHits);
    raw.emit(out);
    add(out,",\"abs\":");
    magnitude.emit(out);
    if(enabled) add(out,",\"neighbors\":[%llu,%llu,%llu]",below,above,both);
    add(out,"}");
  }
};
