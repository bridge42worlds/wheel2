// Compare ideal independent bus timelines, using the same 400 kHz FIFO model.
// Times for the two independent tasks start at the same epoch. No CPU contention.
#include "wire_model.h"
#include "../../firmware/prime_lab/adjacent_gates.h"
#include "../../firmware/prime_lab/independent_pair.h"
static void pairedBus(BenchSensor* m,SimWindow* w,uint32_t due,unsigned period,int first){
  const unsigned width=(period*18+180)/360;
  const bool slow=period==827264;
  uint8_t data[492];
  auto target=[&](int i){return due+(period*i+12)/24;};
  auto open=[&](int i){
    untilSlot(target(i));
    m[i].writeReg(0x23,8);
    w[i].start=micros();
    w[i].late=w[i].start-target(i);
  };
  auto close=[&](int i){
    untilSlot(target(i)+width);
    m[i].writeReg(0x23,0);
    w[i].width=micros()-w[i].start;
  };
  auto read=[&](int i,int len){
    if(!m[i].readReg(0x74,data,len)) ++w[i].err;
    w[i].n+=len/6;
  };
  auto primeFIFO=[&](int i){
    untilSlot(w[i].start+900);
    if(!m[i].readReg(0x72,data,2) || data[0]*256+data[1]<18) ++w[i].err;
  };
  for(int i=first;i<=first+1;i++){
    open(i);
    if(i==first){
      primeFIFO(i);
      for(int k=0;k<3;k++)read(i,slow?474:456);
    }else{
      read(first,slow?72:90);
      read(i,slow?186:162);
      close(first);
      for(int k=0;k<3;k++)read(i,slow?492:480);
      close(i);
    }
  }
}
int main(){
  for(unsigned period:{810811u,827264u})for(int delay:{40,120,240,400})for(int stride:{0,1,2}){
    for(unsigned angle:{14,15,16,17,18}){
    if(angle!=18 && (stride!=2 || period!=810811))continue;
    overhead=delay;
    int good=0,peak=0,late=0,errors=0;
    for(int t=0;t<240;t++){
      BenchSensor m[4]={};SimWindow w[4]={};GateAudit audit;
      for(int i=0;i<4;i++)m[i].phase=(t*37+i*61)%250;
      const int64_t epoch=2LL*(4294800000LL+int64_t(t)*period);
      now=epoch;
      if(!stride) adjacentGates(m,w,micros(),18,period,audit);
      else for(int bus=0;bus<2;bus++){
        now=epoch;
        if(stride==2) independentPair(m,w,bus,micros(),period,angle);
        else pairedBus(m,w,micros(),period,2*bus);
      }
      for(int i=0;i<4;i++){
        auto& x=m[i];auto& y=w[i];
        peak=std::max(peak,x.peak);
        const bool timing=y.late>500 || abs(int(y.width)-int((period*angle+180)/360))>500;
        late+=timing;
        const unsigned n=y.n+x.bytes/6;
        bool bad=x.active || x.overflow || x.under || y.err || x.bytes%6 ||
                 n<y.width/125 || n>(y.width+124)/125;
        errors+=bad;
        good+=!bad && !timing;
      }
    }
    printf("%u %d %u %s good=%d peak=%d late=%d errors=%d\n",period,delay,angle,
        stride==0?"serial":stride==1?"AABB":"ABAB",good,peak,late,errors);
    if(stride==2 && good!=960)return 1;
    }
  }
}
