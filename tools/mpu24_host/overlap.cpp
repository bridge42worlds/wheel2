#include "wire_model.h"
#include "../../firmware/prime_lab/adjacent_gates.h"
int main(int argc,char** argv){
  const unsigned period=argc>1?unsigned(std::strtoul(argv[1],nullptr,10)):810811;
  if(period!=810811 && period!=827264) return 2;
  for(int delay:{40,120,240,400}){
    overhead=delay;
    for(unsigned test:{14,15,16,17,0,1,18}){
      if(period==827264 && test!=18) continue;
      unsigned a=test>1?test:18;
      GateAudit audit;
      int good=0,peak=0,ovf=0,late=0,under=0,full=0;
      for(int t=0;t<240;t++){
        now=2LL*(4294800000LL+int64_t(t)*period);
        BenchSensor m[4]={};
        SimWindow w[4]={};
        for(int i=0;i<4;i++)m[i].phase=(t*37+i*61)%250;
        adjacentGates(m,w,micros(),a,period,audit,test>1?2:test);
        int ok=0;
        for(int i=0;i<4;i++){
          auto& x=m[i];
          peak=std::max(peak,x.peak);
          ovf+=x.overflow;under+=x.under;
          late+=w[i].late>500 || abs(int(w[i].width)-int((period*a+180)/360))>500;
          int frames=int(w[i].n)+x.bytes/6;
          if(!x.active && !x.overflow && !x.under && !w[i].err && x.bytes%6==0 &&
             frames>=int(w[i].width/125) && frames<=int((w[i].width+124)/125))++ok;
        }
        full+=ok==4;good+=ok;
      }
      printf("%d %u %s ok=%d/960 groups=%d peak=%d ovf=%d under=%d late=%d overlap=%d..%d\n",
             delay,a,test==0?"old":test==1?"larger":"planned",good,full,peak,ovf,under,late,audit.minOverlap,audit.maxOverlap);
      if(delay<=240 && test>=14 && (good!=960 || peak>=512 || audit.extraGap)) return 1;
      if(test==18 && delay<=240 && (audit.minOverlap<6700 || peak!=492)) return 1;
    }
  }
}
