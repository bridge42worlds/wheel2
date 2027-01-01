#pragma once
// Producer: acquisition core. Consumer: telemetry loop. Only ACK frees rows.
namespace capture {
struct Row { int64_t us; unsigned turn, channel; int16_t xyz[3]; unsigned mask; int angle; };
constexpr unsigned capacity=32768, page=15;
static Row* rows;
static unsigned segment, mixed, revision, written, acked, lost, totals[3], faults;
static unsigned clipped[4],unlocked[4];
static bool finished, sealed;
static unsigned flight, retryAt, sentAt;
static bool finalFlight;
static wheel::PulseConfig pulseCfg;
static unsigned traceAck,traceClosed,finishMs;
constexpr unsigned traceBase=0x40000000;

static void reset(unsigned rev,unsigned mode,wheel::PulseConfig pulse={}){
  pulseCfg=pulse;traceAck=traceClosed=0;
  portENTER_CRITICAL(&bwLock);
  segment=millis()^uint32_t(esp_timer_get_time());
  mixed=mode; revision=rev; written=acked=lost=faults=flight=0;
  finished=sealed=finalFlight=false;
  memset(totals,0,sizeof totals);
  memset(unlocked,0,sizeof unlocked);
  memset(clipped,0,sizeof clipped);
  portEXIT_CRITICAL(&bwLock);
}
static void finish(unsigned errors){
  finishMs=millis();
  traceClosed=pulseCfg.span?buffers->collector.closed:0;
  portENTER_CRITICAL(&bwLock);
  finished=true; faults=errors;
  portEXIT_CRITICAL(&bwLock);
}
template<class Batch> static void record(Batch& batch,const int (&axes)[3],unsigned channel,unsigned turn,int64_t us,int angle){
  Row r{us,turn,channel,{},0,angle};
  unsigned counts[3]={};
  for(unsigned axis=0;axis<3;axis++){
    r.xyz[axis]=axes[axis];
    unsigned n=abs(axes[axis]);
    auto emit=[&](unsigned value,unsigned source){
      if(prime_small(value,primeStats)){
        if(rimphase::inside(angle)){
          if(source==0 || mixed)batch.push(value);
          counts[source]++;
        }
        r.mask|=1u<<(3*axis+source);
      }
    };
    emit(n,0);
    if(!(n&1)){if(n)emit(n-1,1);emit(n+1,2);}
  }
  portENTER_CRITICAL(&bwLock);
  for(unsigned i=0;i<3;i++)totals[i]+=counts[i];
  if(rows && written-acked<capacity){rows[written%capacity]=r;written++;}
  else lost++;
  portEXIT_CRITICAL(&bwLock);
}
static void acknowledge(unsigned rev,unsigned end,unsigned last){
  portENTER_CRITICAL(&bwLock);
  if(rev==revision && flight && end==flight && last==unsigned(finalFlight)){
    if(end>traceBase)traceAck=end-1-traceBase;
    else {acked=end-1;sealed=finalFlight;}
    flight=0;
  }
  portEXIT_CRITICAL(&bwLock);
}
static bool build(Out& o,unsigned now){
  Row copy[page];
  portENTER_CRITICAL(&bwLock);
  if(!revision || sealed || (flight && int32_t(now-retryAt)<0) ||
     (!flight && !finished && (written==acked || (written-acked<page && now-sentAt<200)))){
    portEXIT_CRITICAL(&bwLock);return false;
  }
  if(pulseCfg.span && finished && acked==written){
    // ACK trace pages separately from the unmodified XYZ stream. The tail
    // may still be transmitting after the final sample has been captured.
    unsigned available=buffers->traceRev==revision?buffers->traceCount:0;
    if(traceAck<available){
      if(!flight){
        flight=traceBase+min(available,traceAck+4)+1;
        finalFlight=false;
      }
      unsigned begin=traceAck,end=flight-traceBase-1,rev=revision,mode=mixed;
      retryAt=now+150;
      portEXIT_CRITICAL(&bwLock);
      add(o,",\"run\":%u,\"mixed\":%u,\"first\":%u,\"last\":0,\"trace\":[",rev,mode,traceBase+begin);
      for(unsigned i=begin;i<end;i++){
        const auto& l=buffers->history[i];
        add(o,"%s[%u,%u,%u,%u,%u,%u",i==begin?"":",",l.close,l.first,l.size,l.queued,l.heard,l.flags);
        for(auto x:l.passes)add(o,",%u",unsigned(x));
        add(o,",%u",unsigned(l.tx.ok));
        for(auto x:l.tx.fail)add(o,",%u",unsigned(x));
        add(o,",%u,%u,%u,%u,%u,%u,%u,%u,%u]",l.late,l.closed,l.data,l.ready,
            l.started,l.requests,l.retries,l.inbox,l.rejected);
      }
      add(o,"]");
      return true;
    }
    if(available<traceClosed && now-finishMs<14000){portEXIT_CRITICAL(&bwLock);return false;}
  }
  if(!flight){
    unsigned n=written-acked;
    flight=acked+(n>page?page:n)+1; // one-based ACK, also covers empty final page
    finalFlight=finished && flight==written+1 && (!pulseCfg.span||n==0);
  }
  sentAt=now;retryAt=now+150;
  unsigned first=acked,n=flight-1-first,rev=revision,last=finalFlight;
  unsigned mode=mixed, part=segment;
  unsigned rails[4];
  if(last)memcpy(rails,clipped,sizeof rails);
  unsigned d=totals[0],m=totals[1],p=totals[2],drop=lost,errors=faults;
  for(unsigned i=0;i<n;i++)copy[i]=rows[(first+i)%capacity];
  portEXIT_CRITICAL(&bwLock);
  add(o,",\"segment\":%u",part);
  add(o,",\"range_g\":2,\"lsb\":16384,\"run\":%u,\"mixed\":%u,\"first\":%u,\"last\":%u,\"lost\":%u,\"bad\":%u,\"sources\":[%u,%u,%u],\"rows\":[",rev,mode,first,last,drop,errors,d,m,p);
  for(unsigned i=0;i<n;i++){
    auto& r=copy[i];
    add(o,"%s[%lld,%u,%u,%d,%d,%d,%u,%d]",i?",":"",(long long)r.us,r.turn,r.channel,r.xyz[0],r.xyz[1],r.xyz[2],r.mask,r.angle);
  }
  add(o,"]");
  if(pulseCfg.span)add(o,",\"pulse\":[%u,%u,%u,%u,%u]",pulseCfg.span,pulseCfg.passes,pulseCfg.unique,pulseCfg.step,last?traceClosed:0);
  if(last)add(o,",\"unlocked\":[%u,%u,%u,%u]",unlocked[0],unlocked[1],unlocked[2],unlocked[3]);
  if(last)add(o,",\"clipped\":[%u,%u,%u,%u]",rails[0],rails[1],rails[2],rails[3]);
  return true;
}
}
