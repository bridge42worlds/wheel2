#pragma once
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstdarg>
#include <algorithm>
using std::min;
using std::max;
#ifdef BMI_WINDOWS
static uint32_t now;
struct Finished {};
static void tick(unsigned ms);
static void sensorReading(bool second,unsigned addr,uint8_t* b);
#ifdef BMI_AIR_REPLAY
static void fifoReading(bool second,unsigned addr,unsigned time,uint8_t* b);
#endif
#else
static uint32_t now=0xffff0000u;
#endif
static uint32_t micros(){return now+=5;}
static void delay(unsigned ms){now+=1000*ms;
#ifdef BMI_WINDOWS
 tick(ms);
#endif
}
static void vTaskDelete(void*){}
struct PrimeStats {};
static bool prime_small(unsigned n,PrimeStats&){
  if(n<2)return false;
  for(unsigned i=2;i*i<=n;i++)if(n%i==0)return false;
  return true;
}
struct Out {char buf[1460];int n=0;};
static void add(Out& o,const char* fmt,...){
  va_list args;va_start(args,fmt);
  o.n+=vsnprintf(o.buf+o.n,sizeof(o.buf)-o.n,fmt,args);
  va_end(args);assert(o.n<int(sizeof(o.buf)));
}
struct TwoWire {
  unsigned drained[2]={};
  unsigned a,reg,n,pos,left,flush[2]={};
  uint8_t regs[2][256]={},buf[128]={};
  void beginTransmission(uint8_t addr){a=addr-0x68;assert(a<2);n=0;}
  void write(uint8_t v){
    if(!n++)reg=v;
    else {regs[a][reg]=v;if(reg==0x7e&&v==0xb0){flush[a]=now;drained[a]=0;}}
  }
  int endTransmission(bool=true){now+=80;return 0;}
  size_t requestFrom(uint8_t,size_t size){
    assert(size<=sizeof(buf));pos=0;now+=200;
    uint32_t val=regs[a][reg];
#ifdef BMI_WINDOWS
    extern TwoWire Wire1;
    if(reg==0x12){sensorReading(this==&Wire1,a,buf);return size;}
#endif
    if(reg==0)val=0xd1;
    if(reg==2)val=0x1000;
    if(reg==0x18)val=uint64_t(now)*16/625;
    if(reg==0x18 && size==12){
      memset(buf,0,12);
      memcpy(buf,&val,3);
      unsigned length=(now-flush[a])/625*6;
      buf[10]=length;buf[11]=length>>8;
      return size;
    }
    if(reg==0x22)val=(now-flush[a])/625*6;
    if(reg==0x24){
#ifdef BMI_AIR_REPLAY
      assert(size%6==0);
      for(unsigned k=0;k<size;k+=6)
        fifoReading(this==&Wire1,a,flush[a]+625*(++drained[a]),buf+k);
#else
      uint16_t xyz[]={0xfffd,2,6};
      for(unsigned k=0;k<size;k+=6)memcpy(buf+k,xyz,6);
#endif
      now+=size*23;
    }else memcpy(buf,&val,size);
    return size;
  }
  int read(){return buf[pos++];}
} Wire,Wire1;
