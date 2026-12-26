// Deterministic loss injection into the same Radio class as the bench firmware.
// Build as C++17, with assertions enabled. No ESP hardware is accessed.
#define BMI_SIM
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
  bool turn(unsigned n,unsigned mode,unsigned src,unsigned dst,unsigned kind,
            unsigned part=0,bool permanent=false,unsigned count=315){
    unsigned start=1000+n*811;
    std::deque<Delivery> pending;
    unsigned before[6];
    for(unsigned i=0;i<6;i++){
      Batch b{42,start-(5-i)*810811/6000,810811,n+1,i,0,mode};
      for(unsigned j=0;j<count;j++)b.push(2+((i+j+n)%2));
      nodes[i].feed(b);
      nodes[i].begin(n,start);
      before[i]=nodes[i].confirmed;
    }
    for(unsigned t=start;t<start+811;t++){
      while(!pending.empty() && pending.front().at<=t){
        Packet p=pending.front().packet;
        pending.pop_front();
        for(unsigned i=0;i<6;i++){
          if(i==p.src)continue;
          if(i==dst && p.src==src && p.kind==kind && p.part==part &&
             (permanent||!drops)){drops++;continue;}
          nodes[i].input(p,p.size(),t);
        }
      }
      for(auto& r:nodes){
        r.timing(t);
        Packet p{};
        if(!r.poll(t,p))continue;
        if(p.kind==NEED_DATA)requests++;
        if(p.kind==DATA && p.stamp>=100)resends++;
        if(p.kind==AIR){
          assert(p.total==6*count);
          for(unsigned j=0;j<p.n;j++){
            unsigned k=p.part*chunk+j;
            assert(p.v[j]==2+((k/count+k%count+n)%2));
          }
        }
        r.result(p,true);
        pending.push_back({t+3,p});
      }
    }
    bool ok=true;
    for(unsigned i=0;i<6;i++){
      assert(nodes[i].deadline==0);
      ok=ok && nodes[i].confirmed==before[i]+1;
    }
    return ok;
  }
};
int main(){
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
