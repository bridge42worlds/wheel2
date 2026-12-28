#pragma once
#include <stdint.h>

// Both the profile and the wheel use the same ±8 g configuration. Leave all
// axes running for the clock, but arm no FIFO source until a window opens.
namespace mdual {
template<class IO> unsigned configureStatus(IO& io,unsigned ch){
  uint8_t id;
  if(!io.read(ch,0x75,&id,1))return 1;
  if(id!=0x70)return 2;
  if(!io.write(ch,0x6b,0x80))return 3;
  io.waitUntil(io.now()+120000u);
  if(!io.write(ch,0x6b,1))return 4;
  io.waitUntil(io.now()+40000u);
  if(!io.read(ch,0x75,&id,1)||id!=0x70)return 5;
  static constexpr uint8_t settings[][2]={
    {0x6c,0}, {0x23,0}, {0x6a,0},       // axes awake, sources and FIFO off
    {0x1a,0}, {0x1b,0}, {0x19,0},       // 8 kHz FIFO clock, no divider
#ifdef BMI_CAL_AIR
    {0x1c,0}, {0x1d,8}, // ±2 g for signed window capture
#else
    {0x1c,0x10}, {0x1d,8},
#endif              // 4096 LSB/g, ACCEL_FCHOICE_B
    {0x37,0}, {0x38,0x10},              // clear overflow by INT_STATUS read
  };
  uint8_t actual;
  for(const auto& r:settings)
    if(!io.write(ch,r[0],r[1])||!io.read(ch,r[0],&actual,1)||actual!=r[1])return 6;
  if(!io.write(ch,0x6a,4))return 7;
  io.waitUntil(io.now()+2000u);
  if(!io.read(ch,0x3a,&actual,1)||!io.write(ch,0x6a,0x40)
      ||!io.read(ch,0x6a,&actual,1)||actual!=0x40)return 8;
  uint8_t size[2];
  return io.read(ch,0x72,size,2)&&!size[0]&&!size[1]?0:9;
}
template<class IO> bool configure(IO& io,unsigned ch){
  return configureStatus(io,ch)==0;
}
// Preserve all bits of the signed codes. Frames on the server and in the
// phase tracker are little endian, while MPU output registers are big endian.
template<class IO> bool readXYZ(IO& io,unsigned ch,uint8_t* le){
  uint8_t be[6];
  if(!io.read(ch,0x3b,be,6))return false;
  for(unsigned k=0;k<6;k++)le[k]=be[k^1];
  return true;
}
} // namespace mdual
