// Host integration for the actual phase gate, signed rows, masks, paging and batch selection.
#include <cassert>
#include <cstdio>
#include <algorithm>
using std::min;
using std::max;
#include "../firmware/prime_lab/rim_phase.h"
#include "../firmware/prime_lab/jsonout.h"
#include "../firmware/prime_lab/bmi_wheel.h"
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
