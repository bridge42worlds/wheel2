// Deterministic loss injection into the same Radio class as the bench firmware.
// Build as C++17, with assertions enabled. No ESP hardware is accessed.
#define BMI_SIM
#ifdef NDEBUG
#undef NDEBUG // Several assertions execute the simulation itself.
#endif
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <cstdio>
#include <deque>
using std::min;
using std::max;
#include "../firmware/prime_lab/bmi_wheel.h"
using namespace wheel;

struct Delivery { unsigned at; Packet packet; };
struct Model {
  Radio nodes[6]{};
  unsigned drops=0,requests=0,resends=0;
  Mode radio=Mode::U1;
  unsigned lastData=0,lastAir=0,framePeak=0;
  unsigned dropCopies=1;
  bool dropRequest=false;
  unsigned lostRequests=0;
  bool turn(unsigned n,unsigned mode,unsigned src,unsigned dst,unsigned kind,
            unsigned part=0,bool permanent=false,unsigned count=315,
            unsigned emptySlot=6,unsigned invalidSlot=6){
    unsigned start=1000+n*811;
    lastData=lastAir=framePeak=0;
    std::deque<Delivery> pending;
    unsigned before[6];
    for(unsigned i=0;i<6;i++){
      Batch b{42,start-(5-i)*810811/6000,810811,n+1,i,0,mode};
      b.mode=radio;
      b.valid=i!=invalidSlot;
      if(b.valid && i!=emptySlot)
        for(unsigned j=0;j<count;j++)b.push(2+((i+j+n)%2));
      nodes[i].feed(b);
      nodes[i].begin(n,start);
      before[i]=individual(radio)?nodes[i].sent:nodes[i].confirmed;
    }
    for(unsigned t=start;t<start+811;t++){
      while(!pending.empty() && pending.front().at<=t){
        Packet p=pending.front().packet;
        pending.pop_front();
        for(unsigned i=0;i<6;i++){
          if(i==p.src)continue;
          if(i==dst && p.src==src && p.kind==kind && p.part==part &&
             (permanent||drops<dropCopies)){drops++;continue;}
          if(dropRequest && !lostRequests && i==src && p.src==dst &&
             p.kind==(kind==DATA?NEED_DATA:NEED)){lostRequests++;continue;}
          nodes[i].input(p,p.size(),t);
        }
      }
      for(auto& r:nodes){
        r.timing(t);
        Packet p{};
        if(!r.poll(t,p))continue;
        assert(p.size()<=(usesNow(radio)?1470:1148));
        if(individual(radio))assert(p.kind==DATA);
        framePeak=max(framePeak,p.size());
        if(p.kind==NEED_DATA)requests++;
        if(p.kind==DATA && p.stamp>=100)resends++;
        if(p.kind==DATA){
          lastData++;
          assert(p.src!=invalidSlot);
          assert(p.total==(p.src==emptySlot?0:count));
          for(unsigned j=0;j<p.n;j++)assert(p.v[j]==2+((p.src+p.part*r.width()+j+n)%2));
        }
        if((p.kind==DATA||p.kind==AIR)&&!p.total)
          assert(!p.n&&!p.part&&p.size()==28);
        if(p.kind==AIR){
          lastAir++;
          assert(invalidSlot==6 && p.total==(emptySlot<6?5:6)*count);
          for(unsigned j=0;j<p.n;j++){
            unsigned k=p.part*r.width()+j;
            unsigned source=k/count+(k/count>=emptySlot);
            assert(p.v[j]==2+((source+k%count+n)%2));
          }
        }
        r.result(p,true);
        pending.push_back({t+3,p});
      }
    }
    bool ok=true;
    for(unsigned i=0;i<6;i++){
      assert(nodes[i].deadline==0);
      if(individual(radio)){
        assert(!nodes[i].confirmed&&!nodes[i].assembled()&&!nodes[i].formed);
        assert(!nodes[i].total&&!nodes[i].hash&&!nodes[i].heardBits[0]);
        for(unsigned j=0;j<6;j++)if(j!=i)assert(!nodes[i].received[j]);
        ok=ok && nodes[i].sent==before[i]+1;
      }else ok=ok && nodes[i].confirmed==before[i]+1;
    }
    return ok;
  }
};
static void testModes(){
  static_assert(header+2*nowChunk==1470 && header+2*chunk==1148);
  for(auto mode:{Mode::U2,Mode::N2,Mode::N1}){
    Model m;
    m.radio=mode;
    unsigned width=usesNow(mode)?nowChunk:chunk,capacity=3*width,n=0;
    for(unsigned count:{0u,315u,width,width+1,2*width,2*width+1,capacity}){
      assert(m.turn(++n,30,0,1,0,0,false,count));
      assert(m.lastData==6*max(1u,(count+width-1)/width));
      assert(m.lastAir==(individual(mode)?0:6*max(1u,(count*6+width-1)/width)));
      if(count>=width)assert(m.framePeak==header+2*width);
    }
    unsigned peak=0;
    for(auto& a:m.nodes){
      peak=max(peak,a.peak);
      if(!individual(mode))assert(a.total==capacity*6);
    }
    std::printf("%s: %u values/cell, %u bytes/frame, %u DATA, %u AIR, last TX %u ms\n",
                name(mode),capacity,m.framePeak,m.lastData,m.lastAir,peak);
    assert(!m.turn(++n,30,0,1,0,0,false,capacity+1));
    assert(!m.lastData&&!m.lastAir);
    assert(!m.turn(++n,30,0,1,0,0,false,315,6,2));
    assert(m.turn(++n,30,0,1,0,0,false,315,1));
  }
  for(unsigned s=0;s<6;s++){
    unsigned d=(s+1)%6;
    Model threeLost;
    threeLost.radio=Mode::N1;
    threeLost.dropCopies=3;
    assert(threeLost.turn(1,30,s,d,AIR,0,false,420) && threeLost.drops==3);
    for(unsigned kind:{DATA,READY,AIR}){
      Model retry;
      retry.radio=Mode::N1;
      retry.dropCopies=2;
      unsigned last=kind==AIR?17:kind==DATA?2:0;
      assert(retry.turn(1,30,s,d,kind,last,false,nowLimit) && retry.drops==2);
      if(kind!=READY){
        Model lostRequest;
        lostRequest.radio=Mode::N1;
        lostRequest.dropRequest=true;
        assert(lostRequest.turn(1,30,s,d,kind,last,false,nowLimit));
        assert(lostRequest.lostRequests==1 && lostRequest.drops==1);
      }
      Model outage;
      outage.radio=Mode::N1;
      assert(!outage.turn(1,30,s,d,kind,last,true,nowLimit));
      assert(outage.turn(2,30,s,d,0));
    }
    for(unsigned part=0;part<3;part++){
      Model recover;
      recover.radio=Mode::N1;
      assert(recover.turn(1,30,s,d,DATA,part,false,nowLimit));
      assert(recover.drops==1 && recover.requests==1 && recover.resends==1);
    }
    for(unsigned part=0;part<18;part++){
      Model recover;
      recover.radio=Mode::N1;
      assert(recover.turn(1,30,s,d,AIR,part,false,nowLimit));
      assert(recover.drops==1);
    }
  }
}
int main(){
  testModes();
  for(unsigned mode: {0u,28u,30u,31u}){
    Model empty;
    assert(empty.turn(1,mode,0,1,0,0,false,0));
    for(auto& r:empty.nodes){
      assert(r.assembled() && r.formed==1 && r.total==0 && r.ready==all);
      assert(r.sent==1 && r.confirmed==1 && !r.failed && !r.missing);
      assert(r.sentBits[0]==1 && r.heardBits[0]==1 && r.hash==empty.nodes[0].hash);
      for(auto received:r.received)assert(received==1);
      for(auto heard:r.heard)assert(heard==1);
    }
  }
  for(unsigned s=0;s<6;s++){
    unsigned d=(s+1)%6;
    Model mixed;
    assert(mixed.turn(1,30,s,d,DATA,0,false,315,s)); // one header recovered
    assert(mixed.drops==1&&mixed.resends==1);
    assert(mixed.turn(2,30,s,d,0,0,false,0)); // all empty, no stale values
    assert(!mixed.turn(3,30,s,d,0,0,false,0,6,s)); // invalid capture
    for(auto& r:mixed.nodes)assert(!r.assembled() && r.failed==1 && !r.received[s]);
    assert(mixed.turn(4,30,s,d,0));
    Model lostEmpty;
    assert(!lostEmpty.turn(1,30,s,d,DATA,0,true,0));
    assert(lostEmpty.drops==2 && !lostEmpty.nodes[d].assembled());
    Model lostAir;
    assert(!lostAir.turn(1,30,s,d,AIR,0,true,0));
    assert(lostAir.nodes[d].assembled() && lostAir.nodes[d].missing==1);
    Model recoveredAir;
    assert(recoveredAir.turn(1,30,s,d,AIR,0,false,0));
    assert(recoveredAir.drops==1);
  }
  std::puts("Empty wheel, mixed, invalid, dropped and repaired zero DATA/AIR OK");
  for(unsigned s=0;s<6;s++)for(unsigned d=0;d<6;d++)if(s!=d){
    Model old;
    assert(!old.turn(1,28,s,d,DATA));
    assert(old.drops==1 && !old.requests && !old.resends);
    Model recovered;
    assert(recovered.turn(1,30,s,d,DATA));
    assert(recovered.drops==1 && recovered.requests==1 && recovered.resends==1);
    Model lost;
    assert(!lost.turn(1,30,s,d,DATA,0,true));
    assert(lost.drops==2);
    for(auto& r:lost.nodes)assert(!r.sent);
    assert(lost.turn(2,30,s,d,0));
    Model lostReady;
    assert(!lostReady.turn(1,30,s,d,READY,0,true));
    assert(!lostReady.nodes[d].sent);
    for(unsigned part=0;part<4;part++){
      Model air;
      assert(air.turn(1,30,s,d,AIR,part));
      assert(air.drops==1);
    }
  }
  std::puts("30 directed links: one DATA loss, repeated loss, clean next turn, missing READY, 120 AIR losses OK");
}
