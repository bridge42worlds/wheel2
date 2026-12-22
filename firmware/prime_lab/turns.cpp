#include "turns.h"
#ifdef WHEEL_TURNS
#include "turn_math.h"
#include "prime_profile.h"
static PrimeStats diagnostic;
#include "esp_heap_caps.h"
namespace turns {
// FIFO task owns the producer. Generator task owns history and accumulated XYZ.
struct Event { int64_t t; uint32_t cid; uint32_t xyz[3]; };
struct Status { uint32_t cid, turns, groups, buffered, lastHits, error; uint64_t checked,hits; PrimeProfile<18> profile; };
static constexpr unsigned HISTORY=16384, CAP=200000;
static Event *history;
static uint32_t (*batch)[3];
static QueueHandle_t queue;
static portMUX_TYPE mux=portMUX_INITIALIZER_UNLOCKED;
static Status published{},local{};
static uint32_t wanted;
static uint16_t rate;
static int64_t prev,top,firstFrame;
static unsigned head,count;

bool init() {
  if (!history) history=(Event*)heap_caps_malloc(HISTORY*sizeof(Event),MALLOC_CAP_SPIRAM);
  if (!batch) batch=(uint32_t(*)[3])heap_caps_malloc(CAP*sizeof(*batch),MALLOC_CAP_SPIRAM);
  if (!queue) queue=xQueueCreate(256,sizeof(Event));
  return history && batch && queue;
}
void request(const GenConfig &c) {
  portENTER_CRITICAL(&mux);
  wanted=c.rb && c.run ? c.cid : 0;
  rate=c.ohz;
  if (wanted && published.cid!=wanted) published=Status{wanted};
  if (published.error || published.turns>=c.rr) wanted=0;
  portEXIT_CRITICAL(&mux);
}
uint32_t requested(uint16_t &hz) {
  portENTER_CRITICAL(&mux);
  hz=wanted ? rate : WHEEL_BATCH_HZ;
  auto id=wanted;
  portEXIT_CRITICAL(&mux);
  return id;
}
void fail(uint32_t cid,int code) {
  portENTER_CRITICAL(&mux);
  if (cid && cid==wanted && !published.error) {published.error=code; wanted=0;}
  portEXIT_CRITICAL(&mux);
}
static void put(const Event &e) {
  if (e.cid && xQueueSend(queue,&e,0)!=pdTRUE) fail(e.cid,1);
}
void sample(uint32_t cid,int64_t t,const int32_t *raw) {
  if (!cid) return;
  Event e{t,cid};
  for(int i=0;i<3;i++){
    if(raw[i]&3){ fail(cid,2); return; }
    e.xyz[i]=uint32_t(raw[i]>>2)&0x3ffffu;
  }
  put(e);
}
void mark(uint32_t cid,int64_t t) { if(t>0) put(Event{-t,cid}); }

static void window(const GenConfig &c, int64_t next, PrimeStats &stats, const volatile bool &cancel) {
  // Ignore a retrospective top dated before this run's first FIFO sample.
  if (!firstFrame || next<firstFrame) return;
  if (!prev || !top) { prev=top; top=next; return; }
  if(top<=prev || next<=top || next-top>2000000 || top-prev>2000000 ||
     (next-top)*2>3*(top-prev) || (top-prev)*2>3*(next-top)) {fail(c.cid,3);return;}
  int64_t a=boundary(prev,top,next,20*c.wo-c.wa);
  int64_t b=boundary(prev,top,next,20*c.wo+c.wa);
  prev=top;top=next;
  if(!count || firstFrame>a || history[(head+count-1)%HISTORY].t<b){fail(c.cid,4);return;}
  unsigned before=local.buffered;
  while(count && history[head].t<b){
    auto &e=history[head];
    if(e.t>=a) {
      if(local.buffered>=CAP){fail(c.cid,5);return;}
      memcpy(batch[local.buffered++],e.xyz,sizeof e.xyz);
    }
    head=(head+1)%HISTORY;--count;
  }
  if(before==local.buffered){fail(c.cid,6);return;}
  ++local.turns;
  if(!close_group(local.turns,c.rb,c.rr)) return;
  local.lastHits=0;
  for(unsigned i=0;i<local.buffered && !cancel;++i) {
    for(auto v:batch[i]) {
      const bool hit=prime_small(v,stats);
      local.profile.observe(v,hit,diagnostic,c.nbh);
      if(hit) ++local.lastHits;
      ++local.checked;
    }
    if((i&2047)==2047) vTaskDelay(1);
  }
  if(cancel) return;
  local.hits+=local.lastHits;
  ++local.groups;
  local.buffered=0;
}
void consume(const GenConfig &c,PrimeStats &stats,const volatile bool &cancel) {
  if(local.cid!=c.cid){local=Status{c.cid};prev=top=firstFrame=head=count=0;}
  portENTER_CRITICAL(&mux);
  bool idle=published.error || local.turns>=c.rr || wanted!=c.cid;
  portEXIT_CRITICAL(&mux);
  if(idle){vTaskDelay(pdMS_TO_TICKS(20));return;}
  Event e;
  if(!xQueueReceive(queue,&e,pdMS_TO_TICKS(10)) || e.cid!=c.cid) return;
  if(e.t>0){
    if(!firstFrame) firstFrame=e.t;
    if(count && e.t<=history[(head+count-1)%HISTORY].t){fail(c.cid,10);return;}
    if(count==HISTORY) {fail(c.cid,7);return;}
    history[(head+count++)%HISTORY]=e;
    return;
  }
  window(c,-e.t,stats,cancel);
  portENTER_CRITICAL(&mux);
  if(wanted==c.cid && !published.error){
    published=local;
    if(local.turns==c.rr) wanted=0;
  }
  portEXIT_CRITICAL(&mux);
}
void telemetry(Out &out,const GenConfig &c) {
  portENTER_CRITICAL(&mux);
  Status s=published;
  portEXIT_CRITICAL(&mux);
  add(out,",\"turns\":{\"cid\":%u,\"rb\":%u,\"rr\":%u,\"wa\":%u,\"wo\":%d,\"ohz\":%u,"
          "\"done\":%u,\"groups\":%u,\"pendingXYZ\":%u,\"checked\":%llu,\"hits\":%llu,\"lastHits\":%u,\"error\":%u",
          s.cid,c.rb,c.rr,c.wa,c.wo,c.ohz,s.turns,s.groups,s.buffered*3,s.checked,s.hits,s.lastHits,s.error);
  s.profile.emit(out);
  add(out,"}");
}
}
#endif
