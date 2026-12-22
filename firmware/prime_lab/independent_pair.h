// One invocation per I2C controller. Sensor indices stay in physical bus order.
// All scratch data are private to the calling task. Drain frozen tails after join.
#pragma once
static void independentPair(BenchSensor* m,SimWindow* w,unsigned bus,uint32_t due,
                            uint32_t period,unsigned angle) {
  const unsigned width=(period*angle+180)/360;
  const unsigned bytes[]={306,330,354,378,408};
  const unsigned len=period==827264?414:bytes[angle-14];
  uint8_t data[414];
  for(unsigned slot=0;slot<2;slot++){
    const unsigned i=2*bus+slot, position=bus+2*slot;
    auto& x=m[i];
    auto& y=w[i];
    const uint32_t t=due+(period*position+12)/24;
    untilSlot(t);
    if(!x.writeReg(0x23,8)) ++y.err;
    y.start=micros();
    y.late=y.start-t;
    untilSlot(y.start+900);
    if(!x.readReg(0x72,data,2) || data[0]*256+data[1]<18) ++y.err;
    for(int k=0;k<4 && !y.err;k++){
      uint32_t start=micros();
      if(int32_t(t+width-start)<int32_t(len*225/10+68) || !x.readReg(0x74,data,len)){
        ++y.err;break;
      }
      uint32_t dt=micros()-start;
      if(dt>y.gap) y.gap=dt;
      ++y.reads;
      for(unsigned j=0;j<len;j+=6)captureWord(y,data+j);
    }
    untilSlot(t+width);
    if(!x.writeReg(0x23,0)) ++y.err;
    y.width=micros()-y.start;
  }
}
