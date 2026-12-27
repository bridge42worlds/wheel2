#pragma once
// One caller per 400 kHz I2C bus. Hardware channels are A68,B68,A69,B69.
// FIFO_EN gates the original 8 kHz stream, including repeated 4 kHz samples.
// The two sensors on each bus pass the top two positions apart. Use their
// individual predicted entries, never a hard-coded angular pitch.
#include <stdint.h>

namespace mdual {
constexpr unsigned capacity = 448;
enum CaptureFault : unsigned {
  BadPlan=1, BusFailure, GateTiming, ShortLead, Overflow, TailFormat,
  CapacityExceeded, FrameCount
};

struct Window {
  uint8_t data[capacity * 6];  // little-endian, same format as the BMI160 ring
  uint32_t start, elapsed;
  unsigned frames, peak, reads, fault;
  void clear(){start=elapsed=frames=peak=reads=fault=0;}
  bool fail(unsigned why){frames=0;fault=why;return false;}
};

namespace fifo {
template<class IO>
bool prepare(IO& io,unsigned ch,Window& w){
  uint8_t status,count[2];
  if(!io.write(ch,0x23,0) || !io.write(ch,0x6a,4) ||
     !io.read(ch,0x3a,&status,1) || !io.write(ch,0x6a,0x40) ||
     !io.read(ch,0x72,count,2))return w.fail(BusFailure);
  return (!count[0] && !count[1]) || w.fail(TailFormat);
}

template<class IO>
bool drain(IO& io,unsigned ch,Window& w,unsigned bytes){
  if(bytes>sizeof(w.data)-6*w.frames)return w.fail(CapacityExceeded);
  if(!io.read(ch,0x74,w.data+6*w.frames,bytes))return w.fail(BusFailure);
  w.frames+=bytes/6;
  ++w.reads;
  return true;
}

template<class IO>
bool gate(IO& io,unsigned ch,uint32_t due,uint32_t width,Window& w){
  const uint32_t end=due+width;
  io.waitUntil(due);
  if(!io.write(ch,0x23,8))return w.fail(BusFailure);
  w.start=io.now();
  if(w.start-due>500)return w.fail(GateTiming);

  // Six bytes every 125 us is faster than the bus (9 clocks per byte).
  // After confirming a lead, we can read a full burst while the FIFO fills.
  // No status polling in the hot loop: it costs extra time on the same bus.
  uint8_t count[2],status;
  io.waitUntil(w.start+650);
  if(!io.read(ch,0x72,count,2))return w.fail(BusFailure);
  unsigned lead=256u*count[0]+count[1];
  if(lead<18)return w.fail(ShortLead);
  if(lead>=512)return w.fail(Overflow);
  w.peak=lead;
  for(;;){
    // One frame takes 135 us. Keep 900 us for register addressing,
    // peripheral overhead and the scheduler before the closing edge.
    int32_t available=int32_t(end-io.now())-900;
    if(available<135)break;
    unsigned frames=unsigned(available)/135;
    if(frames>68)frames=68;  // 408 bytes, as on the parallel bench
    if(!drain(io,ch,w,6*frames))return false;
  }
  io.waitUntil(end);
  if(!io.write(ch,0x23,0))return w.fail(BusFailure);
  uint32_t stop=io.now();
  w.elapsed=stop-w.start;
  if(stop-end>500 || w.elapsed+500<width || w.elapsed>width+500)
    return w.fail(GateTiming);

  // Read overflow before trusting the frozen tail. A failed turn is
  // rejected by the producer, never padded, resampled or re-numbered.
  if(!io.read(ch,0x3a,&status,1) || !io.read(ch,0x72,count,2))
    return w.fail(BusFailure);
  unsigned bytes=256u*count[0]+count[1];
  if(bytes>w.peak)w.peak=bytes;
  if((status&0x10) || bytes>=512)return w.fail(Overflow);
  if(bytes%6)return w.fail(TailFormat);
  if(bytes && !drain(io,ch,w,bytes))return false;
  if(!io.read(ch,0x72,count,2))return w.fail(BusFailure);
  if(count[0] || count[1])return w.fail(TailFormat);

  // A free-running sensor clock need not match the ESP32 oscillator.
  // Allow +/- 2% and endpoint quantisation. Check all transport errors
  // separately. Repeated XYZ triples are not evidence of a missed frame.
  const unsigned low=w.elapsed*98u/12500u;
  const unsigned high=(w.elapsed*102u+12499u)/12500u;
  if(w.frames<low || w.frames>high)return w.fail(FrameCount);
  for(unsigned j=0;j<6*w.frames;j+=2){
    uint8_t highByte=w.data[j];
    w.data[j]=w.data[j+1];
    w.data[j+1]=highByte;
  }
  return true;
}
} // namespace fifo

template<class IO>
bool pair(IO& io,unsigned ch1,unsigned ch2,uint32_t entry1,uint32_t entry2,
          uint32_t width,Window& a,Window& b){
  a.clear();b.clear();
  if(ch1>=4 || ch2!=(ch1^2u) || !width || width>capacity*125u ||
      int32_t(entry2-entry1)<int32_t(width))return a.fail(BadPlan);
  if(fifo::prepare(io,ch1,a) && fifo::prepare(io,ch2,b) &&
      fifo::gate(io,ch1,entry1,width,a) && fifo::gate(io,ch2,entry2,width,b))return true;
  // A short read or lost ACK may leave a FIFO producing data. Best effort
  // stop on both channels even if the original failure was a bus fault.
  io.write(ch1,0x23,0);
  io.write(ch2,0x23,0);
  return false;
}
} // namespace mdual
