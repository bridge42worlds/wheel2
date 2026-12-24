#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstdarg>
#include <algorithm>
using std::min;
static uint32_t now=0xffff0000u;
static uint32_t micros(){return now+=5;}
static void delay(unsigned ms){now+=1000*ms;}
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
  unsigned a,reg,n,pos,left,flush[2]={};
  uint8_t regs[2][256]={},buf[128]={};
  void beginTransmission(uint8_t addr){a=addr-0x68;assert(a<2);n=0;}
  void write(uint8_t v){
    if(!n++)reg=v;
    else {regs[a][reg]=v;if(reg==0x7e&&v==0xb0)flush[a]=now;}
  }
  int endTransmission(bool=true){now+=80;return 0;}
  size_t requestFrom(uint8_t,size_t size){
    assert(size<=sizeof(buf));pos=0;now+=200;
    uint32_t val=regs[a][reg];
    if(reg==0)val=0xd1;
    if(reg==2)val=0x1000;
    if(reg==0x18)val=uint64_t(now)*16/625;
    if(reg==0x22)val=(now-flush[a])/625*6;
    if(reg==0x24){
      uint16_t xyz[]={0xfffd,2,6};
      for(unsigned k=0;k<size;k+=6)memcpy(buf+k,xyz,6);
      now+=size*23;
    }else memcpy(buf,&val,size);
    return size;
  }
  int read(){return buf[pos++];}
} Wire,Wire1;
#include "../firmware/prime_lab/bmi25_four.h"
int main(){
  using namespace bmi25;
  assert(&bus(0)==&Wire && &bus(1)==&Wire1 && &bus(2)==&Wire && &bus(3)==&Wire1);
  for(unsigned i=0;i<4;i++)assert(address(i)==(i<2?0x68:0x69));
  run(nullptr);
  assert(done==4 && !failed && mask==15);
  for(auto& p:pages){
    assert(p.complete==240);
    for(auto& r:p.sensor){
      unsigned f=r.frames;
      assert(r.ok==240 && f>=64*240 && f<=66*240);
      assert(r.raw.direct==f && r.mag.direct==2*f);
      for(auto c:{r.raw,r.mag})assert(c.below==f && c.above==2*f && c.both==f);
      assert(r.negative==f && r.repeat==f-240);
    }
  }
  for(unsigned i=0;i<16;i++){
    Out o{};add(o,"{\"id\":25");tel(o);add(o,"}");puts(o.buf);
  }
  Result r{};gate[0]={0,12,0,40541,true};
  uint16_t edge[]={0,1,0x8000,0xffff,0xfffe,0x7fff};
  memcpy(bytes[0],edge,sizeof(edge));analyze(0,r);
  assert(r.mag.direct==1 && r.raw.direct==0 && r.negative==3);
  assert(r.mag.above==1 && r.mag.below==0);
  assert(r.raw.above==0 && r.raw.below==0);
}
