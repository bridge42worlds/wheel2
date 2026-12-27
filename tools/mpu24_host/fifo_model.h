#pragma once
// Host-only exercise of the production gate/drain code. No board or radio.
// One half-us clock per I2C controller, 9 clocks/byte incl ACK at 400 kHz.
#include "../../firmware/prime_lab/mpu_dual_fifo.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>

#define CHECK(x) do { if(!(x)){std::fprintf(stderr,"line %d: %s\n",__LINE__,#x);std::abort();} } while(0)

namespace {
enum Fault { OK, Stale, ShortLead, NackBurst, OverflowLatch, TornTail, ExtraFrame,
             Hang, DelayedClose, StoppedClock, SensorReset, Timeout };

uint16_t word(unsigned ch,unsigned frame,unsigned axis){
  // Intentional exact duplicate pairs. Exercise negatives and an all-zero word.
  if(frame<2)return axis==0 ? 0x8000 : axis==1 ? 0xffff : 0;
  return uint16_t(0xa915u*ch + 0x7103u*(frame/2) + 0x3f0bu*axis);
}
struct Sensor {
  uint64_t next=0;
  unsigned period=250, phase=1, generated=0, sent=0, peak=0;
  bool enabled=false, active=false, overflow=false, underflow=false;
  unsigned count()const{return 6*generated-sent;}
  void tick(uint64_t t){
    while(active && next<=t){
      ++generated;
      next+=period;
      peak=std::max(peak,count());
      if(peak>512)overflow=true;
    }
  }
};
struct Bus {
  Sensor s[4];
  uint64_t t;
  unsigned overhead;
  uint32_t jitterSeed=0;
  Fault fault=OK;
  unsigned badCh=0;
  uint32_t firstDone=0;
  Bus(uint32_t start,unsigned us):t(2ull*start),overhead(us){}
  unsigned overheadUs(){
    if(!jitterSeed)return overhead;
    jitterSeed=jitterSeed*1664525u+1013904223u;
    return 40u+(jitterSeed>>16)%361;
  }
  uint32_t now()const{return uint32_t(t/2);}
  void waitUntil(uint32_t due){
    int32_t d=int32_t(due-now());
    if(d>0)t+=2u*unsigned(d);
  }
  bool write(unsigned ch,uint8_t reg,uint8_t val){
    CHECK(ch<4);
    Sensor& f=s[ch];
    t+=135+2*overheadUs();
    if(ch==badCh && fault==DelayedClose && f.active)t+=2000;
    f.tick(t);
    if(reg==0x6a){
      CHECK(!f.active);
      if(val==4){
        f.generated=f.sent=f.peak=0;
        f.overflow=f.underflow=f.enabled=false;
      }else{
        CHECK(val==0x40);
        f.enabled=true;
      }
    }else{
      CHECK(reg==0x23);
      if(val==8){
        CHECK(f.enabled && !f.active);
        f.active=true;
        f.next=t+f.phase;
      }else{
        CHECK(val==0);
        f.active=false;
      }
    }
    return true;
  }
  bool read(unsigned ch,uint8_t reg,uint8_t* p,unsigned n){
    CHECK(ch<4);
    Sensor& f=s[ch];
    Fault inject=ch==badCh ? fault : OK;
    t+=135+2*overheadUs();
    f.tick(t);
    if(reg==0x72){
      CHECK(n==2);
      unsigned cnt=f.count();
      if(inject==Stale && !f.generated)cnt=6;
      if(inject==ShortLead && f.active)cnt=12;
      if(inject==TornTail && f.generated && !f.active)++cnt;
      if(inject==ExtraFrame && f.generated && !f.active && !cnt)cnt=6;
      p[0]=uint8_t(cnt>>8);
      p[1]=uint8_t(cnt);
      t+=90;
      if(!f.active && f.generated && !cnt && !firstDone)firstDone=now();
    }else if(reg==0x3a){
      CHECK(n==1);
      p[0]=f.overflow || (inject==OverflowLatch && f.generated) ? 0x10 : 0;
      t+=45;
    }else{
      CHECK(reg==0x74 && n && n%6==0 && n<=510);
      if(inject==NackBurst)return false;
      if(inject==Hang && !f.sent)t+=18000;
      if(inject==Timeout && !f.active)return false;
      if(inject==StoppedClock)f.active=false;
      if(inject==SensorReset)f.generated=0;
      for(unsigned i=0;i<n;i++){
        t+=45;
        f.tick(t);
        if(!f.count()){f.underflow=true;return false;}
        uint16_t v=word(ch,f.sent/6,f.sent/2%3);
        p[i]=uint8_t((f.sent&1) ? v : v>>8);
        ++f.sent;
      }
    }
    return true;
  }
};
} // namespace
