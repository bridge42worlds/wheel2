// Replay clock edges, ACKs and signed MLX90393 conversions without a board.
#include <cassert>
#include <cmath>
#include <cstdio>
#include "../../firmware/prime_lab/rim_mlx.h"

static unsigned us, cycles, published, pulse, byte, command, address;
static bool scl=true, sda=true, active, reading, stuck, present;
static rimMlx::Reading last;
uint32_t millis(){return us/1000;}
uint32_t micros(){return us++;}
void delayMicroseconds(unsigned v){us+=v;}
void delay(unsigned v){
  us+=v*1000;
  if(v<100) return;
  assert(v>4800 && v<=5000);
  ++cycles;
  if(cycles==1){assert(!published); present=true;}
  if(cycles==2){assert(published==1); present=false;}
  if(cycles==3){assert(published==1); present=true;}
  if(cycles==4) throw 1;
}
void xQueueOverwrite(QueueHandle_t,void* r){
  last=*static_cast<rimMlx::Reading*>(r);
  ++published;
}
void digitalWrite(int pin,int level){
  if(pin==D3){
    if(scl && level!=sda){
      active=!level;
      pulse=byte=0;
      reading=false;
    }
    sda=level;
    return;
  }
  assert(pin==D10);
  if(!scl && level && active){
    ++pulse;
    if(pulse%9) byte=(byte<<1)|sda;
    else {
      if(pulse==9){ address=byte>>1; reading=byte&1; }
      else if(pulse==18 && !reading) command=byte;
      byte=0;
    }
  }
  scl=level;
}
int digitalRead(int pin){
  if(pin==D10) return scl && !stuck;
  if(!active) return sda;
  if(pulse%9==0 && (pulse==9 || !reading)) return !(present && address==0x0c);
  if(reading && pulse>9 && pulse%9){
    const unsigned char xyz[]={0,0xb4,0xa4,0xff,0x9c,0,200,0x80,0};
    const unsigned index=pulse/9-1;
    assert(index<sizeof(xyz));
    return command==0x4f ? (xyz[index]>>(8-pulse%9))&1 : 0;
  }
  return sda;
}
int main(){
  stuck=true;
  assert(!rimMlx::transfer(12,nullptr,0,nullptr,0) && us<2000);
  stuck=false;
  try {rimMlx::worker(nullptr);} catch(int) {}
  assert(cycles==4 && published==2 && last.address==12);
  assert(last.sample.raw[0]==-100 && last.sample.raw[1]==200 && last.sample.raw[2]==-32768);
  assert(std::abs(last.sample.b[0]+15)<0.001 && last.sample.gain==7);
  assert(!active && scl && sda);
  puts("MLX: clock timeout, absence, detection, signed XYZ, disconnect and recovery OK");
}
