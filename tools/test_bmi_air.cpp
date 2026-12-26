#include "bmi_mock.h"
#include "../firmware/prime_lab/bmi_wheel.h"
#include <queue>
#include <random>
using namespace wheel; static PrimeStats bmiChecks;
struct Event {unsigned at,src; Packet p;};
static void test(unsigned rate,unsigned loss,unsigned hits,unsigned rpm){
  static Radio r[6];
  for(auto& a:r)a=Radio{};
  std::mt19937 rand(544);
  unsigned period=60000000/rpm,wire=0,peak=0,peakTx=0,ok=0,heard=0;
  std::queue<Event> q;
  unsigned start=1000;
  for(unsigned n=1;n<=240;n++){
    unsigned end=1000+n*period/1000;
    for(unsigned i=0;i<6;i++){
      Batch b{42,start-(5-i)*period/6000,period,n+1,i,0};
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
        Packet p{};
        if(!r[i].poll(t,p))continue;
        if(p.kind==AIR){
          for(unsigned j=0;j<p.n;j++){
            unsigned k=j+chunk*p.part,s=0;
            while(k>=r[s].latest.n){k-=r[s].latest.n;s++;assert(s<6);}
            assert(p.v[j]==r[s].latest.v[k]);
          }
          peakTx=std::max(peakTx,t-start);
        }
        // Shared channel: uplink to AP and broadcast downlink, 0.5 ms overhead.
        wire=std::max(wire,t*1000)+500+16*(p.size()+76)/rate;
        unsigned delivery=(wire+999)/1000;
        if(p.kind==AIR)peak=std::max(peak,delivery-start);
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
  fprintf(stderr,"%u rpm %u Mbps %u/1000 loss %u..%u primes: sent %u heard %u peak %u/%u ms\n",rpm,rate,loss,hits,hits+30,ok,heard,peakTx,peak);
  if(rate>=6&&!loss&&hits<=600)assert(ok==240&&heard==240&&peak<period/1000);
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
int main(){
  replay();
  test(6,0,320,74);test(6,10,320,74);test(6,50,320,74);
  test(1,0,320,74);test(6,0,600,74);test(6,0,320,88);
  test(6,0,1300,74);
}
