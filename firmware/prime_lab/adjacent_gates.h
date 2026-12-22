// Four adjacent gates. Both I2C buses are serviced by a single FIFO task.
// The next FIFO can accumulate while its predecessor is still being read.
#pragma once
struct GateAudit {
  int32_t minOverlap=INT32_MAX, maxOverlap=INT32_MIN;
  uint32_t extraGap=0, offCount=0;
};
static void adjacentGates(BenchSensor* sensors, SimWindow* windows, uint32_t due,
                          unsigned angle, uint32_t period, GateAudit& audit, unsigned variant=2) {
  const uint32_t width=(period*angle+180)/360;
  // At 17 degrees leave a short read for the 4.50 ms shared interval.
  // 3*402+162 bytes per gate, then drain the stopped FIFO in the quiet gap.
  // 18 deg at 74 rpm: read 1458 bytes per module before stopping.
  // Use each 6.76 ms overlap for 252 bytes split between outgoing
  // and incoming sensors. Bench variants 0/1 reproduce comparison runs.
  const bool wide=angle==18 && variant;
  const unsigned tail=wide?282:angle>=17?162:0;
  const unsigned block=wide?390:angle==14?384:angle==16?432:angle>=17?402:414;
  const bool piped=wide && variant==2;
  // Second calibrated point: 827264 us, 1494 bytes per sensor, 258 shared.
  // These two schedules are for fixed bench periods only.
  const bool slow=period==827264;
  const unsigned blocks[]={slow?474u:456u,slow?384u:378u,slow?384u:378u,slow?492u:480u};
  const unsigned tails[]={slow?72u:90u,slow?156u:162u,slow?240u:234u};
  const unsigned leads[]={slow?186u:162u,slow?102u:90u,18};
  static uint8_t data[492];
  auto burst=[&](int i,unsigned size) {
    auto& w=windows[i];
    const uint32_t start=micros();
    if(!sensors[i].readReg(0x74,data,size)){++w.err;return;}
    const uint32_t elapsed=micros()-start;
    if(elapsed>w.gap) w.gap=elapsed;
    ++w.reads;
    for(unsigned k=0;k<size;k+=6) captureWord(w,data+k);
  };
  auto target=[&](int i){return due+(period*i+12)/24;};
  auto closeGate=[&](int i){
    auto& w=windows[i];
    untilSlot(target(i)+width);
    if(!sensors[i].writeReg(0x23,0)) ++w.err;
    w.width=micros()-w.start;
    if(w.late>500 || abs(int32_t(w.width)-int32_t(width))>500) ++w.err;
  };
  for(int i=0;i<4;++i){
    auto& w=windows[i];
    const uint32_t t=target(i);
    untilSlot(t);
    if(!sensors[i].writeReg(0x23,8)) ++w.err;
    w.start=micros();
    w.late=w.start-t;
    if(i && angle>=15){
      if(piped){
        burst(i-1,tails[i-1]);
        burst(i,leads[i-1]);
      } else if(tail) burst(i-1,tail);
      closeGate(i-1);
    }
    if(i){
      auto& prev=windows[i-1];
      const int32_t overlap=int32_t(prev.start+prev.width-w.start);
      if(overlap<audit.minOverlap) audit.minOverlap=overlap;
      if(overlap>audit.maxOverlap) audit.maxOverlap=overlap;
      if(angle>=15 && overlap<0) ++audit.extraGap;
    }
    if(!wide || !i){
      untilSlot(w.start+900);
      if(!sensors[i].readReg(0x72,data,2) || data[0]*256+data[1]<18) ++w.err;
    }
    for(int k=0;k<3 && !w.err;k++) burst(i,piped?blocks[i]:block);
    if(angle<15 || i==3){
      if(tail && !piped) burst(i,tail);
      closeGate(i);
    }
  }
}
