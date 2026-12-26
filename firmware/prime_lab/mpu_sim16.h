#pragma once
#include "prime_profile.h"
static PrimeStats simDiagnostic;
#ifdef MPU_TUNE18
// Let protocol tasks run between gates. Reserve only the last five ticks.
static constexpr int SPIN_US=5000, READ_GUARD_US=1450;
#elif defined(MPU_TIGHT24)
// Do not yield in the 2.25 to 11.26 ms inter-window gap.
static constexpr int SPIN_US=14000, READ_GUARD_US=1450;
#elif defined(MPU_GUARD)
static constexpr int SPIN_US=5200, READ_GUARD_US=1450;
#else
static constexpr int SPIN_US=2200, READ_GUARD_US=380;
#endif
// Diagnostic for isolated agent #24. One task owns both Wire buses.
// Always record full 16-bit words. Filter/bypass selected via mode codes.
struct SimSummary {
  uint32_t windows, good, frames, changes, odd, prime, countMin, countMax;
  uint32_t peak, ovf, fail, worstStart, worstWidth, maxDrain, reads, calc, bits;
  uint32_t late, missed, batchCount, maxCompute, maxReady;
};
struct SimWindow {
  uint16_t words[520][3];
  uint32_t n, start, width, peak, reads, last, gap, late, ovf, err;
};
static SimWindow work[4];
static constexpr uint32_t turnUs=810811;
#ifdef MPU_SIM24
// Four adjacent sensors on the same controller. Width = full arc.
#ifdef MPU_OVERLAP24
#ifdef MPU_TUNE18
static constexpr unsigned arc[]={18,18};
static constexpr uint32_t periodUs(unsigned page){return page?827264:turnUs;}

