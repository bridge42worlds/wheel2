// One invocation per I2C controller. Sensor indices stay in physical bus order.
// All scratch data are private to the calling task. Drain frozen tails after join.
#pragma once
#ifdef MPU_TUNE18
// Bench only. Each bus has exactly one owner. Wire remains responsible for
// configuration and bulk reads. Poll a three-byte transaction for FIFO edges
// to avoid including task wake-up latency in the measured gate width.
static bool gate18(unsigned bus,uint8_t addr,uint8_t value,uint32_t due,uint32_t& edge){
  auto hw=I2C_LL_GET_HW(bus);
  const uint8_t bytes[]={uint8_t(addr<<1),0x23,value};
  untilSlot(due-25);
  if(i2c_ll_is_bus_busy(hw)){edge=micros();return false;}
  const uint32_t enabled=hw->int_ena.val;
  hw->int_ena.val=0;
  i2c_ll_txfifo_rst(hw);
  i2c_ll_hw_cmd_t cmd{};
  cmd.op_code=I2C_LL_CMD_RESTART;
  i2c_ll_master_write_cmd_reg(hw,cmd,0);
  cmd.op_code=I2C_LL_CMD_WRITE; cmd.byte_num=3; cmd.ack_en=1;
  i2c_ll_master_write_cmd_reg(hw,cmd,1);
  cmd.val=0;cmd.op_code=I2C_LL_CMD_STOP;
  i2c_ll_master_write_cmd_reg(hw,cmd,2);
  i2c_ll_write_txfifo(hw,bytes,3);
  i2c_ll_clear_intr_mask(hw,0xffffffff);
  i2c_ll_update(hw);
  while(int32_t(due-micros())>0){}
  uint32_t start=micros();
  i2c_ll_start_trans(hw);
  constexpr uint32_t errors=I2C_NACK_INT_RAW_M|I2C_TIME_OUT_INT_RAW_M|I2C_ARBITRATION_LOST_INT_RAW_M;
  uint32_t flags;
  do {flags=hw->int_raw.val;}while(!(flags&(errors|I2C_TRANS_COMPLETE_INT_RAW_M)) && micros()-start<300);
  edge=micros();
  i2c_ll_clear_intr_mask(hw,0xffffffff);
  hw->int_ena.val=enabled;
  return (flags&I2C_TRANS_COMPLETE_INT_RAW_M) && !(flags&errors);
}
#endif
static void independentPair(BenchSensor* m,SimWindow* w,unsigned bus,uint32_t due,
                            uint32_t period,unsigned angle) {
  const unsigned width=(period*angle+180)/360;
#ifndef MPU_TUNE18
  const unsigned bytes[]={306,330,354,378,408};
  const unsigned len=period==827264?414:bytes[angle-14];
#endif
  uint8_t data[414];
  for(unsigned slot=0;slot<2;slot++){
    const unsigned i=2*bus+slot, position=bus+2*slot;
    auto& x=m[i];
    auto& y=w[i];
    const uint32_t t=due+(period*position+12)/24;
#ifdef MPU_TUNE18
    if(!gate18(bus,x.addr,8,t,y.start)) ++y.err;
#else
    untilSlot(t);
    if(!x.writeReg(0x23,8)) ++y.err;
    y.start=micros();
#endif
    y.late=y.start-t;
#ifdef MPU_TUNE18
    untilSlot(y.start+550);
#else
    untilSlot(y.start+900);
#endif
    if(!x.readReg(0x72,data,2) || data[0]*256+data[1]<18) ++y.err;
    for(int k=0;k<4 && !y.err;k++){
#ifdef MPU_TUNE18
      // Keep a drain margin at the closing edge. 1512/1554 bytes total.
      const unsigned len=k<3?408:(period==827264?330:288);
#endif
      uint32_t start=micros();
      if(int32_t(t+width-start)<int32_t(len*225/10+68) || !x.readReg(0x74,data,len)){
        ++y.err;break;
      }
      uint32_t dt=micros()-start;
      if(dt>y.gap) y.gap=dt;
      ++y.reads;
      for(unsigned j=0;j<len;j+=6)captureWord(y,data+j);
    }
#ifdef MPU_TUNE18
    // Fixed before capture. The faster B0 clock needs the opposite phase.
    const unsigned gate=(period==827264?41375u:40500u)-20u+(i==2?42u:0u);
    uint32_t stop;
    if(!gate18(bus,x.addr,0,t+gate,stop)) {++y.err;x.writeReg(0x23,0);}
    y.width=stop-y.start;
#else
    untilSlot(t+width);
    if(!x.writeReg(0x23,0)) ++y.err;
    y.width=micros()-y.start;
#endif
  }
}
