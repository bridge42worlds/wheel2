#pragma once
#include <stdint.h>
#include <stdio.h>

namespace bd {
// Unadjusted micros() readings. The coordinator owns B and C, the follower
// owns A and D. Never put leaderNow(), started or airStarted in this log.
struct RawEcho {
  uint32_t a,b,c,d;
  bool valid;
};
struct DieReading { uint32_t at; int temp10; bool valid; };
enum Mark : uint8_t { Periodic, Compute, Reemit };
struct ClockRecord {
  uint32_t seq,kind,group,at,duration;
  DieReading die;
  RawEcho echo;

  int format(char* dst,unsigned size) const {
    int age=die.valid && at-die.at<=3000000u ? int((at-die.at)/1000u) : -1;
    int n=snprintf(dst,size,"[%u,%u,%u,%u,%u,%d,%d",seq,kind,group,at,duration,
                   age<0?0:die.temp10,age);
    if(n<0 || unsigned(n)>=size)return -1;
    int tail=echo.valid ? snprintf(dst+n,size-n,",%u,%u,%u,%u]",echo.a,echo.b,echo.c,echo.d)
                        : snprintf(dst+n,size-n,"]");
    return tail<0 || unsigned(n+tail)>=size ? -1 : n+tail;
  }
};
struct ClockHistory {
  static constexpr unsigned depth=12;
  uint32_t run,seq;
  ClockRecord rows[depth];
  void record(uint32_t session,Mark kind,uint32_t group,uint32_t at,uint32_t duration,
              DieReading die,RawEcho echo){
    if(session!=run){run=session;seq=0;}
    auto& row=rows[seq%depth];
    ++seq;
    row={seq,uint32_t(kind),group,at,duration,die,echo};
  }
  // Only use the unoccupied part of the existing P3 datagram. Repeat recent
  // records newest first. Sequence gaps are observable even across UDP loss.
  template<class Output> void append(Output& o,uint32_t session) const {
    if(!session || session!=run || !seq)return;
    char part[128];
    unsigned included=0;
    for(unsigned k=0;k<depth && k<seq;k++){
      int n=rows[(seq-1-k)%depth].format(part,sizeof part);
      // Reserve prefix, array end, outer objects and terminator.
      if(n<0 || o.n+n+16>=1460)break;
      add(o,"%s%s",included?",":",\"clk\":[",part);
      ++included;
    }
    if(included)add(o,"]");
  }
};
} // namespace bd