uint32_t quietUntil18;
static uint32_t live18[14];
#else
static constexpr unsigned arc[]={14,15,16,17,18,18};
static constexpr uint32_t periodUs(unsigned page){return page==5?827264:turnUs;}
#endif
#else
static constexpr unsigned arc[]={10,14,12};
#endif
static uint32_t widthUs;
static constexpr unsigned positions=24;
#else
static constexpr uint32_t widthUs=48649;
static constexpr unsigned positions=16;
#endif
static uint32_t untilSlot(uint32_t target) {
  while(int32_t(target-micros())>SPIN_US) vTaskDelay(1);
  while(int32_t(target-micros())>0) delayMicroseconds(10);
  return micros();
}
static void captureWord(SimWindow& w,const uint8_t* b) {
  if(w.n>=520) {++w.err; return;}
  for(int k=0;k<3;k++) w.words[w.n][k]=(uint16_t(b[k*2])<<8)|b[k*2+1];
  ++w.n;
}
static bool drainChunk(BenchSensor& x,SimWindow& w,bool tail) {
  uint8_t b[120],status;
  uint32_t t=micros();
  if(w.last && t-w.last>w.gap) w.gap=t-w.last;
  w.last=t;
  if(!x.readReg(0x3a,&status,1) || !x.readReg(0x72,b,2)) {w.err++; return false;}
  unsigned count=256*b[0]+b[1];
  if(count>w.peak) w.peak=count;
  if((status&16) || count>=512) {w.ovf++; return false;}
  if(tail && count%6) {w.err++; return false;}
  count-=count%6;
  while(count) {
    unsigned len=count>120?120:count;
    if(!x.readReg(0x74,b,len)) {w.err++;return false;}
    for(unsigned j=0;j<len;j+=6) captureWord(w,b+j);
    w.reads++;
    count-=len;
  }
  return true;
}
#ifdef MPU_BURST
static unsigned burstPlan;
#ifdef MPU_SIM24
static const unsigned chunkLen[]={396,366,480};
static const unsigned chunkCount[]={2,3,2};
#else
static const unsigned chunkLen[]={480,318,240};
static const unsigned chunkCount[]={4,6,8};
#endif
static void timedBurst(BenchSensor& x,SimWindow& w,uint32_t end) {
  static uint8_t data[480];
  const unsigned len=chunkLen[burstPlan];
  // 8 kHz FIFO. Producer runs during the 400 kbit/s burst. Check that a
  // non-empty lead exists, then verify overflow and tail after gate close.
  untilSlot(w.start+900);
  if(!x.readReg(0x72,data,2) || (data[0]*256u+data[1])<18) {w.err++;return;}
  for(unsigned i=0;i<chunkCount[burstPlan];++i) {
    if(int32_t(end-micros())<int32_t(len*225/10)) {w.err++;break;}
    uint32_t t=micros();
    if(!x.readReg(0x74,data,len)) {w.err++;break;}
    uint32_t dt=micros()-t;
    if(dt>w.gap) w.gap=dt;
    ++w.reads;
    for(unsigned k=0;k<len;k+=6) captureWord(w,data+k);
  }
}
#endif
static void takeSlot(BenchSensor& x,SimWindow& w,uint32_t due,bool direct) {
  uint32_t end=due+widthUs;
  w.start=untilSlot(due);
  w.late=w.start-due;
  if(w.late>=widthUs) {w.err++;return;}
  if(direct) {
    while(int32_t(end-micros())>READ_GUARD_US) {
      uint8_t b[6];
      if(!x.readReg(0x3b,b,6)) {w.err++;break;}
#ifdef MPU_GUARD
      if(int32_t(end-micros())<0) { w.err++; break; }
#endif
      captureWord(w,b); w.reads++;
    }
  } else {
    if(!x.writeReg(0x23,8)) w.err++;
#ifdef MPU_BURST
    timedBurst(x,w,end);
#else
    w.last=due;
    while(!w.err && int32_t(end-micros())>5500) {
      untilSlot(w.last+3400);
      if(int32_t(end-micros())<4500 || !drainChunk(x,w,false)) break;
    }
#endif
  }
  w.width=untilSlot(end)-w.start;
  if(!direct && !x.writeReg(0x23,0)) ++w.err;
}
static void finishWindow(SimSummary& r,SimWindow& w,PrimeProfile<16>& profile) {
  r.windows++; r.ovf+=w.ovf; r.fail+=w.err; r.reads+=w.reads;
  uint32_t delta=abs(int32_t(w.width)-int32_t(widthUs));
  if(delta>r.worstWidth) r.worstWidth=delta;
  if(w.late>r.worstStart) r.worstStart=w.late;
  if(w.late>500 || delta>500) ++r.late;
  if(w.peak>r.peak) r.peak=w.peak;
  if(w.gap>r.maxDrain) r.maxDrain=w.gap;
  if(!w.n) ++r.missed;
  if(w.err || w.ovf || !w.n || w.late>500 || delta>500) return;
  if(!r.good || w.n<r.countMin) r.countMin=w.n;
  if(w.n>r.countMax) r.countMax=w.n;
  r.good++; r.frames+=w.n;
  uint32_t start=micros();
  for(unsigned j=0;j<w.n;j++) {
    if(!j || memcmp(w.words[j],w.words[j-1],6)) ++r.changes;
    for(uint16_t raw:w.words[j]) {
      r.bits|=raw; r.odd+=raw&1;
      const bool hit=prime_small(raw,checks);
      profile.observe(raw,hit,simDiagnostic);
      if(hit) r.prime++;
    }
  }
  r.calc+=micros()-start;
}
struct SimPlan {uint8_t mode; bool direct; uint8_t turns;};
#ifdef MPU_OVERLAP24
#include "adjacent_gates.h"
static GateAudit gates[sizeof(arc)/sizeof(arc[0])];
#ifdef MPU_PARALLEL24
#include "independent_pair.h"
struct BusJob { BenchSensor *m; uint32_t due,period,angle; };
static QueueHandle_t busJobs, busDone;
static void secondBus(void*) {
  BusJob job{};
  for(;;){
    if(xQueueReceive(busJobs,&job,portMAX_DELAY)!=pdTRUE) continue;
    independentPair(job.m,work,1,job.due,job.period,job.angle);
    xQueueSend(busDone,&job.due,portMAX_DELAY);
  }
}
static bool parallelInit(){
  busJobs=xQueueCreate(1,sizeof(BusJob));
  busDone=xQueueCreate(1,sizeof(uint32_t));
  return busJobs && busDone && xTaskCreatePinnedToCore(secondBus,"p3busB",4096,nullptr,
#ifdef MPU_TUNE18
  24,
#else
  3,
#endif
  nullptr,0)==pdPASS;
}
static void parallelGates(BenchSensor* m,uint32_t due,uint32_t period,unsigned angle,GateAudit& audit){
  BusJob job{m,due,period,angle};
#ifdef MPU_TUNE18
  const auto prevPriority=uxTaskPriorityGet(nullptr);
  vTaskPrioritySet(nullptr,24);
#endif
  xQueueSend(busJobs,&job,portMAX_DELAY);
  independentPair(m,work,0,due,period,angle);
#ifdef MPU_TUNE18
  vTaskPrioritySet(nullptr,prevPriority);
#endif
  uint32_t done;
  xQueueReceive(busDone,&done,portMAX_DELAY);
  const int order[]={0,2,1,3};
  for(int k=1;k<4;k++){
    auto& prev=work[order[k-1]];
    int32_t overlap=int32_t(prev.start+prev.width-work[order[k]].start);
    if(overlap<audit.minOverlap)audit.minOverlap=overlap;
    if(overlap>audit.maxOverlap)audit.maxOverlap=overlap;
    if(angle>=15 && overlap<0)++audit.extraGap;
  }
}
#endif
// Match net11: raw bypass at +/-16 g. On #24 +/-2 g yields multiples of 8.
#ifdef MPU_TUNE18
static constexpr SimPlan plans[]={{8,false,240},{8,false,240}};
#else
static constexpr SimPlan plans[]={{8,false,240},{8,false,240},{8,false,240},{8,false,240},{8,false,240}};
#endif
static_assert(sizeof(plans)/sizeof(plans[0])==sizeof(arc)/sizeof(arc[0]),"one plan per angle");
#elif defined(MPU_TIGHT24)
static constexpr SimPlan plans[]={{8,false,240},{8,false,240},{8,false,240}};
#elif defined(MPU_SIM24)
static constexpr SimPlan plans[]={{8,false,40},{8,false,40},{8,false,120}};
#elif defined(MPU_BURST)
static constexpr SimPlan plans[]={{8,false,40},{8,false,40},{8,false,40}};
#elif defined(MPU_GUARD)
static constexpr SimPlan plans[]={{8,true,160}};
#else
static constexpr SimPlan plans[]={{8,false,6},{9,false,40},{10,false,40},{8,true,80}};
#endif
static constexpr int NPLAN=sizeof(plans)/sizeof(plans[0]);
static PrimeProfile<16> profiles[NPLAN];
static SimSummary summaries[NPLAN][4];
static int simDone,simCurrent,simTurn;
static bool simTel(Out& o) {
  const int n=__atomic_load_n(&simDone,__ATOMIC_ACQUIRE);
  static unsigned page=0;
  int j=n?page++%n:0;
  add(o,",\"s\":[],\"done\":%d,\"current\":%d,\"turn\":%d,\"page\":%d,\"mode\":%d,\"direct\":%d,\"sim\":[",
      n,simCurrent,simTurn,j,int(plans[j].mode),int(plans[j].direct));
  if(n) for(int i=0;i<4;i++) {
    auto& r=summaries[j][i];
    add(o,"%s[%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u]",
      i?",":"",r.windows,r.good,r.frames,r.changes,r.odd,r.prime,r.countMin,r.countMax,
      r.peak,r.ovf,r.fail,r.worstStart,r.worstWidth,r.maxDrain,r.reads,r.calc,r.bits,
      r.late,r.missed,r.batchCount,r.maxCompute,r.maxReady);
  }
  add(o,"]");
#ifdef MPU_TUNE18
  if(!n || simCurrent){
    add(o,",\"trace18\":[");
    for(int k=0;k<14;k++)add(o,"%s%u",k?",":"",__atomic_load_n(live18+k,__ATOMIC_RELAXED));
    add(o,"]");
  }
#endif
#ifdef MPU_TEMP24
  emitTemp24(o);
#endif
  if(n) profiles[j].emit(o);
#ifdef MPU_OVERLAP24
  add(o,",\"periodUs\":%u",periodUs(j));
  if(n) add(o,",\"gateUs\":[%d,%d,%u,%u]",int(gates[j].minOverlap),int(gates[j].maxOverlap),
             gates[j].extraGap,gates[j].offCount);
#endif
#ifdef MPU_SIM24
  add(o,",\"positions\":24,\"arc\":%u",arc[j]);
#endif
  return true;
}
static void simulate16(BenchSensor* m) {
#ifdef MPU_GUARD
  // Keep flash confirmation outside the timed sample train.
  delay(72000);
#else
  delay(5000);
#endif
#ifdef MPU_BURST
  if(Wire.setBufferSize(512)<512 || Wire1.setBufferSize(512)<512) {simCurrent=-3; return;}
#endif
#ifdef MPU_PARALLEL24
  if(!parallelInit()){simCurrent=-4;return;}
#endif
  for(int j=0;j<NPLAN;j++) {
#ifdef MPU_BURST
#ifdef MPU_OVERLAP24
    const uint32_t cycleUs=periodUs(j);
#else
    const uint32_t cycleUs=turnUs;
#endif
    burstPlan=j;
#ifdef MPU_SIM24
    widthUs=(cycleUs*arc[j]+180)/360;
#endif
#endif
    simCurrent=j+1;
    const auto plan=plans[j];
    const auto cfg=modes[plan.mode];
    const uint8_t reg[]={0x1d,0x1a,0x19,0x1c};
    for(int i=0;i<4;i++) {
      for(int k=0;k<4;k++)
        if(!m[i].writeReg(reg[k],cfg[k]) || !m[i].matches(reg[k],cfg[k])) {simCurrent=-1;return;}
    }
    delay(50);
    uint32_t start=micros()+30000;
    for(int t=0;t<plan.turns;t++) {
      if(s_on) {simCurrent=-2;return;}
      simTurn=t+1;
#ifdef MPU_OVERLAP24
      uint32_t due=start+t*cycleUs;
#else
      uint32_t due=start+t*turnUs;
#endif
#ifdef MPU_TUNE18
      untilSlot(due-22000);
      __atomic_store_n(&quietUntil18,due+148000,__ATOMIC_RELEASE);
#endif
      memset(work,0,sizeof work);
      for(int i=0;i<4;i++) {
        uint8_t s;
        if(!m[i].writeReg(0x23,0) || !m[i].writeReg(0x6a,4) || !m[i].readReg(0x3a,&s,1)
          || !m[i].writeReg(0x6a,0x40)) ++work[i].err;
      }
#ifdef MPU_PARALLEL24
      parallelGates(m,due,cycleUs,arc[j],gates[j]);
#elif defined(MPU_OVERLAP24)
      adjacentGates(m,work,due,arc[j],cycleUs,gates[j]);
#else
      for(int i=0;i<4;i++) takeSlot(m[i],work[i],due+(turnUs*i+positions/2)/positions,plan.direct);
#endif
      if(!plan.direct) for(int i=0;i<4;i++) {
        work[i].last=0;
        if(!work[i].ovf && drainChunk(m[i],work[i],true) && !m[i].drained()) ++work[i].err;
      }
#ifdef MPU_BURST
      // A lost byte, under-run or stale word typically breaks the pair pattern.
      // Keep all data including duplicates. Reject implausible windows separately.
      for(auto& w:work) if(!w.err && !w.ovf) {
        unsigned changes=0;
        for(unsigned k=1;k<w.n;k++) if(memcmp(w.words[k-1],w.words[k],6)) ++changes;
        const int expected=(widthUs+62)/125;
#ifdef MPU_OVERLAP24
        // Free-running FIFO phase allows either floor or ceil of width / 125 us.
        if(w.n<w.width/125 || w.n>(w.width+124)/125) { ++gates[j].offCount; ++w.err; }
#endif
        if(abs(int(w.n)-expected)>9 || abs(int(changes)-expected/2)>8) ++w.err;
      }
#endif
      uint32_t calc=micros();
      for(int i=0;i<4;i++) finishWindow(summaries[j][i],work[i],profiles[j]);
      uint32_t compute=micros()-calc, ready=micros()-due;
      auto& stats=summaries[j][0];
      bool good=true;
      for(int i=0;i<4;i++) if(work[i].err || work[i].ovf || !work[i].n || work[i].late>500 || abs(int32_t(work[i].width)-int32_t(widthUs))>500) good=false;
      if(good) ++stats.batchCount;
#ifdef MPU_TUNE18
      static unsigned bad[5];
      if(!t) memset(bad,0,sizeof bad);
      for(unsigned k=0;k<4;k++){
        auto& x=work[k];
        if(x.err || x.ovf || x.late>500 || abs(int32_t(x.width)-int32_t(widthUs))>500){
          bad[0]=k;bad[1]=x.late;bad[2]=x.width;bad[3]=x.n;bad[4]=x.gap;
        }
      }
      auto& z=work[(t/4)%4];
      uint32_t trace[]={stats.batchCount,gates[j].offCount,unsigned((t/4)%4),z.width,z.n,z.peak,z.gap,z.err,z.ovf,bad[0],bad[1],bad[2],bad[3],bad[4]};
      for(int k=0;k<14;k++)__atomic_store_n(live18+k,trace[k],__ATOMIC_RELAXED);
#endif
      if(compute>stats.maxCompute) stats.maxCompute=compute;
      if(ready>stats.maxReady) stats.maxReady=ready;
#ifdef MPU_TEMP24
      // No additional FIFO fields. 200 ms minimum slack before the next turn.
      if(micros()-due+200000u<cycleUs)sampleTemp24();
#endif
    }
    __atomic_store_n(&simDone,j+1,__ATOMIC_RELEASE);
  }
  simCurrent=0;
}
