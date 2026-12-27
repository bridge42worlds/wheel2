// Host only. Run from repository root, then read build/bridge-path.bin as
// little-endian uint32 millis, uint32 size, followed by size bytes of BWT1.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
using std::min;
using std::max;
#include "../firmware/prime_lab/bmi_wheel.h"
#include "../firmware/prime_lab/wheel_bridge_wire.h"

using namespace wheel;
constexpr unsigned lengths[4][6] = {
    {0,0,0,0,0,0}, {0,1,721,722,1443,2163},
    {2163,2163,2163,2163,2163,2163}, {8,8,8,8,8,8}};
constexpr unsigned primes[] = {2,3,3,5,7,11,13,17};
static unsigned valueAt(unsigned k, unsigned slot, unsigned turn) {
  return primes[(k + slot + turn) % 8];
}

static void series(FILE* file, Mode mode, unsigned rev, unsigned base) {
  char command[120];
  snprintf(command,sizeof command,"BWM1 %u 60 E 020000000001 020000000002 020000000003 "
           "020000000004 020000000005 020000000006",rev);
  bwt::Session cfg;
  bwt::Lease bridge;
  assert(bwt::parse(command,cfg) && bridge.apply(cfg,123,base));
  static Radio nodes[6];
  for(auto& r:nodes)r=Radio{};
  struct Event {unsigned at;Packet p;};
  std::deque<Event> pending;
  bwt::Sent sent{};
  unsigned records=0,words=0,duplicates=0,ignored=0,airs=0,peak=0;
  for(unsigned turn=1; turn<=4; turn++){
    unsigned start=base+811*(turn-1),parts=0,emitted=0;
    for(unsigned slot=0; slot<6; slot++){
      Batch b{rev,start-(5-slot)*810811/6000,810811,turn+1,slot,0};
      b.valid=true;b.mode=mode;
      unsigned n=lengths[turn-1][slot];
      for(unsigned k=0;k<n;k++)b.push(valueAt(k,slot,turn));
      parts+=max(1u,(n+720)/721);
      nodes[slot].feed(b);
    }
    for(unsigned ms=start;ms<start+811;ms++){
      while(!pending.empty() && pending.front().at<=ms) {
        const Packet& p=pending.front().p;
        assert(p.src<6 && p.turn==turn && p.rev==rev && p.size()<=1470);
        for(unsigned i=0;i<6;i++)
          if(i!=p.src)nodes[i].input(p,p.size(),ms);
        const auto* data=reinterpret_cast<const uint8_t*>(&p);
        bwt::Key key{};
        assert(bridge.active(ms));
        assert(!bwt::localFrame(cfg,cfg.mac[(p.src+1)%6],data,p.size(),key));
        bwt::Session stale=cfg;
        stale.rev++;
        assert(!bwt::localFrame(stale,cfg.mac[p.src],data,p.size(),key));
        assert(!bwt::localFrame(cfg,cfg.mac[p.src],data,p.size()-1,key));
        if(p.kind==AIR)airs++;
        // Duplicate each datagram, including empty DATA and all three STARTs.
        for(int copy=0;copy<2;copy++){
          bool valid=bwt::localFrame(bridge.session,cfg.mac[p.src],data,p.size(),key);
          assert(valid==(p.kind==START || p.kind==DATA));
          if(!valid){ignored++;continue;}
          if(sent.seen(key)){duplicates++;continue;}
          assert(key.turn==turn);
          if(p.kind==DATA){
            assert(p.total==lengths[turn-1][p.src]);
            for(unsigned i=0;i<p.n;i++)
              assert(p.v[i]==valueAt(721*p.part+i,p.src,turn));
            words+=p.n;
          }
          uint32_t head[2]={ms,p.size()};
          assert(fwrite(head,sizeof head,1,file)==1);
          assert(fwrite(data,1,p.size(),file)==p.size());
          sent.mark(key);
          peak=max(peak,p.size());records++;emitted++;
        }
        pending.pop_front();
      }
      for(auto& r:nodes){
        r.timing(ms);
        Packet p{};
        if(!r.poll(ms,p))continue;
        r.result(p,true);
        pending.push_back({ms+1,p});
      }
    }
    assert(pending.empty() && emitted==parts+1);
    for(auto& r:nodes){
      r.finish();
      assert(r.sent==turn && r.confirmed==(individual(mode)?0:turn));
    }
  }
  assert(peak==1470 && duplicates && (individual(mode)?!airs && !ignored:airs && ignored));
  assert(bwt::parse("BWM1 0",cfg) && bridge.apply(cfg,123,base+4000) && !bridge.active(base+4001));
  printf("%s rev %u: %u records, %u words, %u duplicates, %u filtered, %u AIR, max %u bytes\n",
         name(mode),rev,records,words,duplicates,ignored,airs,peak);
}

int main(){
  FILE* f=fopen("build/bridge-path.bin","wb");
  assert(f);
  series(f,Mode::N1,7001,1000);
  series(f,Mode::N2,7002,6000);
  assert(!fclose(f));
}
