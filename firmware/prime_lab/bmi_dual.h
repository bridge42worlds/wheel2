#pragma once
// Included inside p3::bmi25. Capture owns the buses (core 1). The second
// task (core 0) owns the barrier, the read cursor and the result list.
struct DualRx { uint32_t at; bd::Beacon packet; };
static_assert(sizeof(bd::Beacon)+4<=250, "BDS2 control frame size");
static_assert(sizeof(bd::TableFrame)<=1470 && offsetof(bd::TableFrame,slot)==20 &&
              offsetof(bd::TableFrame,session)==4, "BDT2 wire format");
// SPSC inbox in PSRAM. The Wi-Fi callback copies only the received bytes.
// Allocate neither 32 full-size frames in internal RAM nor a frame on its stack.
struct DualRadio {
  struct Entry { bd::TableFrame packet; uint32_t at, len; };
  Entry rx[32];
  bd::Volley volley;
  bd::TableFrame tx;
  uint32_t head=0,tail=0;
  bool push(const uint8_t* data,unsigned len,uint32_t at){
    auto w=__atomic_load_n(&head,__ATOMIC_RELAXED);
    if(w-__atomic_load_n(&tail,__ATOMIC_ACQUIRE)>=32)return false;
    auto& x=rx[w%32];
    memcpy(&x.packet,data,len);x.len=len;x.at=at;
    __atomic_store_n(&head,w+1,__ATOMIC_RELEASE);
    return true;
  }
  void drain(bd::Sync& sync){
    uint32_t r=__atomic_load_n(&tail,__ATOMIC_RELAXED);
    uint32_t end=__atomic_load_n(&head,__ATOMIC_ACQUIRE);
    while(r!=end){
      const auto& x=rx[r%32];
      volley.receive(sync,x.packet,x.len,x.at);
      __atomic_store_n(&tail,++r,__ATOMIC_RELEASE);
    }
  }
};
static DualRadio* dualRadio;
static QueueHandle_t dualRx;
static bd::Queue* rawQueue;
static uint32_t dualDrops, listenRun, listenWheel;
#ifdef MPU_DUAL
static uint32_t listenSlot;
static constexpr unsigned controlDepth=bd::mpuControlDepth;
#else
static constexpr unsigned controlDepth=32;
#endif
static DualConfig streaming;
struct DualStatus {
  uint32_t run, origin, group, first, last, started, duration, errorUs, spread, mask;
  uint32_t ready, consumed, peak, words, hits, rawHits, groups, txErrors, phase;
  uint32_t lastWords, lastHits, maxDuration, maxSpread, maxError, fault;
  uint32_t formed, total, checksum, reemitted, confirmed, tx, repairs, airStart, airSpread;
  uint32_t maxAirSpread, maxCycle;
  bool accepting, finished;
};
static DualStatus dualPublished;
static unsigned captureFault;
static bd::ClockHistory clockHistory;
static bd::DieReading clockDie;
static void clockTemperature(float temp,uint32_t at){
  bool valid=isfinite(temp) && temp>=-60 && temp<=150;
  bd::DieReading t{at,valid?int(lroundf(temp*10)):0,valid};
  portENTER_CRITICAL(&bwLock);
  clockDie=t;
  portEXIT_CRITICAL(&bwLock);
}
static void markClock(uint32_t run,bd::Mark kind,const bd::Sync& sync,uint32_t at,
                      bd::DieReading temp,uint32_t duration=0){
  portENTER_CRITICAL(&bwLock);
  clockHistory.record(run,kind,sync.group,at,duration,temp,sync.rawEcho);
  portEXIT_CRITICAL(&bwLock);
}

bool onWheelFrame(const uint8_t* data,int len){
  if(!data||len<4)return false;
  uint32_t rev=__atomic_load_n(&listenRun,__ATOMIC_ACQUIRE);
  if(!rev)return true;
  if(!memcmp(data,"BDT2",4)){
    if(len<40||len>int(sizeof(bd::TableFrame)))return false;
    uint32_t session;
    memcpy(&session,data+4,4);
    if(session==rev && data[20]/6==__atomic_load_n(&listenWheel,__ATOMIC_RELAXED)
        && !dualRadio->push(data,unsigned(len),micros()))
      __atomic_fetch_add(&dualDrops,1u,__ATOMIC_RELAXED);
    return true;
  }
  if(len!=4+int(sizeof(bd::Beacon)) || memcmp(data,"BDS2",4))return false;
  DualRx frame{};
  frame.at=micros();
  memcpy(&frame.packet,data+4,sizeof(frame.packet));
#ifdef MPU_DUAL
  // Sync::receive ignores all follower-to-follower traffic. Avoid filling
  // the receiver queue with it during the longer 8 kHz calculation.
  if(__atomic_load_n(&listenSlot,__ATOMIC_RELAXED)!=bd::leader &&
     frame.packet.slot!=bd::leader)return true;
#endif
  if(frame.packet.session==rev && xQueueSend(dualRx,&frame,0)!=pdTRUE)
    __atomic_fetch_add(&dualDrops,1u,__ATOMIC_RELAXED);
  return true;
}

