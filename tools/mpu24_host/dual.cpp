#include "fifo_model.h"

namespace {
struct Stats {
  unsigned windows=0, frames=0, peak=0, drain=0, low=999, high=0;
  int32_t overlap=1000000, gap=1000000;
};
void run(unsigned period,unsigned overhead,Stats& stat){
  const uint32_t width=(period+10)/20; // 18 degrees
  static constexpr unsigned pitch10[]={120,120,150,178,178,134,171,154};
  for(unsigned turn=0;turn<240;turn++){
    uint32_t entry[4]={0xffff9000u + period*turn};
    unsigned order[4];
    mdual::Window w[4];
    for(unsigned i=0;i<4;i++){
      order[i]=(turn+(turn&4 ? 3 : 1)*i)%4;
      if(i)entry[i]=entry[i-1]+(period*pitch10[(turn+i)%8]+1800)/3600;
    }
    for(unsigned i=0;i<2;i++){
      Bus bus(entry[0]-15000,overhead);
      if(!overhead)bus.jitterSeed=1+2*turn+i;
      unsigned a=order[i],b=order[i+2];
      for(unsigned ch:{a,b}){
        Sensor& f=bus.s[ch];
        f.period=248+2*((turn+ch)%3);
        f.phase=1+(turn*71+ch*43)%f.period;
      }
      CHECK(mdual::pair(bus,a,b,entry[i],entry[i+2],width,w[i],w[i+2]));
      stat.gap=std::min(stat.gap,int32_t(entry[i+2]-bus.firstDone));
      stat.drain=std::max(stat.drain,bus.now()-(entry[i+2]+width));
      for(unsigned k:{i,i+2}){
        unsigned ch=order[k];
        const Sensor& f=bus.s[ch];
        const auto& win=w[k];
        CHECK(!win.fault && win.start-entry[k]<=500);
        CHECK(std::abs(int32_t(win.elapsed-width))<=(overhead ? 1 : 361));
        CHECK(!f.overflow && !f.underflow && !f.active && !f.count());
        CHECK(win.frames==f.generated && win.reads>=5 && win.peak<=f.peak);
        for(unsigned j=0;j<win.frames*3;j++)
          CHECK((win.data[2*j]+256*win.data[2*j+1])==word(ch,j/3,j%3));
        ++stat.windows;
        stat.frames+=win.frames;
        stat.low=std::min(win.frames,stat.low);
        stat.high=std::max(win.frames,stat.high);
        stat.peak=std::max(f.peak,stat.peak);
      }
    }
    for(unsigned i=1;i<4;i++)
      stat.overlap=std::min(stat.overlap,int32_t(w[i-1].start+w[i-1].elapsed-w[i].start));
  }
}
void reject(Fault mode,unsigned why,unsigned delay=100,unsigned tick=250,
            unsigned width=41379,unsigned gap=68000,unsigned badCh=0){
  Bus bus(10000,delay);
  bus.badCh=badCh;
  bus.s[badCh].period=tick;
  bus.fault=mode;
  mdual::Window a{},b{};
  CHECK(!mdual::pair(bus,0,2,25000,25000+gap,width,a,b));
  auto& bad=badCh ? b : a;
  CHECK(bad.fault==why && !bad.frames);
  CHECK(!bus.s[0].active && !bus.s[2].active);
  if(mode==Hang)CHECK(bus.s[badCh].overflow);
}
} // namespace

int main(){
  for(unsigned delay:{40u,120u,240u,400u,0u}){
    Stats stat;
    run(810811,delay,stat); // 74 rpm
    run(827586,delay,stat); // 72.5 rpm
    CHECK(stat.windows==1920 && stat.gap>0 && stat.overlap>0);
    if(delay)std::printf("overhead=%uus  ",delay);
    else std::printf("overhead=40..400us  ");
    std::printf("windows=%u  frames=%u (%u..%u)  peak=%uB"
                "  drain<=%uus  idle>=%dus  overlap>=%dus\n",
                stat.windows,stat.frames,stat.low,stat.high,stat.peak,
                stat.drain,stat.gap,stat.overlap);
  }
  reject(OK,mdual::BadPlan,100,250,41379,41378);
  reject(OK,mdual::GateTiming,100,250,41379,42000,2);
  reject(OK,mdual::BadPlan,100,250,56001);
  reject(Stale,mdual::TailFormat);
  reject(ShortLead,mdual::ShortLead);
  reject(NackBurst,mdual::BusFailure);
  reject(NackBurst,mdual::BusFailure,100,250,41379,68000,2);
  reject(Timeout,mdual::BusFailure);
  reject(OverflowLatch,mdual::Overflow);
  reject(TornTail,mdual::TailFormat);
  reject(ExtraFrame,mdual::TailFormat);
  reject(Hang,mdual::Overflow);
  reject(DelayedClose,mdual::GateTiming);
  reject(StoppedClock,mdual::BusFailure);
  reject(SensorReset,mdual::BusFailure);
  reject(OK,mdual::GateTiming,500);
  reject(OK,mdual::FrameCount,100,260);
  reject(OK,mdual::CapacityExceeded,40,246,56000);
  std::puts("MPU6500 dual capture: byte order, repeated pairs, clock wrap and fault rejection OK");
}
