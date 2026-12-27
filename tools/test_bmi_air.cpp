#ifdef NDEBUG
#undef NDEBUG // Host checks and input parsing must run even with Zig -O2.
#endif
#include "bmi_mock.h"
#include "../firmware/prime_lab/bmi_wheel.h"
#include <queue>
#include <random>
using namespace wheel; static PrimeStats bmiChecks;
struct Event {unsigned at,src; Packet p;};
static void testStarts(){
  Radio master{},peer{};
  Batch b{42,1000,810811,2,5,0};
  b.valid=true;
  b.push(7);
  master.feed(b);
  b.slot=0;b.at=324;b.v[0]=13;
  peer.feed(b);
  Packet start{};
  for(unsigned dt:{0u,5u,10u}){
    assert(master.poll(1000+dt,start)&&start.kind==START);
    if(dt==10)peer.input(start,start.size(),1002+dt);
  }
  assert(peer.turn==1 && peer.base==1002 && peer.length[0]==1);
  peer.input(start,start.size(),1014);
  assert(peer.rounds==1);
  // Drop all STARTs for turn 2, and lose the local capture for turn 3.
  start.turn=3;
  peer.input(start,start.size(),2634);
  assert(peer.rounds==3 && peer.startGaps==1 && peer.late==1 && !peer.length[0]);
  Packet p{};
  for(unsigned t=2634;t<3434;t++)
    assert(!peer.poll(t,p) || p.kind!=DATA);
  assert(peer.failed==3 && !peer.sent);
  // A new valid batch restores the exchange without restarting the profile.
  b.at=2757;b.turn=5;b.v[0]=17;peer.feed(b);
  start.turn=4;peer.input(start,start.size(),3445);
  assert(peer.poll(3450,p)&&p.kind==DATA&&p.v[0]==17);
  start.turn=3;peer.input(start,start.size(),3451);
  assert(peer.turn==4 && peer.startGaps==1);
  peer.sentBits[0]=peer.heardBits[0]=1;
  start.turn=258;peer.input(start,start.size(),210000);
  assert(!(peer.sentBits[0]&1) && !(peer.heardBits[0]&1));
}
static void test(unsigned rate,unsigned loss,unsigned hits,unsigned rpm,Mode mode=Mode::U1,unsigned seed=544){
  static Radio r[6];
  for(auto& a:r)a=Radio{};
  std::mt19937 rand(seed);
  unsigned period=60000000/rpm,wire=0,peak=0,peakTx=0,ok=0,heard=0;
  std::queue<Event> q;
  unsigned start=1000;
  for(unsigned n=1;n<=240;n++){
    unsigned end=1000+n*period/1000;
    for(unsigned i=0;i<6;i++){
      Batch b{42,start-(5-i)*period/6000,period,n+1,i,0};
      b.valid=true;b.mode=mode;
      unsigned count=hits+rand()%31;
      for(unsigned j=0;j<count;j++){
        unsigned v=rand()%8192;
        while(!prime_small(v,bmiChecks))v++;
        b.push(v);
      }
      r[i].feed(b);
    }
    unsigned sent[6],confirmed[6];for(int i=0;i<6;i++){sent[i]=r[i].sent;confirmed[i]=r[i].confirmed;}
    for(unsigned t=start;t<end;t++){
      while(!q.empty()&&q.front().at<=t){
        auto& e=q.front();
        for(int i=0;i<6;i++)if(i!=e.src&&rand()%1000>=loss)
          r[i].input(e.p,e.p.size(),t);
        q.pop();
      }
      for(unsigned i=0;i<6;i++){
        r[i].timing(t);
        Packet p{};
        if(!r[i].poll(t,p))continue;
        if(individual(mode))assert(p.kind==DATA || p.kind==START);
        if(p.kind==AIR){
          for(unsigned j=0;j<p.n;j++){
            unsigned k=j+r[i].width()*p.part,s=0;
            while(k>=r[s].latest.n){k-=r[s].latest.n;s++;assert(s<6);}
            assert(p.v[j]==r[s].latest.v[k]);
          }
        }
        // UDP uses two hops, ESP-NOW one. Both model a fixed 0.5 ms overhead.
        unsigned payload=individual(mode)?DATA:AIR;
        if(p.kind==payload)peakTx=std::max(peakTx,t-start);
        wire=std::max(wire,t*1000)+500+(usesNow(mode)?8:16)*(p.size()+76)/rate;
        unsigned delivery=(wire+999)/1000;
        if(p.kind==payload)peak=std::max(peak,delivery-start);
        q.push({delivery,i,p});
        r[i].result(p,true);
      }
    }
    bool complete=true,allHeard=true;
    for(auto& a:r){
      unsigned old=sent[&a-r],h=confirmed[&a-r];
      a.finish();complete&=a.sent>old;allHeard&=a.confirmed>h;
    }
    ok+=complete;heard+=allHeard;
    start=end;
  }
  fprintf(stderr,"%s seed %u %u rpm %u Mbps %u/1000 loss %u..%u primes: sent %u heard %u peak %u/%u ms\n",name(mode),seed,rpm,rate,loss,hits,hits+30,ok,heard,peakTx,peak);
  if(rate>=6&&!loss&&(mode!=Mode::U1||hits<=600))
    assert(ok==240&&heard==(individual(mode)?0:240)&&peak<period/1000);
}
static void replay(){
  const char *trace=getenv("BMI_AIR_TRACE");
  FILE *log=trace?fopen(trace,"wb"):nullptr;
  if(trace)assert(log);
  static Radio r[6];
  std::queue<Event> q;
  unsigned next=0,wire=0,peak=0,events=0;
  for(unsigned t=0;t<205000;t++){
    if(!next&&events<1446)assert(scanf("%u",&next)==1);
    if(next==t&&next){
      Batch b{}; b.rev=45;b.at=t;b.period=810811;
      b.valid=true;
      assert(scanf("%u%u%u",&b.slot,&b.turn,&b.n)==3&&b.n<=limit);
      for(unsigned j=0;j<b.n;j++)assert(scanf("%hu",&b.v[j])==1);
      r[b.slot].feed(b);next=0;events++;
    }
    while(!q.empty()&&q.front().at<=t){
      auto& e=q.front();
      for(unsigned i=0;i<6;i++)if(i!=e.src)r[i].input(e.p,e.p.size(),t);
      q.pop();
    }
    for(unsigned i=0;i<6;i++){
      r[i].timing(t);
      Packet p{};
      if(!r[i].poll(t,p))continue;
      wire=std::max(wire,t*1000)+500+16*(p.size()+76)/6;
      unsigned delivery=(wire+999)/1000;
      if(log){
        unsigned bytes=p.size();
        assert(fwrite(&delivery,4,1,log)==1 && fwrite(&bytes,4,1,log)==1);
        assert(fwrite(&p,bytes,1,log)==1);
      }
      if(p.kind==AIR)peak=std::max(peak,unsigned(delivery-r[5].base));
      q.push({delivery,i,p});r[i].result(p,true);
    }
  }
  if(log)fclose(log);
  assert(events==1446);
  for(auto& a:r){
    fprintf(stderr,"replay %u rounds %u sent %u heard %u peak %u ms\n",a.slot,a.rounds,a.sent,a.confirmed,peak);
    assert(a.sent==240&&a.confirmed==240&&peak<810);
  }
}
int main(int argc,char** argv){
  testStarts();
  if(argc==2&&!strcmp(argv[1],"--now-stress")){
    for(unsigned loss:{30u,50u})
      for(unsigned seed:{544u,17u,83u,602u,1219u})
        test(24,loss,420,74,Mode::N1,seed);
    return 0;
  }
  if(argc==2&&!strcmp(argv[1],"--now")){
    test(24,0,420,74,Mode::N1);
    test(24,0,2133,74,Mode::N1);
    test(24,0,2133,74,Mode::N2);
    test(6,0,1650,74,Mode::U2);
    for(unsigned seed:{544u,17u,83u,602u,1219u})
      test(24,10,420,74,Mode::N1,seed);
    test(24,10,2133,74,Mode::N1);
    return 0;
  }
  replay();
  test(6,0,320,74);test(6,10,320,74);test(6,50,320,74);
  test(1,0,320,74);test(6,0,600,74);test(6,0,320,88);
  test(6,0,1300,74);
}
