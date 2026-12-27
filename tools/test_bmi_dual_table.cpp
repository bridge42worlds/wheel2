#ifdef NDEBUG
#undef NDEBUG
#endif
#include "../firmware/prime_lab/bmi_dual_table.h"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <memory>
#include <vector>

// Exercise both wheels on the same physical channel. Every receiver sees
// duplicates and foreign traffic; each keeps only the six local source lists.
namespace {
using bd::Table;
using F=bd::TableFrame;
using Values=std::vector<uint16_t>;
constexpr uint32_t lead=0xffff0000u;
constexpr unsigned nodes=12;
std::unique_ptr<Table[]> t(new Table[nodes]);
Values local[nodes], expected[2];

void setup(unsigned group,unsigned size,bool full=false){
  for(auto& row:expected)row.clear();
  for(unsigned i=0;i<nodes;i++){
    auto& row=local[i];
    unsigned n=full?size:!size||!(i%6)?0:size-i*23;
#ifdef MPU_DUAL
    // Exercise both capacities and both pacers, including the last fragment.
    if(full && i<6)n=bd::kTurns*bd::kSensors*170u*3u*2u;
#endif
    row.assign(n,3);
    for(unsigned j=0;j<n;j++)
      if(j%7<4)row[j]=uint16_t((i<6?100:500)+i*32+j%13);
    auto& v=expected[i/6];
    v.insert(v.end(),row.begin(),row.end());
    t[i].begin(19,group,i,7,38,row.data(),n,lead);
    assert(!t[i].fault && !t[i].assembled() && !t[i].aired());
  }
}
void compare(unsigned i){
  auto& p=t[i];
  auto& v=expected[i/6];
  assert(p.assembled() && !p.fault && p.total==v.size());
  assert(p.checksum==t[i/6*6].checksum);
  for(unsigned j=0;j<v.size();j++)assert(v[j]==p.at(j));
}
void cycle(unsigned group,unsigned size,bool full=false){
  setup(group,size,full);
  bool air=false,done=false,lostData=false,lostAir=false,lostAsk=false;
  bool rejected=false;
  F data{},request{},reverse{};
  unsigned repairs=0;
  for(uint32_t dt=0;dt<45000000;dt+=1000){
    const uint32_t now=lead+dt;
    for(unsigned i=0;i<nodes;i++){
      auto& src=t[i];
      F f;
      unsigned len=src.next(f,now);
      if(!len)continue;
      assert(len==f.size() && len<=1470 && f.slot==i && f.group==group);
      assert(f.magic==bd::tableMagic && f.first==7 && f.last==38);
      if(!rejected && i==3 && f.kind==F::Air){
        src.sent(false,now);rejected=true;
        assert(!src.airSent());
        F retry;
        assert(src.next(retry,now)==len && !memcmp(&f,&retry,len));
      }
      src.sent(true,now);
      if(i==2 && !f.part && f.kind==F::Data)data=f;
      if(f.kind==F::Air || f.kind==F::Data){
        const auto& values=air?expected[i/6]:local[i];
        assert(f.total==values.size() && f.kind==(air?F::Air:F::Data));
        assert(f.part*F::chunk+f.n<=values.size());
        assert(std::equal(f.values,f.values+f.n,values.begin()+f.part*F::chunk));
        if(!f.total)assert(len==40 && f.part==0);
      }
      for(unsigned j=0;j<nodes;j++){
        if(i==j)continue;
        auto& dst=t[j];
        if(!lostData && i==2 && j==5 && f.kind==F::Data && !f.part){
          F broken=f;
          if(broken.n)broken.values[0]^=3;
          else broken.crc++;
          dst.receive(broken,len,now);  // damaged first fragment
          dst.receive(f,len-1,now);     // truncated
          auto stale=f;
          stale.session++;
          dst.receive(stale,len,now);
          lostData=true;continue;
        }
        if(!lostAsk && i==5 && j==2 && f.kind==F::NeedData){
          request=f;
          lostAsk=true;continue;
        }
        if(!lostAir && i==7 && j==9 && f.kind==F::Air &&
            f.part==(full?40:0)){
          lostAir=true;continue;
        }
        if(full && i==11 && j==10 && f.kind==F::Air){
          if(f.part==52){reverse=f;continue;}
          if(f.part==53) {
            dst.receive(f,len,now);
            dst.receive(reverse,reverse.size(),now);
          }
        }
        dst.receive(f,len,now);
        if(i==3 || j==0)dst.receive(f,len,now);
        assert(!dst.fault);
      }
    }
    bool ok=true;
    for(unsigned i=0;i<nodes;i++)ok&=air?t[i].aired():t[i].assembled();
    if(ok && !air){
      assert(lostData && lostAsk && t[2].repairs);
      for(unsigned i=0;i<nodes;i++){
        compare(i);
        t[i].startAir(now);
        t[i].receive(data,data.size(),now);
        t[i].receive(request,request.size(),now);
      }
      air=true;
    }else if(ok){
      assert(rejected && lostAir && t[7].repairs);
      done=true;
      for(unsigned i=0;i<nodes;i++){
        compare(i);
        assert(t[i].airSent() && t[i].firstAir==t[0].firstAir);
        repairs+=t[i].repairs;
      }
      break;
    }
  }
  assert(done && repairs>=2);
  for(unsigned i=0;i<nodes;i++){
    // An old, otherwise valid packet must not satisfy a later empty list.
    t[i].begin(19,group+1,i,7,38,nullptr,0,0);
    t[i].receive(data,data.size(),0);
    assert(!t[i].fault && !t[i].assembled() && !t[i].airSent());
  }
}

void mismatch(){
  // Inject two well-formed lists under one slot key.
  uint16_t a=5,b=7;
  t[0].begin(19,7,0,8,8,&a,1,0);
  t[1].begin(19,7,0,8,8,&b,1,0);
  t[2].begin(19,7,2,8,8,&a,1,0);
  F f;
  for(unsigned i=0;i<2;i++){
    unsigned n=t[i].next(f,500);
    assert(n);
    t[i].sent(true,500);t[2].receive(f,n,500);
  }
  assert(t[2].fault==67);
  // Two internally consistent six-agent views disagree on the wheel list.
  for(unsigned i=0;i<12;i++)t[i].begin(22,7,i%6,8,8,i<6?&a:&b,1,0);
  for(unsigned i=0;i<12;i++){
    unsigned n=t[i].next(f,10000);
    assert(n);
    t[i].sent(true,10000);
    for(unsigned j=0;j<12;j++)if(i/6==j/6)t[j].receive(f,n,10000);
  }
  for(unsigned i=0;i<12;i++){assert(t[i].assembled());t[i].startAir(0);}
  unsigned n=t[0].next(f,0);
  assert(n);
  t[0].sent(true,0);assert(t[0].airSent() && !t[0].firstAir);
  t[7].receive(f,n,1);
  assert(t[7].fault==66 && !t[7].aired());
}
}

int main(){
#ifdef MPU_DUAL
  static_assert(sizeof(Table)<4200000,"MPU PSRAM budget");
#else
  static_assert(sizeof(Table)<1650000,"PSRAM budget");
#endif
  t[0].begin(1,1,0,8,8,nullptr,0,0);
  t[0].startAir(0);assert(t[0].fault==65);
  uint16_t x=0;
  t[0].begin(1,1,0,1,1,&x,bd::kValues/bd::kTurns+1,0);assert(t[0].fault==64);
  cycle(1,0);cycle(3,400);cycle(5,2000);cycle(7,bd::kValues,true);
  mismatch();
  printf("BDT2: empty, mixed, full capacity, selective repairs, conflicting views and wrap OK (%u bytes)\n",unsigned(sizeof(Table)));
}
