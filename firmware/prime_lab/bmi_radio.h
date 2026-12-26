#pragma once
// Separate UDP task; FIFO acquisition never waits for a peer.
static QueueHandle_t mailbox;
struct RadioBuffers {
  wheel::Radio state;
  wheel::Packet pkt;
  wheel::Batch tx,rx;
};
static RadioBuffers* buffers;
static unsigned requestedSlot=6;
struct Metrics {unsigned rev,rounds,formed,sent,failed,late,peak,errors,confirmed,total,hash;};
static Metrics stats;
#ifdef BMI_SIM
struct Timing {unsigned form,ready,air,missing,late,repairs,requests,asks,retries,missingSlots;uint32_t heard[8],sent[8];};
static Timing radioTiming;
#endif
static void radioTask(void*){
  auto& r=buffers->state;
  auto& pkt=buffers->pkt;
  auto& b=buffers->rx;
#ifdef BMI_SIM
  bool pending=false;
  uint32_t due=0;
#endif
  WiFiUDP link;
  while(!link.begin(39724))delay(500);
  for(;;){
    if(xQueueReceive(mailbox,&b,0)){
      if(b.rev!=r.rev){
        memset(&r,0,sizeof r);
      }
      r.feed(b);
#ifdef BMI_SIM
      // Bench cells know their turn index. Wait for the last cell to finish.
      pending=b.rev && b.turn>1;
      due=b.at+((5-b.slot)*b.period+3000)/6000+15;
#endif
    }
#ifdef BMI_SIM
    if(pending && int32_t(millis()-due)>=0){
      r.begin(b.turn-1,due);pending=false;
    }
#endif
    for(int j=0;j<8;j++){
      int size=link.parsePacket();
      if(!size)break;
      int n=link.read((uint8_t*)&pkt,sizeof pkt);
      if(n==size)r.input(pkt,n,millis());
      else link.clear();
    }
    if(r.poll(millis(),pkt)){
      bool ok=link.beginPacket(IPAddress(255,255,255,255),39724)
        &&link.write((const uint8_t*)&pkt,pkt.size())==pkt.size()&&link.endPacket();
      r.result(pkt,ok);
    }
#ifdef BMI_SIM
    r.timing(millis());
#endif
    portENTER_CRITICAL(&bwLock);
#ifdef BMI_SIM
    radioTiming.form=r.rxForm;radioTiming.ready=r.rxReady;radioTiming.air=r.rxAir;
    radioTiming.missing=r.missing;radioTiming.late=r.rxLate;
    radioTiming.repairs=r.repairs;radioTiming.requests=r.requests;
    radioTiming.asks=r.localAsks;radioTiming.retries=r.localRetries;
    radioTiming.missingSlots=r.missingSlots;
    memcpy(radioTiming.heard,r.heardBits,sizeof r.heardBits);
    memcpy(radioTiming.sent,r.sentBits,sizeof r.sentBits);
#endif
    stats={r.rev,r.rounds,r.formed,r.sent,r.failed,r.late,r.peak,r.errors,r.confirmed,r.total,r.hash};
    portEXIT_CRITICAL(&bwLock);
    delay(1);
  }
}
