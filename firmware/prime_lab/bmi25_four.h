#pragma once
// Stationary four-BMI160 bench. Each FIFO keeps sampling across both edges.
// Only bytes between the two length snapshots are candidates.
uint32_t quietUntil18;
#ifdef BMI_WINDOWS
#include "bmi_tracker.h"
#endif
namespace bmi25 {
constexpr unsigned period=810811, width=40541;
#if defined(BMI_RADIO)
constexpr unsigned turns=3001; // 3000 exchanges, one initial alignment
#elif defined(BMI_AIR_REPLAY)
constexpr unsigned turns=241; // one acquisition for startup alignment
#else
constexpr unsigned turns=240;
#endif
constexpr uint8_t ranges[]={3,5,8,12};
struct Counts { unsigned direct,below,above,both; };
struct Result {
  Counts raw,mag;
  unsigned io,late,full,off,ok,frames,elapsed,peak,drain,negative,odd,repeat;
  unsigned startMax,widthMax;
  int64_t sum[3];
};
struct Page { Result sensor[4]; unsigned complete; };
static Page pages[4];
static unsigned done,turn,mask,failed;
static PrimeStats checks;
#ifdef BMI_RADIO
static uint8_t (*bytes)[1024];
#else
static uint8_t bytes[4][1024];
#endif
struct Gate {unsigned prefix,end; uint32_t at,elapsed; bool valid;};
static Gate gate[4];
#if defined(BMI_RADIO) || defined(BMI_AIR_REPLAY)
// Capture the BMI clock and FIFO length in the same I2C read on both
// boundaries. The two registers are sampled at different offsets in the
// burst, so compare *differences* and retain both tests independently.
struct EdgeStats {unsigned cpuOff,chipOff,both,frames,elapsed,span,index;};
static EdgeStats edges;
static unsigned edgeMode=30;
static uint32_t sensorStart[4],sensorStop[4];
#endif
static uint32_t ticks[4],clockUs[4];
static TwoWire& bus(unsigned i){return i%2 ? Wire1 : Wire;}
static uint8_t address(unsigned i){return 0x68+i/2;}
static bool read(unsigned i,uint8_t reg,uint8_t* dest,size_t size){
  auto& w=bus(i);
  w.beginTransmission(address(i)); w.write(reg);
  if(w.endTransmission(false)||w.requestFrom(address(i),size)!=size)return false;
  while(size--)*dest++=w.read();
  return true;
}
static bool set(unsigned i,uint8_t reg,uint8_t val){
  auto& w=bus(i);
  w.beginTransmission(address(i)); w.write(reg); w.write(val);
  if(w.endTransmission())return false;
  delay(2);
  uint8_t r;
  return reg==0x7e || (read(i,reg,&r,1)&&r==val);
}
static bool stamp(unsigned i,uint32_t& stamp,uint32_t& at){
  uint8_t b[3];
  if(!read(i,0x18,b,3))return false;
  at=micros(); stamp=b[0]|(b[1]<<8)|(b[2]<<16);
  return true;
}
static bool length(unsigned i,unsigned& n,uint32_t& at){
#if defined(BMI_RADIO) || defined(BMI_AIR_REPLAY)
  if(edgeMode>=16){
    uint8_t snap[12];
    if(!read(i,0x18,snap,sizeof snap))return false;
    at=micros();
    uint32_t stamp=snap[0]|(snap[1]<<8)|(snap[2]<<16);
    if(&n==&gate[i].prefix)sensorStart[i]=stamp;
    else sensorStop[i]=stamp;
    n=snap[10]+256*(snap[11]&7);
    return n%6==0;
  }
#endif
  uint8_t b[2];
  if(!read(i,0x22,b,2))return false;
  at=micros(); n=b[0]+256*(b[1]&7);
  return n%6==0;
}
static void waitFor(uint32_t t){
  while(int32_t(t-micros())>2300)delay(1);
  while(int32_t(t-micros())>0){}
}
static void openGate(unsigned i,uint32_t due){
  auto& g=gate[i];
  g={};
  waitFor(due-5000);
  if(!set(i,0x7e,0xb0))return;
#if defined(BMI_RADIO) || defined(BMI_AIR_REPLAY)
  waitFor(due-(edgeMode>=16?525:300));
#else
  waitFor(due-300);
#endif
  g.valid=length(i,g.prefix,g.at);
}
static void closeGate(unsigned i,uint32_t due,Result& r,unsigned width=40541){
  auto& g=gate[i];
  if(!g.valid){++r.io;return;}
  g.valid=false;
#if defined(BMI_RADIO) || defined(BMI_AIR_REPLAY)
  waitFor(due+width-(edgeMode>=16?525:300));
#else
  waitFor(due+width-300);
#endif
  uint32_t stop;
  if(!length(i,g.end,stop)||g.end<=g.prefix){++r.io;return;}
  g.elapsed=stop-g.at;
  unsigned startErr=abs(int32_t(g.at-due)),widthErr=abs(int32_t(g.elapsed-width));
  if(startErr>r.startMax)r.startMax=startErr;
  if(widthErr>r.widthMax)r.widthMax=widthErr;
  if(g.end>r.peak)r.peak=g.end;
  if(g.end>=1020){++r.full;return;}
  if(startErr>500 || widthErr>500){++r.late;return;}
  for(unsigned k=0;k<g.end;k+=120)
    if(!read(i,0x24,bytes[i]+k,min(120u,g.end-k))){++r.io;return;}
  unsigned dt=micros()-stop;
  if(dt>r.drain)r.drain=dt;
  double expected=double(g.elapsed)*ticks[i]/(16.0*clockUs[i]);
  unsigned frames=(g.end-g.prefix)/6;
  bool off=frames<floor(expected)||frames>ceil(expected);
#if defined(BMI_RADIO) || defined(BMI_AIR_REPLAY)
  if(edgeMode>=16){
    unsigned span=(sensorStop[i]-sensorStart[i])&0xffffffu;
    bool chipOff=frames<span/16||frames>(span+15)/16;
    edges.cpuOff+=off;edges.chipOff+=chipOff;edges.both+=off&&chipOff;
    if(off||chipOff){
      edges.frames=frames;edges.elapsed=g.elapsed;edges.span=span;edges.index=i;
    }
    if(edgeMode>=19 && edgeMode<=21)off=chipOff;
    if(edgeMode>=28){
      // Each endpoint is quantised independently to a sensor tick.
      // At exactly 16*N ticks even N-1 or N+1 frames may be consistent.
      // Preserve both point-test results in telemetry, never add samples.
      const unsigned low=span?(span-1)/16:0,high=(span+16)/16;
      double elapsedTicks=double(g.elapsed)*ticks[i]/clockUs[i];
      off=frames<low || frames>high || fabs(elapsedTicks-double(span))>4;
    }
  }
#endif
  if(off){++r.off;return;}
  g.valid=true;
}
#if defined(BMI_RADIO) && !defined(BMI_DUAL)
static void capture(unsigned n);
#endif
#ifndef BMI_DUAL
static void count(unsigned n,Counts& c,bool mag=false){
  bool hit=prime_small(n,checks);
  c.direct+=hit;
#ifdef BMI_RADIO
  if(mag&&hit)capture(n);
#endif
  if(n&1)return;
  bool lo=n && prime_small(n-1,checks), hi=prime_small(n+1,checks);
#ifdef BMI_RADIO
  if(mag&&lo)capture(n-1);
  if(mag&&hi)capture(n+1);
#endif
  c.below+=lo;c.above+=hi;c.both+=lo&&hi;
}
static void analyze(unsigned i,Result& r){
  auto& g=gate[i];
  ++r.ok;r.frames+=(g.end-g.prefix)/6;r.elapsed+=g.elapsed;
  for(unsigned k=g.prefix;k<g.end;k+=6){
    auto b=bytes[i]+k;
    if(k>g.prefix&&!memcmp(b,b-6,6))++r.repeat;
    for(int a=0;a<3;a++,b+=2){
      uint16_t x=b[0]+256*b[1];
      int32_t y=int16_t(x);
      r.sum[a]+=y;r.negative+=y<0;r.odd+=x&1;
      count(x,r.raw);
      count(unsigned(y<0?-y:y),r.mag,true);
    }
  }
}
#endif
static unsigned configure(unsigned j){
  unsigned bad=0;
  uint32_t start[4],ts[4];
  for(unsigned i=0;i<4;i++){
    uint8_t id;
    if(!read(i,0,&id,1)||id!=0xd1||!set(i,0x7e,0x11))bad|=1u<<i;
  }
  if(bad)return bad;
  delay(30);
  for(unsigned i=0;i<4;i++){
    if(!set(i,0x47,0)||!set(i,0x40,0x2c)||!set(i,0x41,ranges[j])||
       !set(i,0x45,0)||!set(i,0x47,0x40))bad|=1u<<i;
  }
  delay(65);
  for(unsigned i=0;i<4;i++){
    uint8_t s[2];
    if(!read(i,2,s,2)||s[0]||(s[1]&48)!=16||!stamp(i,ts[i],start[i]))bad|=1u<<i;
  }
  if(bad)return bad;
  delay(5000);
  for(unsigned i=0;i<4;i++){
    uint32_t end,t;
    if(!stamp(i,t,end)){bad|=1u<<i;continue;}
    clockUs[i]=end-start[i];ticks[i]=(t-ts[i])&0xffffff;
    if(ticks[i]<115000||ticks[i]>141000||!clockUs[i])bad|=1u<<i;
  }
  return bad;
}
#ifdef BMI_WINDOWS
#include "bmi_dynamic.h"
#else
static unsigned rates[4][4];
static void run(void*){
  delay(72000);
  for(;;){
    unsigned found=0;
    for(unsigned i=0;i<4;i++){
      uint8_t id;
      if(read(i,0,&id,1)&&id==0xd1)found|=1u<<i;
    }
    __atomic_store_n(&mask,found,__ATOMIC_RELEASE);
    if(found==15)break;
    delay(2000);
  }
  for(unsigned j=0;j<4;j++){
    unsigned bad=configure(j);
    if(bad){__atomic_store_n(&failed,bad,__ATOMIC_RELEASE);break;}
    for(unsigned i=0;i<4;i++)rates[j][i]=uint32_t(62500000.0*ticks[i]/clockUs[i]+0.5);
    auto& p=pages[j];
    uint32_t base=micros()+40000;
    for(unsigned t=0;t<turns;t++,base+=period){
      __atomic_store_n(&turn,t+1,__ATOMIC_RELAXED);
      waitFor(base-22000);
      __atomic_store_n(&quietUntil18,base+165000,__ATOMIC_RELEASE);
      // 15-degree spacing. Open the next FIFO before closing the current one.
      openGate(0,base);
      for(unsigned i=0;i<4;i++){
        if(i<3)openGate(i+1,base+(period*(i+1)+12)/24);
        closeGate(i,base+(period*i+12)/24,p.sensor[i]);
      }
      bool all=true;
      for(unsigned i=0;i<4;i++){
        if(gate[i].valid)analyze(i,p.sensor[i]);
        else all=false;
      }
      p.complete+=all;
    }
    __atomic_store_n(&turn,0,__ATOMIC_RELAXED);
    __atomic_store_n(&done,j+1,__ATOMIC_RELEASE);
  }
  for(unsigned i=0;i<4;i++)set(i,0x47,0);
  vTaskDelete(nullptr);
}
static void tel(Out& o){
  static unsigned page;
  unsigned n=__atomic_load_n(&done,__ATOMIC_ACQUIRE);
  add(o,",\"s\":[],\"bmi4\":{\"mask\":%u,\"fail\":%u,\"done\":%u,\"turn\":%u",
    __atomic_load_n(&mask,__ATOMIC_ACQUIRE),__atomic_load_n(&failed,__ATOMIC_ACQUIRE),n,__atomic_load_n(&turn,__ATOMIC_RELAXED));
  if(n){
    unsigned k=page++%(4*n),j=k/4,i=k%4;
    auto& r=pages[j].sensor[i];
    add(o,",\"g\":%u,\"id\":%u,\"mHz\":%u,\"complete\":%u,\"ok\":%u,\"frames\":%u,\"us\":%u",2u<<j,i+1,rates[j][i],pages[j].complete,r.ok,r.frames,r.elapsed);
    add(o,",\"io\":%u,\"late\":%u,\"full\":%u,\"off\":%u,\"peak\":%u,\"readUs\":%u,\"startErr\":%u,\"widthErr\":%u",r.io,r.late,r.full,r.off,r.peak,r.drain,r.startMax,r.widthMax);
    add(o,",\"negative\":%u,\"odd\":%u,\"repeat\":%u,\"sum\":[%lld,%lld,%lld]",r.negative,r.odd,r.repeat,r.sum[0],r.sum[1],r.sum[2]);
    auto emit=[&](const char* key,const Counts& c){add(o,",\"%s\":[%u,%u,%u,%u]",key,c.direct,c.below,c.above,c.both);};
    emit("raw",r.raw);emit("abs",r.mag);
  }
  add(o,"}");
}
#endif
}
