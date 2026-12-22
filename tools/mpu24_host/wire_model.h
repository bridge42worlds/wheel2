#pragma once
// Offline 400 kHz wire model for the actual net12 gate scheduler.
// Units internally are half microseconds. No real hardware or radio.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <algorithm>
using std::abs;
static int64_t now;
static int overhead;
static uint32_t micros(){return uint32_t(now/2);}
static uint32_t untilSlot(uint32_t t){
  now+=2LL*std::max(0,int32_t(t-micros()));return micros();
}
struct SimWindow {uint32_t n,start,width,gap,err,reads,late;};
static void captureWord(SimWindow& w,const uint8_t*){++w.n;}
struct BenchSensor {
  int64_t next;
  int bytes,peak,phase;
  bool active,overflow,under;
  void update(){
    while(active && next<=now){
      bytes+=6;next+=250;
      peak=std::max(peak,bytes);
      if(bytes>512)overflow=true;
    }
  }
  bool writeReg(int reg,int val){
    now+=135+2*overhead;update();
    active=val;
    if(active) next=now+phase+1;
    return reg==0x23;
  }
  bool readReg(int reg,uint8_t* data,int count){
    now+=135+2*overhead;update();
    if(reg==0x72){data[0]=bytes>>8;data[1]=bytes&255;now+=90;update();return true;}
    for(int i=0;i<count;i++){
      now+=45;update();
      if(!bytes){under=true;return false;}
      --bytes;
    }
    return true;
  }
};
