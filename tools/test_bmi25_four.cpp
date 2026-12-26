#include "bmi_mock.h"
#include "../firmware/prime_lab/bmi25_four.h"
int main(){
  using namespace bmi25;
  assert(&bus(0)==&Wire && &bus(1)==&Wire1 && &bus(2)==&Wire && &bus(3)==&Wire1);
  for(unsigned i=0;i<4;i++)assert(address(i)==(i<2?0x68:0x69));
  run(nullptr);
  assert(done==4 && !failed && mask==15);
  for(auto& p:pages){
    assert(p.complete==240);
    for(auto& r:p.sensor){
      unsigned f=r.frames;
      assert(r.ok==240 && f>=64*240 && f<=66*240);
      assert(r.raw.direct==f && r.mag.direct==2*f);
      for(auto c:{r.raw,r.mag})assert(c.below==f && c.above==2*f && c.both==f);
      assert(r.negative==f && r.repeat==f-240);
    }
  }
  for(unsigned i=0;i<16;i++){
    Out o{};add(o,"{\"id\":25");tel(o);add(o,"}");puts(o.buf);
  }
  Result r{};gate[0]={0,12,0,40541,true};
  uint16_t edge[]={0,1,0x8000,0xffff,0xfffe,0x7fff};
  memcpy(bytes[0],edge,sizeof(edge));analyze(0,r);
  assert(r.mag.direct==1 && r.raw.direct==0 && r.negative==3);
  assert(r.mag.above==1 && r.mag.below==0);
  assert(r.raw.above==0 && r.raw.below==0);
}
