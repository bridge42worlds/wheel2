// Offline harness. No Wi-Fi, hardware or drive access.
// c++ -std=c++17 -O2 tools/test_bmi_pulse.cpp -o build/test_bmi_pulse
#ifdef NDEBUG
#undef NDEBUG
#endif
#define BMI_CAL_AIR
#include "bmi_mock.h"
#include "../firmware/prime_lab/bmi_wheel.h"
#include "../firmware/prime_lab/bmi_pulse.h"
#include <vector>
#include <set>
#include <map>
#include <queue>
using namespace wheel;
using Words=std::vector<unsigned>;
struct Event {unsigned time;Packet packet;};
static PulseCapture cells[6];
static PulseRadio radios[6];
static std::queue<Batch> fifo[6];
static std::map<unsigned,Words> tables[6];
static std::map<unsigned,std::set<unsigned>> starts;
static unsigned airCount;
static std::queue<Event> network;
static void clear(PulseConfig cfg){
  memset(radios,0,sizeof radios);
  starts.clear();airCount=0;network={};
  for(int i=0;i<6;i++){cells[i].reset(cfg);tables[i].clear();fifo[i]={};}
}
static void step(unsigned ms,int loss=0){
  for(int i=0;i<6;i++){
    auto& r=radios[i];
    if(!r.busy&&!fifo[i].empty()){
      r.feed(fifo[i].front());fifo[i].pop();
    }
    r.now=ms;
  }
  while(!network.empty()&&network.front().time<=ms){
    auto& p=network.front().packet;
    for(unsigned j=0;j<6;j++){
      if(loss==1&&p.kind==DATA&&p.src==2&&j==4&&p.stamp<100)continue;
      if(loss==2&&p.kind==READY&&p.src==2&&j==4)continue;
      if(loss==3&&p.kind==AIR&&p.src==2&&j==4&&p.stamp==238)continue;
      if(loss==4&&p.kind==CLOSED&&p.src==1)continue;
      if(loss==5&&p.kind==START&&j==0&&ms<radios[5].base-23)continue;
      radios[j].input(p,p.size(),ms);
    }
    network.pop();
  }
  for(auto& r:radios){
    Packet p{};
    if(!r.poll(ms,p))continue;
    if(p.kind==AIR){
      assert(r.ready==63&&ms>=r.log.close);
      airCount++;
      Words expected;
      std::set<unsigned> seen;
      for(auto& tab:tables)for(auto v:tab.at(p.turn))
        if(!r.cfg.unique||seen.insert(v).second)expected.push_back(v);
      assert(p.total==expected.size());
      for(unsigned j=0;j<p.n;j++)assert(expected.at(p.part*nowChunk+j)==p.v[j]);
      if(!p.part)starts[p.turn].insert(ms);
    }
    r.result(p,true);
    network.push({ms+1,p});
  }
}
static void post(unsigned i, const Batch& b){
  assert(fifo[i].empty());
  fifo[i].push(b);
  tables[i][b.turn]=Words(b.v,b.v+b.n);
}
static void stream(PulseConfig cfg){
  clear(cfg);
  double phase=.018;
  const unsigned end=cfg.span>=30?cfg.span*2000+20:cfg.span*4500+100;
  unsigned overlap=0;
  for(unsigned ms=1;ms<=end+2200;ms++){
    if(ms<=end&&ms%8==1){
      phase+=8./(887+16*sin(ms*.0009));
      for(unsigned i=0;i<6;i++){
        auto& c=cells[i];
        auto close=[&](){
          if(c.ready(ms))c.publish(ms,11,i,1,0,[&](const Batch& b){post(i,b);return true;});
        };
        if(cfg.span>=30)close();
        for(unsigned j=0;j<4;j++){
          int angle=int(remainder(phase-(i*4+j)/24.,1.)*36000);
          unsigned s=c.sample(j,angle,ms);
          if(s&&angle>=-750&&angle<750){
            if(radios[i].busy)overlap++;
            if(ms%24==1)c.list(s).push((i+1)*100+j);
          }
        }
        if(cfg.span<30)close();
        assert(!c.fault);
      }
    }
    step(ms);
  }
  unsigned n=cells[0].closed;
  for(auto& c:cells)n=min(n,c.closed);
  assert(n>=2 && starts.size()==n && overlap);
  for(auto& r:radios)assert(r.confirmed==n);
  for(auto& s:starts)assert(s.second.size()==cfg.passes);
  printf("span %u, %u complete cycles, %u AIR packets, %u overlapped samples\n",cfg.span,n,airCount,overlap);
}
static void run(PulseConfig cfg,int loss=0,unsigned n=2){
  clear(cfg);
  for(unsigned i=0;i<6;i++){
    auto& l=cells[i].list(1);
    for(unsigned j=0;j<n;j++)l.push(17+j%1000);
    cells[i].publish(10,12,i,1,0,[&](const Batch& b){post(i,b);return true;});
  }
  for(unsigned ms=10;ms<=14000;ms++)step(ms,loss);
  if(loss==4){assert(!airCount);return;}
  for(auto& r:radios){
    assert(!r.busy);
    if(n>nowLimit){assert(!airCount&&(r.log.flags&1));continue;}
    if(loss==2){assert(r.log.queued==(r.slot==4?0:cfg.passes));assert(!r.confirmed);continue;}
    assert(r.sent==1&&r.log.queued==cfg.passes);
    assert(r.log.heard==cfg.passes-unsigned(loss==3&&r.slot==4));
    assert(r.total==(cfg.unique?min(n,1000u):n*6));
    assert(starts.at(1).size()==cfg.passes);
  }
}
static void replay(const char* file){
  clear({1,16,0,24});
  auto f=fopen(file,"r");assert(f);
  unsigned k=0,ms=10;
  for(;;){
    for(unsigned i=0;i<6;i++){
      unsigned n;
      if(fscanf(f,"%u",&n)!=1){
        assert(i==0&&k&&airCount==k*6*16);
        for(auto& r:radios)assert(r.confirmed==k);
        printf("%u replayed tables, %u AIR packets, zero list mismatches\n",k,airCount);
        fclose(f);return;
      }
      for(unsigned j=0;j<n;j++){unsigned v;assert(fscanf(f,"%u",&v)==1);cells[i].list(k+1).push(v);}
      cells[i].publish(ms,23,i,1,0,[&](const Batch& b){post(i,b);return true;});
    }
    k++;
    for(unsigned end=ms+880;ms<end;ms++)step(ms);
  }
}
static void edges(){
  clear({1,16,0,24});
  auto& c=cells[0];
  // Already inside at the epoch. A truncated passage cannot close a cycle.
  assert(c.sample(0,200,1)==0);
  for(unsigned i=0;i<4;i++)assert(!c.sample(i,800,10));
  for(unsigned i=0;i<4;i++){
    assert(c.sample(i,-750,50+i*200)==1);
    c.list(1).push(5+i);
    if(i!=3)c.sample(i,750,80+i*200);
  }
  assert(!c.ready(670));
  assert(c.sample(0,-749,920)==2);
  c.list(2).push(31);
  assert(c.sample(3,750,921)==0&&c.ready(921));
  c.publish(921,1,0,1,0,[](const Batch& b){return b.n==4;});
  assert(!c.fault&&c.list(2).batch.n==1&&c.list(2).batch.v[0]==31);
  c.sample(0,36000,930);
  assert(c.fault&&!c.ready(3000));
}
int main(int argc,char** argv){
  edges();
  for(unsigned n:{1,2,5,10,30,60})stream({n,16,0,24});
  for(int loss=0;loss<=5;loss++)run({1,16,0,24},loss);
  run({1,1,0,12},0,0);run({1,20,1,24},0,3);
  run({60,20,0,32},0,2163);run({60,16,0,24},0,2164);
  run({30,4,1,16},0,1800);
  for(int i=1;i<argc;i++)replay(argv[i]);
  puts("Pulse checks passed");
}
