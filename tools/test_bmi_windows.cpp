#define BMI_WINDOWS
#include "bmi_mock.h"
using std::isfinite;
using portMUX_TYPE=int;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(x) ((void)(x))
#define portEXIT_CRITICAL(x) ((void)(x))
#include "../firmware/prime_lab/bmi25_four.h"
#include <random>
static std::mt19937 rng(942);
static std::normal_distribution<double> noise(0,.004);
static unsigned cell;
static double rpm,offsets[24],omega;
static bool drift;
static double physical(double us){
  return drift ? us/(1+(int(cell)-2)*19e-6)+cell*3700.0 : us;
}
static void sensorReading(bool second,unsigned addr,uint8_t* b){
  unsigned i=cell*4+2*addr+second;
  // Simulate the latest ODR register, independent free-running sensor clocks.
  double time=physical(now-140);
  if(drift){
    const double hz=1591+(i*13)%29;
    time=floor(time*hz*1.e-6)*1.e6/hz;
  }
  double a=time*1.e-6*omega-offsets[i]*3.141592653589793/180;
  double x=.163*omega*omega/9.80665-cos(a),y=sin(a);
  double c=cos(i),s=sin(i);
  double xyz[]={(x*c-y*s)*1.01+.03,x*s+y*c-.04,.05};
  for(int j=0;j<3;j++){
    int16_t q=lround(4096*(xyz[j]+noise(rng)));
    memcpy(b+2*j,&q,2);
  }
}
static unsigned emitted;
static void tick(unsigned ms){
  using namespace bmi25;
  if(now>300000000)throw Finished{};
  if(ms==100&&emitted==turns)throw Finished{};
  if(published.armed>emitted){
    for(int j=0;j<4;j++){
      auto& g=gate[j];
      printf("%u %u %u %u %u %u\n",cell*4+j,emitted,unsigned(lround(physical(g.at))),
             unsigned(lround(physical(g.at+g.elapsed)-physical(g.at))),g.valid,g.end);
    }
    emitted++;
  }
}
static void checkLock(const bw::Profile& p){
  bw::Track track;
  bw::Plan plan{};
  // Cross the uint32 microsecond wrap, stop, reverse, swap sensors,
  // accelerate abruptly and reacquire at a different steady speed.
  uint32_t stamp=0xfff90000u;
  double phase=.9;
  auto fill=[&](double start,double end,bool swap){
    for(unsigned k=0;k<48;k++){
      double w=start+(end-start)*k/47;
      int16_t xyz[4][3];uint32_t t[4];
      stamp+=25000;phase+=w*.025;
      for(unsigned i=0;i<4;i++){
        auto& s=p.s[swap&&i<2?1-i:i];
        double a=phase-s.deg*bw::tau/360;
        t[i]=stamp;
        for(int j=0;j<3;j++){
          int u=(j+1)%3,v=(j+2)%3;
          float tang=s.axis[u]*s.inward[v]-s.axis[v]*s.inward[u];
          xyz[i][j]=lround(4096*(s.bias[j]+s.inward[j]*(s.radius*w*w/9.80665-cos(a))+tang*sin(a)));
        }
      }
      assert(track.add(p,t,xyz));
    }
    return track.predict(p,stamp,plan);
  };
  assert(fill(7.75,7.75,false));
  auto prev=plan.width;
  assert(!fill(0,0,false));
  assert(!fill(-7.75,-7.75,false));
  assert(!fill(7.75,7.75,true));
  assert(!fill(6.1,8.9,false));
  assert(fill(6.5,6.5,false)&&plan.width>prev);
  assert(!track.predict(p,stamp+60000,plan));
}
int main(int argc,char**){
  drift=argc>1;
  for(double& a:offsets)assert(scanf("%lf",&a)==1);
  assert(scanf("%lf\n",&rpm)==1);
  omega=rpm*3.141592653589793/30;
  for(cell=0;cell<6;cell++){
    char line[1024];
    assert(fgets(line,sizeof(line),stdin));
    line[strcspn(line,"\r\n")]=0;
    using namespace bmi25;
    now=0;emitted=0;requested={};published={};
    assert(receive(line,cell+11)&&requested.revision);
    checkLock(requested);
    assert(receive("BW1 11 12 nan",cell+11)&&requested.revision==42);
    try {run(nullptr);} catch(Finished&){}
    fprintf(stderr,"%u %u %u %u %u %u\n",cell,published.armed,published.good,published.miss,published.unstable,published.fault);
    assert(published.armed==turns&&published.good==turns&&!published.miss);
    // Synthetic FIFO has three codes (-3,2,6): 5 ABS and 4 RAW hits, unchanged.
    assert(published.absHits*4==published.raw*5 && published.absHits);
  }
}
