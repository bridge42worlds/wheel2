#pragma once
#include "bmi_dual_sync.h"
#include <string.h>

namespace bd {
// A receive-only common-view log. No replies, clock discipline or event scheduling.
// The key shared by all observers is (session, coordinator tick), never seq.
struct Witness {
  struct Sample {
    uint32_t seq, group, tick, local;
    int temp10, age;
    uint8_t phase;
  };
  static constexpr unsigned depth = 10;
  Sample rows[depth];
  uint32_t session, seq, last;
  uint8_t source[6];

  bool receive(const uint8_t* src,const Beacon& b,uint32_t local,DieReading die) {
    if (b.magic!=magic || b.slot!=leader || !b.session || b.session>0x7fffffffu ||
        (b.n!=1 && b.n!=10) || b.phase>AirDone || b.group>3000) return false;
    if (session!=b.session) {
      session=b.session;
      seq=0;
      memcpy(source,src,6);
    } else if (memcmp(source,src,6) || int32_t(b.tick-last)<=0 ||
               b.tick/500000u==last/500000u) return false;
    // Freeze temperature at reception, not at the next UDP report.
    int age=die.valid && local-die.at<=3000000u ? int((local-die.at)/1000u) : -1;
    Sample& r=rows[seq%depth];
    r={++seq,b.group,b.tick,local,age<0?0:die.temp10,age,b.phase};
    last=b.tick;
    return true;
  }

  // Append only whole samples that fit. Caller reserves the final JSON brace.
  unsigned format(char* dst,unsigned size,uint32_t boot) const {
    if (!seq || !size) return 0;
    int n=snprintf(dst,size,",\"rclock\":{\"rev\":%u,\"boot\":%u,\"marks\":[",session,boot);
    if (n<0 || unsigned(n)>=size) return 0;
    unsigned count=0;
    for (; count<depth && count<seq; ++count) {
      auto& r=rows[(seq-count-1)%depth];
      int k=snprintf(dst+n,size-n,"%s[%u,%u,%u,%u,%u,%d,%d]",count?",":"",
                     r.seq,r.group,unsigned(r.phase),r.tick,r.local,r.temp10,r.age);
      if (k<0 || unsigned(n+k)+3>size) break;
      n+=k;
    }
    if (!count) return 0;
    memcpy(dst+n,"]}",3);
    return unsigned(n)+2;
  }
};
} // namespace bd