static void dualTask(void*){
  static bd::Sync sync;
  auto& volley=dualRadio->volley;
  DualStatus d{};
  uint32_t nextBeacon=0,terminalAt=0,txBase=0,notQueued=0;
  uint32_t cutAt=0,cutGroup=0,previousTx=0,previousRepairs=0;
  bool terminal=false, silent=false;
  uint32_t nextClock=0,airMarked=0;
  for(;;){
    portENTER_CRITICAL(&bwLock);
    auto cfg=streaming;
    auto die=clockDie;
    unsigned failure=captureFault;
    bool stopped=requested.revision!=cfg.run;
    portEXIT_CRITICAL(&bwLock);
    if(stopped||!cfg.run){
      __atomic_store_n(&listenRun,0u,__ATOMIC_RELEASE);
      d={};
      portENTER_CRITICAL(&bwLock);
      dualPublished=d;
      portEXIT_CRITICAL(&bwLock);
      delay(5);
      continue;
    }
    if(cfg.run!=d.run){
      // The producer cannot push until the new origin has been published.
      d={};d.run=cfg.run;
      nextClock=micros();airMarked=0;
      portENTER_CRITICAL(&bwLock);
      clockHistory.run=cfg.run;clockHistory.seq=0;
      portEXIT_CRITICAL(&bwLock);
      rawQueue->reset();
      xQueueReset(dualRx);
      volley.group=0;cutGroup=previousTx=previousRepairs=0;
#ifdef MPU_DUAL
      __atomic_store_n(&listenSlot,cfg.slot,__ATOMIC_RELAXED);
#endif
      __atomic_store_n(&listenWheel,cfg.slot/6,__ATOMIC_RELAXED);
      __atomic_store_n(&dualDrops,0u,__ATOMIC_RELAXED);
      __atomic_store_n(&listenRun,cfg.run,__ATOMIC_RELEASE);
      txBase=group::wheelTxFailures();notQueued=0;
      terminalAt=0;terminal=silent=false;
      nextBeacon=micros()+cfg.slot*1200;
      sync.reset(cfg.run,cfg.slot,cfg.n,cfg.target,micros());
    }
    if(failure && !sync.fault)sync.fail(failure);
    DualRx rx;
    for(unsigned j=0;j<controlDepth && xQueueReceive(dualRx,&rx,0)==pdTRUE;j++)
      sync.receive(rx.packet,rx.at);
    dualRadio->drain(sync);
    sync.tick(micros(),rawQueue->ready());
    if(cutGroup!=sync.group){cutGroup=sync.group;cutAt=micros();}
    const uint32_t claimAt=micros();
    if(!sync.fault && sync.due(claimAt)){
      if(!rawQueue->compute(sync.first,sync.last))sync.fail(35);
      else{
        sync.complete(micros());
        markClock(cfg.run,bd::Compute,sync,claimAt,die,sync.duration);
        const auto& list=rawQueue->result;
        previousTx=d.tx;previousRepairs=d.repairs;
        volley.prepare(sync,cfg.run,cfg.slot,list,micros());
        d.words+=list.words;d.hits+=list.n;d.rawHits+=list.rawHits;
        d.lastWords=list.words;d.lastHits=list.n;
        d.first=list.first;d.last=list.last;d.group=sync.group;
        d.started=sync.started;d.duration=sync.duration;
        if(d.duration>d.maxDuration)d.maxDuration=d.duration;
        d.groups++;
      }
    }
    volley.poll(sync,micros());
    auto len=volley.next(sync,dualRadio->tx,micros());
    if(len){
      uint32_t queuedAt=micros();
      bool ok=group::wheelSend((const uint8_t*)&dualRadio->tx,len);
      volley.sent(ok,queuedAt);
      if(ok && dualRadio->tx.kind==bd::TableFrame::Air && !dualRadio->tx.part &&
         airMarked!=sync.group){
        markClock(cfg.run,bd::Reemit,sync,queuedAt,die);
        airMarked=sync.group;
      }
      if(!ok)notQueued++;
    }
    uint32_t now=micros();
    if(!terminal && int32_t(now-nextClock)>=0){
      markClock(cfg.run,bd::Periodic,sync,now,die);
      nextClock=now+1000000u;
    }
    if(volley.group){
      const auto& table=volley.table;
      d.tx=previousTx+table.tx;d.repairs=previousRepairs+table.repairs;
      if(table.assembled()){
        d.formed=volley.group;d.total=table.total;d.checksum=table.checksum;
      }
      if(table.aired())d.reemitted=volley.group;
    }
    if(sync.confirmedGroup>d.confirmed){
      d.confirmed=sync.confirmedGroup;
      if(cfg.slot==bd::leader && now-cutAt>d.maxCycle)d.maxCycle=now-cutAt;
    }
    d.airStart=sync.airStarted;d.airSpread=sync.airSpread;
    if(d.airSpread>d.maxAirSpread)d.maxAirSpread=d.airSpread;
    if((sync.finished||sync.fault) && !terminal){terminalAt=now;terminal=true;}
    if(terminal && !silent && now-terminalAt>=2500000u){
      __atomic_store_n(&listenRun,0u,__ATOMIC_RELEASE);
      silent=true;
    }
    if(!silent && int32_t(now-nextBeacon)>=0){
      struct Tx { uint8_t tag[4]; bd::Beacon packet; };
      Tx tx{{'B','D','S','2'},sync.beacon(now)};
      static_assert(sizeof(tx)==4+sizeof(bd::Beacon),"BDS2 wire layout");
      if(!group::wheelSend((const uint8_t*)&tx,sizeof tx))notQueued++;
      nextBeacon=now+15000;
    }
    d.phase=sync.phase;d.mask=sync.mask;d.errorUs=sync.errorUs;d.spread=sync.spread;
    if(d.spread>d.maxSpread)d.maxSpread=d.spread;
    if(sync.originConfirmed() && d.errorUs>d.maxError)d.maxError=d.errorUs;
    d.accepting=sync.accepting();d.origin=sync.origin();
    d.fault=sync.fault;d.finished=sync.finished;
    d.ready=rawQueue->ready();d.consumed=rawQueue->consumed();d.peak=rawQueue->peak();
    d.txErrors=group::wheelTxFailures()-txBase+notQueued;
    portENTER_CRITICAL(&bwLock);
    dualPublished=d;
    portEXIT_CRITICAL(&bwLock);
    delay(silent?20:1);
  }
}

