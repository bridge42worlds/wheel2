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
    if(r.busy&&!fifo[i].empty())r.successor(fifo[i].front());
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
      if(loss>=6&&loss<11&&p.turn==3&&p.kind==CLOSED&&p.src==loss-6)continue;
      if(loss==11&&p.turn==3&&p.kind==START)continue;
      if(loss==12&&p.kind==START&&ms<radios[5].base-14)continue;
      if(loss==13&&p.kind==DATA&&p.stamp<39)continue;
      if(loss==14&&p.kind==READY&&p.stamp<222)continue;
      if(loss==15&&p.kind==DATA&&p.src==2&&j==4)continue;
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
        assert(!c.bad);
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
static void txChecks(){
  pulse_tx::Tracker tracker;
  unsigned gen=tracker.begin();
  unsigned a=pulse_tx::tag(gen,AIR,19);
  tracker.complete(a,pulse_tx::COUNT);
  assert(!tracker.snapshot(2).ok);
  tracker.complete(a,pulse_tx::COUNT);
  assert(tracker.snapshot(2).ok==(1u<<19));
  for(unsigned i=1;i<pulse_tx::COUNT;i++){
    auto why=pulse_tx::Failure(i);
    tracker.complete(pulse_tx::tag(gen,READY,0),why);
    tracker.complete(pulse_tx::tag(gen,AIR,i),why);
    assert(tracker.snapshot(2).fail[i]==(pulse_tx::service(READY)|(1u<<i)));
  }
  auto next=tracker.begin();
  tracker.complete(a,pulse_tx::COUNT);
  assert(!tracker.snapshot(1).ok);
  tracker.complete(pulse_tx::tag(next,AIR,0),pulse_tx::COUNT);
  assert(tracker.snapshot(1).ok==1);

  for(auto loss:{0,1,3,12,13,14,15}){
    clear({1,16,0,24});
    for(unsigned i=0;i<6;i++){
      cells[i].list(1).push(11+i);
      cells[i].publish(10,12,i,1,0,[&](const Batch& b){post(i,b);return true;});
    }
    for(unsigned ms=10;ms<2000;ms++)step(ms,loss);
    for(auto& r:radios){
      auto &l=r.log;
      assert(l.started && l.closed);
      if(loss==15){
        assert(l.flags==12 && !l.queued && !l.heard);
        if(r.slot==4)assert(l.data==59 && l.requests==3);
        else assert(l.ready==47);
        continue;
      }
      assert(l.ready==63 && l.data==63 && l.queued==16 && !l.flags);
      for(unsigned i=0;i<6;i++)
        assert(l.passes[i]==(loss==3&&r.slot==4&&i==2?65534u:65535u));
      if(loss==1&&r.slot==4)assert(l.requests && l.requests<=3);
      if(loss==1&&r.slot==2)assert(l.retries);
      if(loss==13)assert(!l.requests);
    }
    if(loss!=15)assert(starts.at(1).size()==16);
  }
  puts("Pulse diagnostics, duplicate START/DATA/READY, permanent loss and repair passed");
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
// Offline gate replay. Input is time-sorted, with explicit outside markers
// inferred by the adapter where the archive only logged in-sector samples.
static void gateReplay(const char* path,unsigned loss=0){
  clear({1,16,0,24});
  FILE* f=fopen(path,"r");assert(f);
  unsigned at,entries=0,assigned=0,selected=0;
  int next=fscanf(f,"%u",&at);
  for(unsigned ms=0;ms<62500;ms++){
    while(next==1&&at==ms){
      unsigned i,j,n;int angle;
      assert(fscanf(f,"%u %u %d %u",&i,&j,&angle,&n)==4);
      assert(i<6&&j<4&&n<=3);
      auto& c=cells[i];
      auto s=c.sample(j,angle,ms);
      if(angle>=-750&&angle<750){
        entries++;
        if(s)assigned++;
      }
      for(unsigned k=0;k<n;k++){
        unsigned v;assert(fscanf(f,"%u",&v)==1);
        if(s){c.list(s).push(v);selected++;}
      }
      next=fscanf(f,"%u",&at);
    }
    for(unsigned i=0;i<6;i++){
      auto& c=cells[i];
      if(c.ready(ms))c.publish(ms,5,i,1,0,[&](const Batch& b){post(i,b);return true;});
    }
    step(ms,loss);
  }
  assert(next==EOF);fclose(f);
  unsigned common=cells[0].closed;
  for(auto& c:cells)common=min(common,c.closed);
  printf("replay: gate rows %u, assigned %u, selected %u, common %u, AIR %u\n",
         entries,assigned,selected,common,airCount);
  for(int i=0;i<6;i++)printf("slot %d: closed %u, confirmed %u\n",i,cells[i].closed,radios[i].confirmed);
  const unsigned expected=common-unsigned(loss!=0);
  assert(!loss||(!starts.count(3)&&starts.count(4)));
  assert(common>=65&&starts.size()==expected&&airCount==expected*6*16);
  for(auto& r:radios)assert(r.confirmed==expected);
  for(auto& s:starts)assert(s.second.size()==16);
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
    if(i!=3)c.sample(i,750,105+i*200);
  }
  assert(!c.ready(670));
  assert(c.sample(0,-749,920)==2);
  c.list(2).push(31);
  assert(c.sample(3,750,921)==0&&c.ready(921));
  c.publish(921,1,0,1,0,[](const Batch& b){return b.n==4;});
  assert(!c.bad&&c.list(2).batch.n==1&&c.list(2).batch.v[0]==31);
  c.sample(0,36000,930);
  assert(c.invalid[1]&&!c.ready(3000));
}
static void recovery(){
  // Recorded third pass on 28/4. The out-of-sector frame at 2062
  // is inferred from the gap in the signed XYZ journal.
  clear({1,16,0,24});
  auto& c=cells[5];
  for(unsigned i=0;i<4;i++){
    c.sample(i,-1200,2010);
    assert(c.sample(i,-732,2038)==1);
    c.list(1).push(7+i);
    c.sample(i,-82,2054);
    c.sample(i,i==3?-850:800,2062);
  }
  assert(!c.ready(2062)&&c.sample(3,-549,2070)==1);
  c.list(1).push(23);
  for(unsigned i=0;i<4;i++)c.sample(i,1100,2120);
  assert(c.ready(2120)&&c.merged==1);
  c.publish(2120,1,5,1,0,[](const Batch& b){
    assert(b.valid&&b.n==5&&b.v[4]==23&&b.turn==1);return true;
  });
  assert(c.sample(3,100,2190)==0&&c.ignored==1);
  assert(c.sample(3,-400,2936)==2);
  c.reset({30,1,0,24});
  c.sample(2,36000,23000);
  c.publish(30000,3,0,1,0,[](const Batch& b){assert(!b.valid);return true;});
  c.publish(60000,3,0,1,0,[](const Batch& b){assert(b.valid);return true;});
  assert(c.bad==1);
}
// One bad cell must not shift any of the subsequent local sequence numbers.
static void damagedTurn(unsigned kind,unsigned slot,unsigned span){
  clear({span,16,0,24});
  const unsigned end=span*6*900;
  for(unsigned ms=1;ms<=end+1800;ms++){
    if(ms<=end && ms%5==0)for(unsigned i=0;i<6;i++){
      auto& c=cells[i];
      unsigned turn=(ms-1)/900+1,dt=(ms-1)%900;
      bool glitch=i==slot&&turn==2*span;
      if(glitch&&kind==4&&dt>=80&&dt<155)continue;
      c.frame(ms,900000);
      for(unsigned j=0;j<4;j++){
        int angle=int(remainder((int(dt)-120-int(i*4+j)*20)/900.,1.)*36000);
        if(glitch&&j==0&&kind==1)angle=1200; // one complete missing passage
        if(glitch&&j==0&&kind==2&&dt==119)angle=36000;
        unsigned s=c.sample(j,angle,ms);
        if(s){
          assert(s==(turn-1)/span+1);
          if(dt%15==4)c.list(s).push(turn*100+4*i+j);
        }
      }
      if(c.ready(ms))c.publish(ms,43,i,1,0,[&](const Batch& b){
        if(b.turn==2&&i==slot){
          if(kind==3)return false;
          assert(!b.valid);
        }else assert(b.valid);
        post(i,b);return true;
      });
    }
    step(ms);
  }
  assert(!starts.count(2));
  for(unsigned j:{1,3,4,5,6})assert(starts.at(j).size()==16);
  for(unsigned i=0;i<6;i++){
    assert(cells[i].closed==6&&cells[i].bad==unsigned(i==slot));
    assert(radios[i].confirmed==5);
  }
}
int main(int argc,char** argv){
  if(argc==3&&!strcmp(argv[1],"--gates")){
    gateReplay(argv[2]);
    for(unsigned i=0;i<6;i++){
      printf("Dropping all %s packets from slot %u in cycle 3\n",i==5?"START":"CLOSED",i);
      gateReplay(argv[2],6+i);
    }
    return 0;
  }
  edges();recovery();txChecks();
  for(unsigned k=1;k<=4;k++)for(unsigned slot:{0,3,5})for(unsigned n:{1,2,5})
    damagedTurn(k,slot,n);
  puts("36 isolated fault cases passed");
  for(unsigned n:{1,2,5,10,30,60})stream({n,16,0,24});
  for(int loss=0;loss<=5;loss++)run({1,16,0,24},loss);
  run({1,1,0,12},0,0);run({1,20,1,24},0,3);
  run({60,20,0,32},0,2163);run({60,16,0,24},0,2164);
  run({30,4,1,16},0,1800);
  for(int i=1;i<argc;i++)replay(argv[i]);
  puts("Pulse checks passed");
}
