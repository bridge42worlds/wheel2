#pragma once
namespace bmi25 {
static portMUX_TYPE bwLock=portMUX_INITIALIZER_UNLOCKED;
#include "bmi_radio.h"
struct ThresholdCommand { unsigned revision,group,slot,turns; int64_t start; unsigned mixed,seed; int phase[4]; wheel::PulseConfig pulse{}; };
static rimphase::Clock phaseClock;
static ThresholdCommand requested{};
static unsigned isolatedRevision;
static int64_t disconnectAt, reconnectAt;
static unsigned cooldownStart;
static bool cooling;
static unsigned seen,roundNumber, hits[4], samples[4], bad;
static char previousLog[320]{};
static unsigned pauses;
static int maxDeciC=-1000;
static void readLog(){
  Preferences store;
  if(store.begin("rim-log",true)){
    store.getString("last",previousLog,sizeof previousLog);
    store.end();
  }
}
static void commitLog(){
  portENTER_CRITICAL(&bwLock);
  const auto m=stats;
  const auto timing=radioTiming;
  const auto cfg=requested;
  portEXIT_CRITICAL(&bwLock);
  // A cooling pause can clear the radio state. Missing counters remain explicit.
  char line[320];
  int count=snprintf(line,sizeof line,
    "1,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%d,%u",
    cfg.revision,cfg.group,cfg.turns,roundNumber,bad,hits[0],hits[1],hits[2],hits[3],
    m.rev,m.rounds,m.formed,m.sent,m.confirmed,m.failed,m.errors,timing.missing,
    timing.startGaps,maxDeciC,pauses);
  if(count<=0 || count>=int(sizeof line))return;
  Preferences store;
  if(store.begin("rim-log",false)){
    store.putString("last",line);
    store.end();
  }
}
static bool paused(){
  return __atomic_load_n(&cooling,__ATOMIC_ACQUIRE);
}
static bool damaged;
static uint32_t lastRun;
static PrimeStats primeStats{};
#include "bmi_capture.h"
static wheel::Batch pending;
static bool waiting;
static int64_t publishAt;
static constexpr int64_t interval=882353; // exchange cadence at nominal 68 rpm; detection is sample-driven
static void initThresholdRadio(){
  readLog();
  auto* storage=heap_caps_calloc(1,sizeof(RadioBuffers),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  if(!storage)return;
  buffers=new(storage) RadioBuffers{};
  capture::rows=(capture::Row*)heap_caps_calloc(capture::capacity,sizeof(capture::Row),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  mailbox=xQueueCreate(1,sizeof(wheel::Batch));
  if(mailbox)xTaskCreatePinnedToCore(radioTask,"calRadio",6144,nullptr,2,nullptr,0);
}
template<class F> static void measure(const F& frame,unsigned validMask){
  ThresholdCommand c;
  portENTER_CRITICAL(&bwLock);c=requested;portEXIT_CRITICAL(&bwLock);
  if(!buffers||!mailbox)return;
  auto& b=buffers->tx;
  if(seen!=c.revision){
    if(c.revision){capture::reset(c.revision,c.mixed,c.pulse);buffers->collector.reset(c.pulse);phaseClock=rimphase::Clock{};}
    else if(seen && !capture::finished)capture::finish(bad+1);
    seen=c.revision;roundNumber=0;waiting=damaged=false;bad=0;lastRun=0;
    memset(samples,0,sizeof samples);memset(hits,0,sizeof hits);
    b.rev=0;b.n=0;b.pulse={};xQueueOverwrite(mailbox,&b);
  }
  if(!seen)return;
  int64_t offset;unsigned group=vl::calClock(offset);
  int64_t now=esp_timer_get_time()+offset;
  if(group!=c.group){damaged=true;return;}
  if(paused()){
    if(!damaged){b.rev=0;b.n=0;xQueueOverwrite(mailbox,&b);}
    damaged=true;waiting=false;
    return;
  }
  if(waiting && now>=publishAt){pending.at=millis();xQueueOverwrite(mailbox,&pending);waiting=false;}
  // Pre-lock before the shared epoch, independently of the radio schedule.
  if(roundNumber>=c.turns)return;
  int angles[4]={},xyz[4][3]={};
  int64_t energy[4]={};
  if(validMask){
    phaseClock.tick(frame[0].us,c.seed);
    for(unsigned i=0;i<4;i++)if(validMask&(1u<<i)){
      for(unsigned j=0;j<3;j++){
        auto p=frame[i].xyz+2*j;
        int x=int16_t(p[0]|uint16_t(p[1])<<8);
        xyz[i][j]=x;energy[i]+=int64_t(x)*x;
      }
      angles[i]=phaseClock.angle(i,frame[i].us,float(energy[i])/(16384.f*16384.f),c.phase[i]);
    }
  }
  if(now<c.start)return;
  unsigned k=(now-c.start)/interval;
  if(c.pulse.span){
    auto& pc=buffers->collector;
    const unsigned ms=unsigned((now-c.start)/1000);
    if(damaged){pc.interrupt();damaged=false;}
    pc.frame(ms,unsigned(phaseClock.period));
    auto publish=[&](){
      if(pc.ready(ms))pc.publish(ms,seen,c.slot,c.group,c.start,[&](const wheel::Batch& x){
        return xQueueSend(mailbox,&x,0)==pdTRUE;
      });
    };
    // Time accumulators close before the first sample of the new interval.
    if(c.pulse.span>=30)publish();
    roundNumber=min(k,c.turns);
    bad=pc.bad;
    if(k>=c.turns){capture::finish(bad);return;}
    for(unsigned i=0;i<4;i++){
      if(!(validMask&(1u<<i))){pc.sample(i,36000,ms);continue;}
      auto& axes=xyz[i];
      unsigned seq=pc.sample(i,angles[i],ms);
      for(int x:axes)if(x==-32768||x==32767){capture::clipped[i]++;break;}
      if(angles[i]==36000)capture::unlocked[i]++;
      if(rimphase::inside(angles[i]))hits[i]++;
      else if(energy[i]*10000>=int64_t(15*16384)*(15*16384))continue;
      int64_t us=frame[i].us+offset-c.start;
      if(seq)capture::record(pc.list(seq),axes,i+1,seq,us,angles[i]);
      else {b.n=0;capture::record(b,axes,i+1,0,us,angles[i]);}
    }
    if(c.pulse.span<30)publish();
    return;
  }
  if(k!=roundNumber){
    b.rev=seen;b.slot=c.slot;b.mode=wheel::Mode::N1;b.period=interval;b.turn=roundNumber+2;
    b.valid=!damaged && k==roundNumber+1 && lastRun>=95;
    if(!b.valid)bad++;
    pending=b;waiting=true;publishAt=c.start+k*interval+(c.slot==5?45000:0);
    b.n=0;roundNumber=k;damaged=false;lastRun=0;
  }
  if(k>=c.turns){capture::finish(bad);return;}
  if(validMask!=15)damaged=true;
  lastRun++;
  for(unsigned i=0;i<4;i++){
    if(!(validMask&(1u<<i)))continue;
    auto& axes=xyz[i];
    samples[i]++;
    for(int x:axes)if(x==-32768 || x==32767){capture::clipped[i]++;break;}
    if(angles[i]==36000)capture::unlocked[i]++;
    if(rimphase::inside(angles[i]))hits[i]++;
    else if(energy[i]*10000>=int64_t(15*16384)*(15*16384))continue;
    capture::record(b,axes,i+1,k+1,frame[i].us+offset-c.start,angles[i]);
  }
}
}
bool windowCommand(const char* line,unsigned id){
  if(!strncmp(line,"BCACK ",6)){
    unsigned agent,rev,end,last;
    if(sscanf(line+6,"%u %u %u %u",&agent,&rev,&end,&last)==4 && agent==id)
      bmi25::capture::acknowledge(rev,end,last);
    return true;
  }
  const bool isolated=!strncmp(line,"BCISO ",6);
  const bool resume=!strncmp(line,"BCRES ",6);
  if(!isolated && !resume && strncmp(line,"BCEXP ",6))return false;
  unsigned address,rev,grp,slot,turns,mixed=0,seed=882353;long long start;char extra;
  int phase[4]={};
  wheel::PulseConfig pulse;
  int fields=sscanf(line+6,"%u %u %u %u %u %lld %u %u %d %d %d %d P%u %u %u %u %c",&address,&rev,&grp,&slot,&turns,&start,&mixed,&seed,
                    &phase[0],&phase[1],&phase[2],&phase[3],&pulse.span,&pulse.passes,&pulse.unique,&pulse.step,&extra);
  if(fields==16){
    if(!pulse.valid() || !rev || resume || turns>341)return true;
  }else if(strstr(line," P"))return true;
  for(int p:phase)if(p < -750 || p > 750)return true;
  if(fields<6 || (fields>8 && fields!=12 && fields!=16) || seed<700000 || seed>1100000 || address!=id || mixed>1)return true;
  if(rev && (!bmi25::capture::rows||slot>=6||turns<1||turns>3000||!bmi25::nowReady()))return true;
  int64_t off;auto g=vl::calClock(off);auto lead=start-esp_timer_get_time()-off;
  if(rev && (grp!=g||!g||lead>15000000))return true;
  if(bmi25::isolatedRevision && rev && (!isolated || bmi25::isolatedRevision!=rev))return true;
  if(isolated && (!rev || turns>341 || lead<2000000))return true;
  if(resume){
    if(!rev || lead>0 || lead < -int64_t(turns-1)*bmi25::interval)return true;
    portENTER_CRITICAL(&bmi25::bwLock);
    if(!bmi25::requested.revision)bmi25::requested={rev,grp,slot,turns,start,mixed,seed,{phase[0],phase[1],phase[2],phase[3]}};
    portEXIT_CRITICAL(&bmi25::bwLock);
    return true;
  }
  if(rev && lead<100000)return true;
  bmi25::isolatedRevision=isolated ? rev : 0;
  if(isolated){
    bmi25::disconnectAt=start-off-1500000;
    bmi25::reconnectAt=start-off+int64_t(turns)*bmi25::interval+(pulse.span>=5?15000000:3000000);
  }
  portENTER_CRITICAL(&bmi25::bwLock);bmi25::requested={rev,grp,slot,turns,start,mixed,seed,{phase[0],phase[1],phase[2],phase[3]},pulse};portEXIT_CRITICAL(&bmi25::bwLock);
  return true;
}
void isolationLog(Out& o){
  if(bmi25::previousLog[0])add(o,",\"iso_log\":\"%s\"",bmi25::previousLog);
}
unsigned isolationRevision(){ return bmi25::isolatedRevision; }
bool isolationDue(){
  if(!bmi25::isolatedRevision)return false;
  const int64_t now=esp_timer_get_time();
  if(now>=bmi25::reconnectAt)return false;
  return now>=bmi25::disconnectAt;
}
void beginUpload(){
  bmi25::commitLog();
  portENTER_CRITICAL(&bmi25::bwLock);
  if(!bmi25::capture::finished){
    bmi25::capture::finished=true;
    bmi25::capture::faults=bmi25::bad+1;
  }
  portEXIT_CRITICAL(&bmi25::bwLock);
}
bool uploadDone(){
  portENTER_CRITICAL(&bmi25::bwLock);
  bool done=bmi25::capture::sealed;
  portEXIT_CRITICAL(&bmi25::bwLock);
  return done;
}
void captureTemperature(float temp,unsigned now){
  using namespace bmi25;
  if(!isfinite(temp))return;
  if(isolatedRevision && esp_timer_get_time()>=disconnectAt)maxDeciC=max(maxDeciC,int(lroundf(temp*10)));
  if(!paused() && temp>=70){
    if(isolatedRevision)pauses++;
    cooldownStart=now;
    __atomic_store_n(&cooling,true,__ATOMIC_RELEASE);
  } else if(paused() && now-cooldownStart>=30000 && temp<=67){
    __atomic_store_n(&cooling,false,__ATOMIC_RELEASE);
  }
}
bool capturePage(Out& o,unsigned now){return bmi25::capture::build(o,now);}
void thresholdReport(Out& o){
  using namespace bmi25;
  portENTER_CRITICAL(&bwLock);auto m=stats;auto t=radioTiming;auto cfg=requested;portEXIT_CRITICAL(&bwLock);
  add(o,",\"now\":%u,\"run\":%u,\"done\":%u,\"bad\":%u,\"radio\":[%u,%u,%u,%u,%u,%u,%u,%u],\"hits\":[%u,%u,%u,%u],\"air\":[",nowReady()?2:0,cfg.revision,roundNumber,bad,m.rev,m.rounds,m.formed,m.sent,m.failed,m.errors,m.total,m.hash,hits[0],hits[1],hits[2],hits[3]);
  for(unsigned i=0;i<8;i++)add(o,"%s%u",i?",":"",t.sent[i]);
  add(o,"]");
  if(cfg.pulse.span&&buffers)add(o,",\"pulse_closed\":%u,\"pulse_passes\":%u,\"pulse_merge\":%u,\"pulse_echo\":%u",
      m.rounds,cfg.pulse.passes,buffers->collector.merged,buffers->collector.ignored);
}
