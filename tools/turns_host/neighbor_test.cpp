#include <stdint.h>
#include <cassert>
#include <cstdio>
#include "axis_candidates.h"
#include "raw_pages.h"
int main(){
  for(unsigned n=0;n<262144;n++){
    for(int enabled=0;enabled<=1;enabled++){
      unsigned values[3]={},size=0;
      axisCandidates(n,enabled,[&](uint32_t x){assert(size<3);values[size++]=x;});
      assert(values[0]==n);
      if(!enabled || n%2) assert(size==1);
      else if(!n)assert(size==2 && values[1]==1);
      else assert(size==3 && values[1]==n-1 && values[2]==n+1);
    }
  }
  for(int count=0;count<=rawpages::perWindow(384);count++){
    uint64_t seen=0;int total=0;
    rawpages::pages(count,rawpages::firstRows,[&](int first,int n){
      assert(first==total && n>0 && n<=60);
      unsigned page=first/rawpages::firstRows;
      assert(rawpages::acceptPage(seen,page));
      assert(!rawpages::acceptPage(seen,page));
      total+=n;
    });
    assert(total==count);
  }
  uint64_t seen=0;
  assert(!rawpages::acceptPage(seen,64));
  int total=0;
  rawpages::pages(16*2304,60,[&](int first,int n){assert(first==total && n<=60);total+=n;});
  assert(total==16*2304);
  puts("PASS candidates on/off, boundaries, 0..2304 rows, repeats and full 16-author pages");
}
