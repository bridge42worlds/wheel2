#include "turns.h"
#include "prime_profile.h"
#include <cassert>
bool prime_small(uint32_t n,PrimeStats& s){
  ++s.cand;
  for(uint32_t i=2;i*i<=n;++i) if(n%i==0) return false;
  return n>=2;
}
template<unsigned B> void test(){
  PrimeProfile<B> profile{};
  PrimeStats mainStats{},other{};
  uint32_t hits=0, absHits=0;
  for(uint32_t i=0;i<(1u<<B);i++){
    bool hit=prime_small(i,mainStats);
    hits+=hit;
    profile.observe(i,hit,other);
    int x=int(i)-(i>=(1u<<(B-1)) ? (1<<B):0);
    PrimeStats independent{};
    absHits+=prime_small(abs(x),independent);
  }
  assert(hits==(B==16?6542:23000));
  assert(profile.absHits==absHits);
  assert(profile.negative==(1u<<(B-1)));
  assert(other.cand==profile.negative+(1u<<B)-1);
  assert(profile.below==hits-1 && profile.above==hits-1);
  assert(profile.both==(B==16?860:2679));
  PrimeProfile<B> edge{};
  edge.observe(0,false,other);
  assert(edge.below==0 && edge.above==0);
  edge.observe(2,true,other);
  assert(edge.below==0 && edge.above==1);
  edge.observe(4,false,other);
  assert(edge.below==1 && edge.above==2 && edge.both==1);
  assert(profile.raw.twos==1 && profile.magnitude.twos==2);
  assert(profile.raw.odd[0]==1 && profile.magnitude.odd[0]==2);
  for(unsigned k=1;k<B;k++){
    assert(profile.raw.odd[k]==(1u<<(k-1)));
    assert(profile.magnitude.odd[k]==(k==B-1?0u:1u<<k));
  }
  Out o;
  profile.emit(o);
  assert(!o.over);
  printf("PASS %u bits raw %u abs %u profile %d bytes\n",B,hits,absHits,o.n);
}
int main(){test<16>();test<18>();}
