// zig c++ -std=c++17 -O2 tools/mpu24_host/config.cpp -o build/mpu_config.exe
#ifdef NDEBUG
#undef NDEBUG
#endif
#define MPU_DUAL
#include "../../firmware/prime_lab/mpu_dual_config.h"
#include <cassert>
#include <cstring>
#include <cstdarg>
#include <cstdio>

static int64_t clockUs=0xffff0000u; // reset wait crosses micros() rollover
struct Finished {};
static uint32_t micros(){return uint32_t(clockUs);}
static int64_t esp_timer_get_time(){return clockUs;}
static int64_t stopAt;
static void delay(unsigned ms){
  clockUs+=1000*ms;
  if(stopAt && clockUs>=stopAt)throw Finished{};
}
constexpr int SDA1_PIN=5,SCL1_PIN=6,SDA2_PIN=7,SCL2_PIN=8;
using portMUX_TYPE=int;
constexpr int portMUX_INITIALIZER_UNLOCKED=0;
static void portENTER_CRITICAL(int*){}
static void portEXIT_CRITICAL(int*){}
static int digitalRead(int){return 1;}
static void xTaskCreatePinnedToCore(void(*)(void*),const char*,int,void*,int,void*,int){}
struct Out {char b[1460];int n=0;bool over=false;};
static void add(Out& o,const char* fmt,...){
  va_list args;va_start(args,fmt);
  o.n+=vsnprintf(o.b+o.n,sizeof(o.b)-o.n,fmt,args);
  va_end(args);
  assert(o.n<int(sizeof(o.b)));
}
namespace vl {static uint32_t calClock(int64_t& offset){offset=14;return 123;}}

struct TwoWire {
  uint8_t regs[2][256]{};
  unsigned address=0,reg=0,n=0,writes=0;
  unsigned corrupt=256,fail=256;
  void begin(int,int,int){}
  void setTimeOut(int){}
  void setClock(int){}
  void beginTransmission(uint8_t a){address=a-0x68;assert(address<2);n=0;}
  void write(uint8_t b){
    if(!n++)reg=b;
    else {regs[address][reg]=b;writes++;}
  }
  int endTransmission(bool=true){clockUs+=60;return reg==fail;}
  size_t requestFrom(uint8_t,size_t len){
    assert(reg!=0x20 && reg!=0x12); // Bosch registers
    clockUs+=200;
    return len;
  }
  uint8_t read(){unsigned r=reg++;return regs[address][r]^(r==corrupt);}
} Wire,Wire1;

#include "../../firmware/prime_lab/bmi_cal.h"

int main(){
  using namespace bcal;
  begin();
  Wire.regs[0][0x75]=0x68;
  assert(configure(0)==2 && !Wire.writes);
  for(unsigned i=0;i<4;i++){
    auto& r=bus(i).regs[i/2];
    r[0x75]=0x70;
    uint8_t xyz[]={0x80,0,0xff,0xff,0x10,uint8_t(i)};
    memcpy(r+0x3b,xyz,6);
    int64_t t=clockUs;
    assert(mdual::configure(calIO,i));
    assert(clockUs-t>=162000);
    assert(r[0x6b]==1 && !r[0x6c] && !r[0x19] && !r[0x1a] && !r[0x1b]);
    assert(r[0x1c]==16 && r[0x1d]==8 && !r[0x23] && !r[0x37]);
    assert(r[0x38]==16 && r[0x6a]==0x40);
  }
  Wire1.corrupt=0x1c;
  assert(configure(3)==6);
  Wire1.corrupt=0x73;
  assert(configure(1)==9);
  Wire1.corrupt=256; Wire1.fail=0x75;
  assert(configure(3)==1);
  Probe p{};
  diagnose(p);
  assert(p.id[0][0]==0x70 && p.id[1][3]==-1);
  Wire1.fail=256;
  stopAt=clockUs+2300000;
  try {run(nullptr);}catch(Finished&){}
  assert(present==15 && count==N && !errors);
  Out o{};
  tel(o);
  assert(!o.over && strstr(o.b,"\"bc\":[15,0,") && strstr(o.b,"\"bt\":[null,null,null,null],\"bte\":0"));
  const char* frames=strstr(o.b,",123,14,\"");
  assert(frames);
  frames+=9;
  assert(strchr(frames,'"')-frames==N*4*16);
  for(unsigned i=0;i<N*4;i++,frames+=16){
    char expected[13];
    snprintf(expected,sizeof expected,"0080ffff%02x10",i%4);
    assert(!memcmp(frames+4,expected,12));
  }
  printf("MPU6500 config, readback, 4-channel LE calibration and rollover OK (%d bytes)\n",o.n);
}
