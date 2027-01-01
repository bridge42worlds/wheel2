#pragma once
#include <stdint.h>

// AIR tags use one bit per pass. Service traffic uses bits 21..27 (packet kind).
// The pending send carries a generation, so a late result cannot update a new turn.
namespace pulse_tx {
enum Failure { QUEUE, EXPIRED, RATE, SEND, CALLBACK, UNKNOWN, COUNT };
constexpr uint32_t service(unsigned kind){return 1u<<(20+kind);}
constexpr uint32_t tag(uint32_t generation,unsigned kind,unsigned pass){
  return generation | (kind<<5) | pass;
}
constexpr uint32_t resultBit(unsigned kind,unsigned pass){
  return kind==4 ? 1u<<pass : service(kind);
}
struct Report {
  uint32_t ok,fail[COUNT];
};
struct Tracker {
  uint32_t generation=0,successes[20]{};
  Report result{};
  uint32_t begin(){
    generation+=256;
    if(!generation)generation=256;
    result={};
    for(auto& n:successes)n=0;
    return generation;
  }
  void complete(uint32_t key,Failure error){
    if(!generation || (key&~255u)!=generation)return;
    unsigned kind=(key>>5)&7,pass=key&31;
    if(!kind||pass>=20)return;
    if(error!=COUNT)result.fail[error]|=resultBit(kind,pass);
    else if(kind==4)++successes[pass];
  }
  Report snapshot(unsigned parts)const{
    auto r=result;
    for(unsigned k=0;k<20;k++)if(successes[k]==parts)r.ok|=1u<<k;
    return r;
  }
};
}
namespace group {
uint32_t pulseBegin();
bool pulseSend(const uint8_t*,int,uint32_t);
pulse_tx::Report pulseResult(unsigned parts);
}
