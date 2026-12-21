#include "../firmware/radio3/table3.h"
#include <assert.h>
#include <initializer_list>
#include <stdio.h>
using namespace table3;
int main(){
  Receiver r;
  uint8_t src[capacity];
  for(unsigned i=0;i<capacity;i++)src[i]=(13*i+i/256)%251;
  for(unsigned size: {250u,600u,1470u}){
    Header h{magic,100,23,capacity,(uint16_t)size,0,2,6,PART,0};
    r.reset(h);
    assert(length(h)==size);
    for(int i=int(parts(h))-1;i>=0;i--){
      if(i==1)continue;
      h.index=i;
      assert(r.take(h,src+i*chunk(h),length(h)));
      assert(r.take(h,src+i*chunk(h),length(h)));
    }
    assert(!r.ready() && r.received.missing(parts(h))==1);
    h.index=1;h.round=1;
    Header bad=h;bad.wheel=1;
    assert(!r.take(bad,src,length(bad)));
    bad=h;bad.group++;
    assert(!r.take(bad,src,length(bad)));
    assert(!r.take(h,src,length(h)-1));
    assert(r.take(h,src+chunk(h),length(h)) && r.ready());
    assert(!memcmp(src,r.data,capacity));
    assert(!r.take(h,src,length(h)) && !r.ready());
    printf("frame=%u parts=%u verified selective retry and conflict detection\n",size,parts(h));
  }
  Header empty{magic,101,24,0,250,0,1,6,PART,0};
  r.reset(empty);assert(!r.ready() && r.take(empty,src,sizeof(Header)) && r.ready());
}
