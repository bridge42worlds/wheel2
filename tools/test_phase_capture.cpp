// Host integration for the actual phase gate, signed rows, masks, paging and batch selection.
#ifdef NDEBUG
#undef NDEBUG
#endif
#define BMI_CAL_AIR
#include <cassert>
#include <cstdio>
#include <algorithm>
using std::min;
using std::max;
#include "../firmware/prime_lab/rim_phase.h"
#include "../firmware/prime_lab/jsonout.h"
#include "../firmware/prime_lab/bmi_wheel.h"
#include "../firmware/prime_lab/bmi_pulse.h"
struct Storage {
  wheel::PulseCapture collector;
  unsigned traceRev,traceCount;
  wheel::PulseLog history[wheel::pulseLimit];
};
static Storage storage{}, *buffers=&storage;
static unsigned primeStats;
static bool prime_small(unsigned n,unsigned&){
  if(n<2)return false;
  for(unsigned d=2;d*d<=n;d++)if(n%d==0)return false;
  return true;
}
static unsigned millis(){return 100;}
static int64_t esp_timer_get_time(){return 10000;}
#include "../firmware/prime_lab/bmi_capture.h"
int main(){
  static capture::Row rows[capture::capacity];
  capture::rows=rows;
  // Verify ACK isolation, a retry, and that the trace precedes the final page.
  capture::reset(456,0,{1,16,1,24});
  storage.collector.closed=1;
  storage.traceRev=456;storage.traceCount=1;
  storage.history[0]={923,1201,2,16,15,0};
  wheel::PulseList list;
  list.clear({1,16,1,24});
  const int xyz[3]={5,-5,7};
  capture::record(list,xyz,1,1,99999,0);
  assert(list.batch.n==2);
  capture::finish(0);
  Out rowsOut{},trace{},again{},final{};
  assert(capture::build(rowsOut,500));
  capture::acknowledge(456,2,0);
  assert(capture::build(trace,501));
  assert(strstr(trace.b,"[923,1201,2,16,15,0,"));
  capture::acknowledge(456,2,0);
  assert(capture::build(again,680)&&!strcmp(trace.b,again.b));
  capture::acknowledge(456,capture::traceBase+2,0);
  assert(capture::build(final,690)&&strstr(final.b,"[1,16,1,24,1]"));
  capture::acknowledge(456,2,1);
  assert(capture::sealed);
  // Worst-case, four rows plus transport header must fit the UDP buffer.
  capture::reset(457,0,{1,20,1,24});
  storage.collector.closed=storage.traceCount=4;storage.traceRev=457;
  for(unsigned i=0;i<4;i++){
    auto& l=storage.history[i];memset(&l,255,sizeof l);
    for(auto& x:l.passes)x=0xfffff;
    l.tx.ok=l.late=0xfffff;
    for(auto& x:l.tx.fail)x=0xfffffff;
    l.closed=l.data=l.ready=l.rejected=63;
    l.started=1;l.requests=3;l.retries=183;
  }
  capture::finish(0);
  Out big{};add(big,"%0200u",0);
  assert(capture::build(big,900)&&!big.over&&big.n<1458);
  for(int mixed:{0,1}){
    capture::reset(123,mixed);
    wheel::Batch b{};
    b.mode=wheel::Mode::N1;
    for(unsigned i=0;i<15;i++){
      const int in[3]={-3001,2,-4},out[3]={13,0,17};
      bool selected=i%2==0;
      capture::record(b,selected?in:out,1,1,99999,selected?-750:750);
    }
    assert(b.n==8*(mixed?5:2));
    capture::finish(0);
    Out packet;
    add(packet,"{\"type\":\"bxyz\",\"fw\":\"bmi-cal-air4\",\"id\":22,\"mac\":\"ab\"");
    assert(capture::build(packet,500));
    add(packet,"}");
    assert(!packet.over);
    puts(packet.b);
    capture::acknowledge(123,16,1);
    assert(!capture::build(packet,800));
  }
}
