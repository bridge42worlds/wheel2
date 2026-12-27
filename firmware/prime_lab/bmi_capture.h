#pragma once
// Producer: acquisition core. Consumer: telemetry loop. Only ACK frees rows.
namespace capture {
struct Row { int64_t us; unsigned turn, channel; int16_t xyz[3]; unsigned mask; };
constexpr unsigned capacity=8192, page=20;
static Row* rows;
static unsigned mixed, revision, written, acked, lost, totals[3], faults;
static unsigned clipped[4];
static bool finished, sealed;
static unsigned flight, retryAt, sentAt;
static bool finalFlight;
static void reset(unsigned rev,unsigned mode){
  portENTER_CRITICAL(&bwLock);
  mixed=mode; revision=rev; written=acked=lost=faults=flight=0;
  finished=sealed=finalFlight=false;
  memset(totals,0,sizeof totals);
  memset(clipped,0,sizeof clipped);
  portEXIT_CRITICAL(&bwLock);
}
static void finish(unsigned errors){
  portENTER_CRITICAL(&bwLock);
  finished=true; faults=errors;
  portEXIT_CRITICAL(&bwLock);
}
template<class Batch> static void record(Batch& batch,const int (&axes)[3],unsigned channel,unsigned turn,int64_t us){
  Row r{us,turn,channel,{},0};
  unsigned counts[3]={};
  for(unsigned axis=0;axis<3;axis++){
    r.xyz[axis]=axes[axis];
    unsigned n=abs(axes[axis]);
    auto emit=[&](unsigned value,unsigned source){
      if(prime_small(value,primeStats)){
        if(source==0 || mixed)batch.push(value);
        counts[source]++;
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
    acked=end-1; sealed=finalFlight; flight=0;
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
  if(!flight){
    unsigned n=written-acked;
    flight=acked+(n>page?page:n)+1; // one-based ACK, also covers empty final page
    finalFlight=finished && flight==written+1;
  }
  sentAt=now;retryAt=now+150;
  unsigned first=acked,n=flight-1-first,rev=revision,last=finalFlight;
  unsigned mode=mixed;
  unsigned rails[4];
  if(last)memcpy(rails,clipped,sizeof rails);
  unsigned d=totals[0],m=totals[1],p=totals[2],drop=lost,errors=faults;
  for(unsigned i=0;i<n;i++)copy[i]=rows[(first+i)%capacity];
  portEXIT_CRITICAL(&bwLock);
  add(o,",\"range_g\":2,\"lsb\":16384,\"run\":%u,\"mixed\":%u,\"first\":%u,\"last\":%u,\"lost\":%u,\"bad\":%u,\"sources\":[%u,%u,%u],\"rows\":[",rev,mode,first,last,drop,errors,d,m,p);
  for(unsigned i=0;i<n;i++){
    auto& r=copy[i];
    add(o,"%s[%lld,%u,%u,%d,%d,%d,%u]",i?",":"",(long long)r.us,r.turn,r.channel,r.xyz[0],r.xyz[1],r.xyz[2],r.mask);
  }
  add(o,"]");
  if(last)add(o,",\"clipped\":[%u,%u,%u,%u]",rails[0],rails[1],rails[2],rails[3]);
  return true;
}
}
