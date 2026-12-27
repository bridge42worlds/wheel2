#define BMI_WINDOWS
#include "bmi_mock.h"
using std::isfinite;
using portMUX_TYPE=int;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(x) ((void)(x))
#define portEXIT_CRITICAL(x) ((void)(x))
#ifdef BMI_AIR_REPLAY
#define BMI_RADIO
#include "../firmware/prime_lab/bmi_wheel.h"
// Execute the normal BW1 parser, tracker, FIFO and producer. The radio
// consumer and on-wire decoding are exercised separately by test_bmi_air.
using QueueHandle_t=int;
static uint32_t millis(){return now/1000;}
constexpr bool pdPASS=true;
static bool xQueueReceive(int,wheel::Batch*,int){return false;}
static void xQueueOverwrite(int,wheel::Batch* b);
struct IPAddress{IPAddress(int,int,int,int){}};
struct WiFiUDP {
  bool begin(int){return true;}
  int parsePacket(){return 0;}
  int read(uint8_t*,int){return 0;}
  void clear(){}
  bool beginPacket(IPAddress,int){return true;}
  unsigned write(const uint8_t*,unsigned n){return n;}
  bool endPacket(){return true;}
};
#endif
#include "../firmware/prime_lab/bmi25_four.h"
#include <random>
static std::mt19937 rng(942);
static std::normal_distribution<double> noise(0,.004);
static unsigned cell;
static double rpm,offsets[24],omega;
static bool drift,reverseMotion;
static double physical(double us){
  return drift ? us/(1+(int(cell)-2)*19e-6)+cell*3700.0 : us;
}
static void renderXYZ(bool second,unsigned addr,double time,uint8_t* b){
  unsigned i=cell*4+2*addr+second;
  double a=time*1.e-6*omega-offsets[i]*3.141592653589793/180;
  double x=.163*omega*omega/9.80665-cos(a),y=sin(a);
  unsigned mount=reverseMotion?(5-cell)*4+2*addr+second:i;
  if(reverseMotion)y=-y;
  double c=cos(mount),s=sin(mount);
  double xyz[]={(x*c-y*s)*1.01+.03,x*s+y*c-.04,.05};
  for(int j=0;j<3;j++){
    int16_t q=lround(4096*(xyz[j]+noise(rng)));
    memcpy(b+2*j,&q,2);
  }
}
static void sensorReading(bool second,unsigned addr,uint8_t* b){
  double time=physical(now-140);
  if(drift){
    const double hz=1591+((cell*4+2*addr+second)*13)%29;
    time=floor(time*hz*1.e-6)*1.e6/hz;
  }
  renderXYZ(second,addr,time,b);
}
#ifdef BMI_AIR_REPLAY
static void fifoReading(bool second,unsigned addr,unsigned time,uint8_t* b){
  renderXYZ(second,addr,physical(time),b);
}
static void xQueueOverwrite(int,wheel::Batch* b){
  if(!b->rev)return;
  assert(b->schedule==30 && b->rev==42 && b->slot==cell && b->n && b->n<=wheel::limit);
  // Check the exact order and multiplicity against the selected bytes.
  unsigned n=0;
  PrimeStats stats;
  for(unsigned i:bmi25::requested.hw){
    auto& g=bmi25::gate[i];
    for(unsigned k=g.prefix;k<g.end;k+=2){
      int16_t word;memcpy(&word,bmi25::bytes[i]+k,2);
      int v=abs(int(word));
      for(int x:{v,v-1,v+1}){
        if(x!=v && v%2)continue;
        if(x>=2 && prime_small(x,stats))assert(n<b->n && b->v[n++]==x);
      }
    }
  }
  assert(n==b->n);
  printf("B %u %u %u %u",unsigned(physical(now)/1000),cell,b->turn,b->n);
  for(unsigned i=0;i<n;i++)printf(" %u",b->v[i]);
  printf("\n");
}
#endif
static unsigned emitted;
static void tick(unsigned ms){
  using namespace bmi25;
  if(now>300000000)throw Finished{};
#ifdef BMI_AIR_REPLAY
  if(ms==50&&emitted==241)throw Finished{};
#else
  if(ms==100&&emitted==turns)throw Finished{};
#endif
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
  reverseMotion=argc>2;
  for(double& a:offsets)assert(scanf("%lf",&a)==1);
  assert(scanf("%lf\n",&rpm)==1);
  omega=rpm*3.141592653589793/30;
  for(cell=0;cell<6;cell++){
    char line[1024];
    assert(fgets(line,sizeof(line),stdin));
    line[strcspn(line,"\r\n")]=0;
    using namespace bmi25;
    now=0;emitted=0;requested={};published={};
    unsigned me;
#ifdef BMI_SIM
    unsigned code;
    assert(sscanf(line,"BWS2 %u %*u %*u %*u %*u %*u %u",&me,&code)==2);
    assert(receive(line,me)&&requested.revision==42);
    char bad[90];
    snprintf(bad,sizeof(bad),"BWS2 %u 43 0 8000 240 30 1122",me);
    assert(receive(bad,me)&&requested.revision==42);
#else
    assert(sscanf(line,"BW%*u %u",&me)==1);
    assert(receive(line,me)&&requested.revision==42);
    if(!strncmp(line,"BW2 ",4)){
      for(const char* bad:{"1111","1324","1235","421","43211"}){
        char broken[1024];
        const char* values=strstr(line," 42 ")+8;
        snprintf(broken,sizeof(broken),"BW2 %u 43 %s%s",me,bad,values);
        assert(receive(broken,me)&&requested.revision==42);
      }
    }
#endif
#ifdef BMI_AIR_REPLAY
    assert(requestedLimit==241 && requestedSlot==cell);
    static RadioBuffers storage;
    static uint8_t fifo[4][1024];
    bytes=fifo;
    buffers=&storage;
    mailbox=1;
#endif
#ifndef BMI_SIM
    checkLock(requested);
#endif
    char invalid[64];
    snprintf(invalid,sizeof(invalid),"BW1 %u 12 nan",me);
    assert(receive(invalid,me)&&requested.revision==42);
    try {run(nullptr);} catch(Finished&){}
    fprintf(stderr,"%u %u %u %u %u %u\n",cell,published.armed,published.good,published.miss,published.unstable,published.fault);
#ifdef BMI_AIR_REPLAY
    assert(published.armed==241 && published.good==241 && !published.miss);
#ifndef BMI_SIM
    unsigned code=!strncmp(line,"BW2 ",4)?unsigned(atoi(strstr(line," 42 ")+4)):1234u;
#endif
    assert(published.mapCode==code);
    assert(!metrics.io && !metrics.off && !metrics.late && !metrics.full);
    Out out;tel(out);
    assert(strstr(out.buf,"\"target\":241") && strstr(out.buf,"\"map\":"));
#ifndef BMI_SIM
    assert(strstr(out.buf,"\"capture\":"));
#endif
#else
    assert(published.armed==turns&&published.good==turns&&!published.miss);
#endif
#ifndef BMI_AIR_REPLAY
    // Synthetic FIFO has three codes (-3,2,6): 5 ABS and 4 RAW hits, unchanged.
    assert(published.absHits*4==published.raw*5 && published.absHits);
#endif
  }
}
