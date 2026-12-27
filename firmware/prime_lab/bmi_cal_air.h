#pragma once
namespace bmi25 {
static portMUX_TYPE bwLock=portMUX_INITIALIZER_UNLOCKED;
#include "bmi_radio.h"
struct ThresholdCommand { unsigned revision,group,slot,turns; int64_t start; unsigned mixed; };
static ThresholdCommand requested{};
static unsigned seen,roundNumber, hits[4], samples[4], bad;
static bool damaged;
static uint32_t lastRun;
static PrimeStats primeStats{};
#include "bmi_capture.h"
static wheel::Batch pending;
static bool waiting;
static int64_t publishAt;
static constexpr int64_t interval=882353; // exchange cadence at nominal 68 rpm; detection is sample-driven
static void initThresholdRadio(){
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
    if(c.revision)capture::reset(c.revision,c.mixed);
    else if(seen && !capture::finished)capture::finish(bad+1);
    seen=c.revision;roundNumber=0;waiting=damaged=false;bad=0;lastRun=0;
    memset(samples,0,sizeof samples);memset(hits,0,sizeof hits);
    b.rev=0;b.n=0;xQueueOverwrite(mailbox,&b);
  }
  if(!seen)return;
  int64_t offset;unsigned group=vl::calClock(offset);
  int64_t now=esp_timer_get_time()+offset;
  if(group!=c.group){damaged=true;return;}
  if(waiting && now>=publishAt){pending.at=millis();xQueueOverwrite(mailbox,&pending);waiting=false;}
  if(now<c.start || roundNumber>=c.turns)return;
  unsigned k=(now-c.start)/interval;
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
    int axes[3];int64_t sq=0;
    for(unsigned j=0;j<3;j++){auto p=frame[i].xyz+2*j;axes[j]=int16_t(p[0]|uint16_t(p[1])<<8);sq+=int64_t(axes[j])*axes[j];}
    samples[i]++;
    for(int x:axes)if(x==-32768 || x==32767){capture::clipped[i]++;break;}
    if(sq*10000>=int64_t(15*16384)*(15*16384))continue;
    hits[i]++;
    capture::record(b,axes,i+1,k+1,frame[i].us+offset-c.start);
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
  if(strncmp(line,"BCEXP ",6))return false;
  unsigned address,rev,grp,slot,turns,mixed=0;long long start;char extra;
  int fields=sscanf(line+6,"%u %u %u %u %u %lld %u %c",&address,&rev,&grp,&slot,&turns,&start,&mixed,&extra);
  if(fields<6 || fields>7 || address!=id || mixed>1)return true;
  if(rev && (!bmi25::capture::rows||slot>=6||turns<1||turns>3000||!bmi25::nowReady()))return true;
  int64_t off;auto g=vl::calClock(off);auto lead=start-esp_timer_get_time()-off;
  if(rev && (grp!=g||!g||lead<100000||lead>15000000))return true;
  portENTER_CRITICAL(&bmi25::bwLock);bmi25::requested={rev,grp,slot,turns,start,mixed};portEXIT_CRITICAL(&bmi25::bwLock);
  return true;
}
bool capturePage(Out& o,unsigned now){return bmi25::capture::build(o,now);}
void thresholdReport(Out& o){
  using namespace bmi25;
  portENTER_CRITICAL(&bwLock);auto m=stats;auto t=radioTiming;auto cfg=requested;portEXIT_CRITICAL(&bwLock);
  add(o,",\"now\":%u,\"run\":%u,\"done\":%u,\"bad\":%u,\"radio\":[%u,%u,%u,%u,%u,%u,%u,%u],\"hits\":[%u,%u,%u,%u],\"air\":[",nowReady()?2:0,cfg.revision,roundNumber,bad,m.rev,m.rounds,m.formed,m.sent,m.failed,m.errors,m.total,m.hash,hits[0],hits[1],hits[2],hits[3]);
  for(unsigned i=0;i<8;i++)add(o,"%s%u",i?",":"",t.sent[i]);
  add(o,"]");
}
