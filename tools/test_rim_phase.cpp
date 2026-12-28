#include <cstdio>
#include <cassert>
#include "../firmware/prime_lab/rim_phase.h"

int main(int argc,char** argv){
  if(argc==1){
    assert(rimphase::inside(-750)&&rimphase::inside(749)&&!rimphase::inside(750));
    rimphase::Clock clock;
    double phi=0;
    unsigned maxerr=0,locked=0;
    for(int j=0;j<15000;j++){
      int64_t us=j*7812LL;
      clock.tick(us,882353);
      for(unsigned i=0;i<4;i++){
        float phase=rimphase::wrap(float(phi-floor(phi))-.05f*i);
        int a=clock.angle(i,us,2-2*cosf(phase*6.2831853f));
        if(j>400){
          assert(a!=36000);
          unsigned err=lroundf(fabsf(rimphase::wrap(a/36000.f-phase))*36000);
          if(err>maxerr)maxerr=err;
          locked+=rimphase::inside(a);
        }
      }
      phi+=7812e-6*(68+.5*sin(j*.001))/60;
    }
    printf("max error %.2f deg, %u selected\n",maxerr*.01,locked);
    assert(maxerr<150 && locked>2250 && locked<2650);
    clock.tick(200000000,882353);
    assert(!clock.updates);
    return 0;
  }
  FILE *f=fopen(argv[1],"rb"),*g=fopen(argv[2],"wb");
  assert(f&&g);
  rimphase::Clock clock;
  int64_t t;
  int32_t packet[9],angles[4];
  while(fread(&t,sizeof t,1,f)){
    assert(fread(packet,sizeof packet,1,f)==1);
    static int32_t corrections[4]{};
    if(packet[0]<0){
      clock=rimphase::Clock{};
      if(argc==4)assert(fread(corrections,sizeof corrections,1,f)==1);
    }
    clock.tick(t,fabsf(float(packet[0])));
    for(unsigned i=0;i<4;i++){
      float a=packet[2*i+2]/4096.f;
      angles[i]=clock.angle(i,t+packet[2*i+1],a*a,corrections[i]);
    }
    assert(fwrite(angles,sizeof angles,1,g)==1);
  }
  fclose(f);fclose(g);
}