static bool beginDual(){
  void* q=heap_caps_calloc(1,sizeof(bd::Queue),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  void* radio=heap_caps_calloc(1,sizeof(DualRadio),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  dualRx=xQueueCreate(controlDepth,sizeof(DualRx));
  if(!q||!dualRx||!radio)return false;
#ifdef MPU_DUAL
  if(!beginMpu())return false;
#else
  bytes=(uint8_t (*)[1024])heap_caps_calloc(4,1024,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  if(!bytes)return false;
#endif
  dualRadio=new(radio) DualRadio;
  rawQueue=new(q) bd::Queue;
  return xTaskCreatePinnedToCore(dualTask,"dual",8192,nullptr,2,nullptr,0)==pdPASS;
}

#include "bmi_dual_enqueue.h"

static void stopCaptures(){
#ifdef MPU_DUAL
  stopMpu();
#else
  for(unsigned i=0;i<4;i++)set(i,0x47,0);
#endif
}
static void run(void*){
  static Page page;
  bw::Profile p{};
  DualConfig cfg{};
  Status st{};
  uint32_t last=0,waitFrom=0;
  bool joined=false,closed=false;
  for(;;){
    portENTER_CRITICAL(&bwLock);
    bool change=requested.revision!=p.revision;
    if(change){
      p=requested;cfg=requestedDual;
      streaming={};captureFault=0;
      published={};
    }else{
      published=st;
      if(st.fault)captureFault=st.fault;
    }
    auto d=dualPublished;
    portEXIT_CRITICAL(&bwLock);
    if(change){
      tracking.clear();edges={};page={};st={};last=0;joined=false;closed=false;
      stopCaptures();
      if(p.revision){
        st.rev=p.revision;
        for(auto ch:p.hw)st.mapCode=10*st.mapCode+ch+1;
#ifdef MPU_DUAL
        unsigned bad=configureMpu();
#else
        unsigned bad=configure(2);
#endif
        if(bad)st.fault=48+bad; // lower four bits identify failed buses/addresses
        waitFrom=micros();
      }
      continue;
    }
    if(!p.revision){delay(20);continue;}
    if(!joined && !st.fault && micros()-waitFrom>30000000u)st.fault=36;
    if(st.fault || (d.run==cfg.run && (d.fault||d.finished))){
      if(!closed){
        if(!joined){
          portENTER_CRITICAL(&bwLock);
          streaming=cfg;captureFault=st.fault;
          portEXIT_CRITICAL(&bwLock);
          joined=true;
        }
        stopCaptures();
        closed=true;
      }
      delay(20);continue;
    }
    bw::Plan plan{};
    if(!sample(p)){tracking.clear();st.unstable++;delay(20);continue;}
    if(!tracking.predict(p,micros(),plan)){
      if(tracking.n==bw::Track::size)st.unstable++;
      delay(20);continue;
    }
    st.period=plan.period;st.width=plan.width;st.spread=lroundf(plan.spread*1000);
    if(!joined){
      portENTER_CRITICAL(&bwLock);
      streaming=cfg;
      portEXIT_CRITICAL(&bwLock);
      joined=true;
    }
    if(d.run!=cfg.run || !d.accepting){delay(15);continue;}
    int32_t ahead=int32_t(plan.entry[0]-micros());
    if(ahead<15000 || ahead>85000 || (!st.armed && int32_t(plan.entry[0]-d.origin)<0)
        || (st.armed && plan.entry[0]-last<plan.period/2)){
      delay(18);continue;
    }
    // Never advance the turn sequence over a skipped physical passage.
    uint32_t delta=plan.entry[0]-(st.armed?last:d.origin);
    if((st.armed && delta>plan.period*3/2) || (!st.armed && delta>plan.period+plan.width)){
      st.miss+=st.armed?(delta+plan.period/2)/plan.period-1:1;
      st.fault=32;continue;
    }
    last=plan.entry[0];
    st.fault=enqueueGates(plan,page,p,st);
  }
}

static void tel(Out& o){
  portENTER_CRITICAL(&bwLock);
  auto r=published;
  auto history=clockHistory;
  auto d=dualPublished;
  auto cfg=requestedDual;
  portEXIT_CRITICAL(&bwLock);
  if(d.run!=cfg.run)d={};
  unsigned fault=r.fault?r.fault:d.fault;
  add(o,",\"s\":[],\"bw\":{\"rev\":%u,\"armed\":%u,\"good\":%u,\"miss\":%u,\"unstable\":%u,\"period\":%u,\"width\":%u,\"fault\":%u,\"raw\":%u,\"abs\":%u",
    cfg.run,r.armed,r.good,r.miss,r.unstable,r.period,r.width,fault,d.rawHits,d.hits);
  add(o,",\"map\":%u,\"now_v\":%u,\"target\":%u,\"ok\":[%u,%u,%u,%u],\"frames\":[%u,%u,%u,%u]",
    r.mapCode,rawQueue&&group::wheelReady()?2u:0u,cfg.target,r.ok[0],r.ok[1],r.ok[2],r.ok[3],r.counts[0],r.counts[1],r.counts[2],r.counts[3]);
#ifdef MPU_DUAL
  add(o,",\"fifo_peak\":%u,\"drains\":%u,\"gate_fault\":[%u,%u,%u,%u]",
    r.fifoPeak,r.drains,r.gateFault[0],r.gateFault[1],r.gateFault[2],r.gateFault[3]);
#endif
  add(o,",\"dual\":{\"slot\":%u,\"n\":%u,\"phase\":%u,\"mask\":%u,\"group\":%u,\"groups\":%u,\"first\":%u,\"last\":%u,\"words\":%u,\"last_words\":%u,\"last_hits\":%u",
    cfg.slot,cfg.n,d.phase,d.mask,d.group,d.groups,d.first,d.last,d.words,d.lastWords,d.lastHits);
  add(o,",\"formed\":%u,\"total\":%u,\"checksum\":%u,\"aired\":%u,\"confirmed\":%u,\"tx\":%u,\"repairs\":%u,\"air_start_us\":%u,\"air_spread_us\":%u,\"max_air_us\":%u,\"max_cycle_us\":%u",
    d.formed,d.total,d.checksum,d.reemitted,d.confirmed,d.tx,d.repairs,d.airStart,d.airSpread,d.maxAirSpread,d.maxCycle);
  add(o,",\"ready\":%u,\"consumed\":%u,\"tail\":%u,\"peak\":%u,\"start_us\":%u,\"calc_us\":%u,\"max_calc_us\":%u,\"spread_us\":%u,\"max_spread_us\":%u,\"err_us\":%u,\"max_err_us\":%u,\"tx_fail\":%u,\"rx_drop\":%u,\"done\":%s}",
    d.ready,d.consumed,d.ready-d.consumed,d.peak,d.started,d.duration,d.maxDuration,d.spread,d.maxSpread,d.errorUs,d.maxError,d.txErrors,
    unsigned(__atomic_load_n(&dualDrops,__ATOMIC_RELAXED)),d.finished&&!fault?"true":"false");
  history.append(o,d.run);
  add(o,"}");
}
