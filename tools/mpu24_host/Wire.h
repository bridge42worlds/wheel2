#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <algorithm>
using std::min;
using std::max;
static uint32_t now_us=1;
uint32_t micros(){return now_us;}
void delay(int ms){now_us+=ms*1000;}
static int missing=-1,stall=0;
struct TwoWire{
  struct Device {
    uint8_t regs[256]={};
    unsigned started=0,read=0,produced=0;
    void update(){
      if(regs[0x23]) produced=(micros()-started)/1000*6;
    }
  } devices[2];
  int bus,id,pos,len;
  uint8_t reg,b[128];
  bool begin(int sda,int scl,int hz){
    bus=sda==5?0:1;
    return hz==400000 && (bus?(sda==7 && scl==8):scl==6);
  }
  void setTimeOut(int){}
  void beginTransmission(int addr){id=addr-0x68;len=0;}
  void write(uint8_t v){if(!len++)reg=v;else b[0]=v;}
  int endTransmission(bool=true){
    if(bus*2+id==missing)return 1;
    auto &d=devices[id];
    if(len==2){
      d.update();
      if(reg==0x6b && b[0]==0x80)d=Device{};
      if(reg==0x23 && b[0]==8)d.started=micros();
      d.regs[reg]=b[0];
    }
    return 0;
  }
  size_t requestFrom(int,size_t n){
    auto &d=devices[id];
    d.update();
    unsigned count=d.produced-d.read;
    pos=0;
    if(reg==0x75)b[0]=0x68;
    else if(reg==0x3a)b[0]=count>=1024?16:0;
    else if(reg==0x72){b[0]=count>>8;b[1]=count;}
    else if(reg==0x74){
      if(count<n)return 0;
      for(unsigned i=0;i<n;++i)b[i]=uint8_t(d.read++ + bus*2+id);
    } else b[0]=d.regs[reg];
    return n;
  }
  uint8_t read(){return b[pos++];}
} Wire,Wire1;
struct Usb {
  const char *cmd;
  void begin(int){}
  bool available(){return *cmd;}
  char read(){return *cmd++;}
  void println(const char *s){puts(s);}
  template<class... Args> void printf(const char *fmt,Args... args){::printf(fmt,args...);}
  void write(const uint8_t *b,size_t len){fwrite(b,1,len,stdout);}
} Serial;
