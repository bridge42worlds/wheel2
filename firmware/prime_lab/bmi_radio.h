#pragma once
// Dedicated transport task. FIFO acquisition never waits for a peer.
static QueueHandle_t mailbox;
// One producer (group's Wi-Fi callback), one consumer (radioTask).
// Fixed storage lives with RadioBuffers in PSRAM. Never wait or allocate in RX.
struct NowInbox {
  struct Frame {wheel::Packet packet;unsigned bytes;uint32_t at;};
  static constexpr unsigned depth=9;
  Frame frames[depth];
  unsigned readAt=0,writeAt=0,drops=0;
  uint32_t revision=0;
  bool solo=false;
  void selectMode(const wheel::Batch& b){
    __atomic_store_n(&solo,wheel::individual(b.mode),__ATOMIC_RELAXED);
    __atomic_store_n(&revision,wheel::usesNow(b.mode)?b.rev:0u,__ATOMIC_RELEASE);
  }
  void push(const uint8_t* data,unsigned len,uint32_t rev){
    if(!rev || rev!=__atomic_load_n(&revision,__ATOMIC_ACQUIRE))return;
    if(__atomic_load_n(&solo,__ATOMIC_RELAXED)){
      uint16_t kind;
      memcpy(&kind,data+16,2);
      if(kind!=wheel::START || len!=wheel::header)return;
    }
    unsigned pos=__atomic_load_n(&writeAt,__ATOMIC_RELAXED), next=(pos+1)%depth;
    if(next==__atomic_load_n(&readAt,__ATOMIC_ACQUIRE)){
      __atomic_fetch_add(&drops,1u,__ATOMIC_RELAXED);
      return;
    }
    Frame& f=frames[pos];
    f.at=millis();f.bytes=len;
    memcpy(&f.packet,data,len);
    __atomic_store_n(&writeAt,next,__ATOMIC_RELEASE);
  }
  template<class R> void drain(R& r){
    for(unsigned j=0;j<depth-1;j++){
      unsigned pos=__atomic_load_n(&readAt,__ATOMIC_RELAXED);
      if(pos==__atomic_load_n(&writeAt,__ATOMIC_ACQUIRE))return;
      auto& f=frames[pos];
      if(r.viaNow())r.input(f.packet,f.bytes,f.at);
      __atomic_store_n(&readAt,(pos+1)%depth,__ATOMIC_RELEASE);
    }
  }
};
static NowInbox* inbox;
bool onWheelFrame(const uint8_t* data,int len){
  if(!data || len<int(wheel::header) || len>int(wheel::header+2*wheel::nowChunk))return false;
  uint32_t words[2];
  memcpy(words,data,sizeof words);
  if(words[0]!=wheel::magic)return false;
  auto* queue=__atomic_load_n(&inbox,__ATOMIC_ACQUIRE);
  if(queue)queue->push(data,unsigned(len),words[1]);
  return true;
}
static bool nowReady(){
  return __atomic_load_n(&inbox,__ATOMIC_ACQUIRE) && group::wheelReady();
}
struct RadioBuffers {
  wheel::Radio state;
  wheel::Packet pkt;
  wheel::Batch tx,rx;
  NowInbox queue;
#ifdef BMI_CAL_AIR
  wheel::PulseCapture collector;
  wheel::PulseRadio pulse;
  wheel::PulseLog history[wheel::pulseLimit];
  unsigned traceRev=0,traceCount=0;
#endif
};
static RadioBuffers* buffers;
static unsigned requestedSlot=6;
static wheel::Mode requestedMode=wheel::Mode::U1,activeMode=wheel::Mode::U1;
static bool parseMode(const char* suffix,wheel::Mode& mode){
  if(!*suffix){mode=wheel::Mode::U1;return true;}
  if(*suffix!=' ')return false;
  for(auto m:{wheel::Mode::U1,wheel::Mode::U2,wheel::Mode::N1,wheel::Mode::N2}){
    if(!strcmp(suffix+1,wheel::name(m))){
      if(wheel::usesNow(m)&&!nowReady())return false;
      mode=m;
      return true;
    }
  }
  return false;
}
// ESP-NOW never falls back to UDP. Only the wheel's socket is closed on a
// mode change. Station control, telemetry and the ordinary group stay live.
struct WheelLink {
  WiFiUDP udp;
  bool bound=false;
  uint32_t retry=0;
  void receive(wheel::Radio& r,wheel::Packet& pkt,NowInbox& q){
    q.drain(r);
    if(!r.rev || r.viaNow()){
      if(bound){udp.stop();bound=false;}
      retry=0;
      return;
    }
    if(!bound && (!retry||int32_t(millis()-retry)>=0)){
      bound=udp.begin(39724);
      retry=millis()+500;
    }
    if(!bound)return;
    for(int j=0;j<8;j++){
      int size=udp.parsePacket();
      if(!size)break;
      if(size>int(wheel::header+2*wheel::chunk)){udp.clear();continue;}
      int n=udp.read((uint8_t*)&pkt,sizeof pkt);
      if(n==size)r.input(pkt,n,millis());
      else udp.clear();
    }
  }
  bool transmit(const wheel::Radio& r,const wheel::Packet& pkt){
    const auto* data=(const uint8_t*)&pkt;
    if(r.viaNow())return group::wheelSend(data,pkt.size());
    return bound && udp.beginPacket(IPAddress(255,255,255,255),39724)
      &&udp.write(data,pkt.size())==pkt.size()&&udp.endPacket();
  }
};
struct Metrics {unsigned rev,rounds,formed,sent,failed,late,peak,errors,confirmed,total,hash;bool assembled;};
static Metrics stats;
struct Timing {unsigned form,ready,air,missing,late,repairs,requests,asks,retries,missingSlots,startGaps;uint32_t heard[8],sent[8];};
static Timing radioTiming;
static void radioTask(void*){
  auto& r=buffers->state;
  auto& pkt=buffers->pkt;
  auto& b=buffers->rx;
#ifdef BMI_SIM
  bool pending=false;
  uint32_t due=0;
#endif
  WheelLink link;
#ifdef BMI_CAL_AIR
  auto& pr=buffers->pulse;
  bool burst=false;
  int64_t epochLocal=0;
  uint32_t generation=0,dropBase=0;
#endif
  __atomic_store_n(&inbox,&buffers->queue,__ATOMIC_RELEASE);
  for(;;){
#ifdef BMI_CAL_AIR
    // A pending list never preempts an active burst. A reset always does.
    bool queued=pr.busy && xQueuePeek(mailbox,&b,0);
    if(queued&&b.rev)pr.successor(b);
    if((!pr.busy || (queued&&!b.rev)) && xQueueReceive(mailbox,&b,0)){
      burst=b.rev&&b.pulse.span;
      if(burst){
        if(pr.rev!=b.rev){
          portENTER_CRITICAL(&bwLock);
          buffers->traceRev=b.rev;buffers->traceCount=0;
          portEXIT_CRITICAL(&bwLock);
        }
        pr.feed(b);
        generation=group::pulseBegin();
        dropBase=__atomic_load_n(&buffers->queue.drops,__ATOMIC_RELAXED);
        int64_t off=0;
        vl::calClock(off);
        epochLocal=b.epoch-off;
        buffers->queue.selectMode(b);
      }else{
        pr.busy=false;pr.rev=0;
#else
    if(xQueueReceive(mailbox,&b,0)){
#endif
      if(b.rev!=r.rev){
        memset(&r,0,sizeof r);
      }
      r.feed(b);
      buffers->queue.selectMode(b);
#ifdef BMI_SIM
      // Bench cells know their turn index. Wait for the last cell to finish.
      pending=b.rev && b.turn>1;
      due=b.at+((5-b.slot)*b.period+3000)/6000+15;
#endif
#ifdef BMI_CAL_AIR
      }
#endif
    }
#ifdef BMI_CAL_AIR
    if(burst){
      if(pr.busy){
        int64_t off=0;
        if(vl::calClock(off)==pr.group && !pr.base)epochLocal=pr.epoch-off;
        unsigned ms=unsigned(max(int64_t(0),esp_timer_get_time()-epochLocal)/1000);
        pr.now=ms;
        buffers->queue.drain(pr);
        if(pr.poll(ms,pkt)){
          auto tag=pulse_tx::tag(generation,pkt.kind,pr.txPass(pkt));
          pr.result(pkt,group::pulseSend((const uint8_t*)&pkt,pkt.size(),tag));
        }
        if(!pr.busy){
          auto result=group::pulseResult(pr.parts(pr.total));
          result.fail[pulse_tx::QUEUE]=pr.log.tx.fail[pulse_tx::QUEUE];
          uint32_t known=result.ok;
          for(auto mask:result.fail)known|=mask;
          result.fail[pulse_tx::UNKNOWN]|=pr.log.passes[pr.slot]&~known;
          pr.log.tx=result;
          pr.log.inbox=__atomic_load_n(&buffers->queue.drops,__ATOMIC_RELAXED)-dropBase;
          portENTER_CRITICAL(&bwLock);
          if(pr.seq<=wheel::pulseLimit){
            // A full mailbox may skip a sequence. Never export a stale
            // history entry from a previous run for the missing batch.
            while(buffers->traceCount+1<pr.seq)
              buffers->history[buffers->traceCount++]={0,0,0,0,0,32};
            buffers->history[pr.seq-1]=pr.log;
            buffers->traceCount=pr.seq;
          }
          radioTiming.missing=pr.missing;
          stats={pr.rev,pr.seq,pr.formed,pr.sent,pr.failed,0,0,pr.errors,pr.confirmed,pr.total,pr.hash,pr.ready!=0};
          portEXIT_CRITICAL(&bwLock);
        }
      }
      delay(1);continue;
    }
#endif
#ifdef BMI_SIM
    if(pending && int32_t(millis()-due)>=0){
      r.begin(b.turn-1,due);pending=false;
    }
#endif
    link.receive(r,pkt,buffers->queue);
    if(r.poll(millis(),pkt)){
      r.result(pkt,link.transmit(r,pkt));
    }
    r.timing(millis());
    portENTER_CRITICAL(&bwLock);
    radioTiming.form=r.rxForm;radioTiming.ready=r.rxReady;radioTiming.air=r.rxAir;
    radioTiming.missing=r.missing;radioTiming.late=r.rxLate;
    radioTiming.repairs=r.repairs;radioTiming.requests=r.requests;
    radioTiming.asks=r.localAsks;radioTiming.retries=r.localRetries;
    radioTiming.missingSlots=r.missingSlots;
    radioTiming.startGaps=r.startGaps;
    memcpy(radioTiming.heard,r.heardBits,sizeof r.heardBits);
    memcpy(radioTiming.sent,r.sentBits,sizeof r.sentBits);
    stats={r.rev,r.rounds,r.formed,r.sent,r.failed,r.late,r.peak,r.errors,r.confirmed,r.total,r.hash,r.assembled()};
    portEXIT_CRITICAL(&bwLock);
    delay(1);
  }
}
