#define BMI_WINDOWS
#ifdef NDEBUG
#undef NDEBUG // The replay reads the input profile inside assertions.
#endif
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
namespace group {
static bool enabled;
static unsigned nowBytes;
bool wheelReady(){return enabled;}
bool wheelSend(const uint8_t*,int n){if(!enabled)return false;nowBytes+=n;return true;}
uint32_t wheelTxFailures(){return 0;}
}
static unsigned udpBytes;
struct IPAddress{IPAddress(int,int,int,int){}};
struct WiFiUDP {
  bool begin(int){return true;}
  void stop(){}
  int parsePacket(){return 0;}
  int read(uint8_t*,int){return 0;}
  void clear(){}
  bool beginPacket(IPAddress,int){return true;}
  unsigned write(const uint8_t*,unsigned n){udpBytes+=n;return n;}
  bool endPacket(){return true;}
};
#endif
#include "../firmware/prime_lab/bmi25_four.h"
#include <random>
static std::mt19937 rng(942);
static std::normal_distribution<double> noise(0,.004);
static unsigned cell;
static double rpm,offsets[24],radii[24],omega;
static bool drift,reverseMotion;
static double physical(double us){
  return drift ? us/(1+(int(cell)-2)*19e-6)+cell*3700.0 : us;
}
static void renderXYZ(bool second,unsigned addr,double time,uint8_t* b){
  unsigned i=cell*4+2*addr+second;
  double a=time*1.e-6*omega-offsets[i]*3.141592653589793/180;
  double x=radii[i]*omega*omega/9.80665-cos(a),y=sin(a);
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
static bool zeroTrial;
static void checkModes(const char* line,unsigned me){
  using namespace bmi25;
  static NowInbox q;
  inbox=&q;
  char cmd[1100],stop[48];
  snprintf(stop,sizeof stop,"BW1 %u 0",me);
  for(auto suffix:{" N1"," N2"," X1"," U3"," N1 "," U1 extra"}){
    snprintf(cmd,sizeof cmd,"%s%s",line,suffix);
    assert(receive(cmd,me)&&!requested.revision);
  }
  group::enabled=true;
  for(auto mode:{wheel::Mode::N1,wheel::Mode::N2,wheel::Mode::U1,wheel::Mode::U2}){
    snprintf(cmd,sizeof cmd,"%s %s",line,wheel::name(mode));
    assert(receive(cmd,me)&&requested.revision==42&&requestedMode==mode);
    assert(receive(stop,me)&&!requested.revision&&requestedMode==wheel::Mode::U1);
  }
  assert(receive(line,me)&&requestedMode==wheel::Mode::U1&&requested.revision==42);
  wheel::Radio r{};
  wheel::Batch b{42,1000,810811,2,0,0};
  b.valid=true;
  WheelLink link;
  wheel::Packet p{};
  p.magic=wheel::magic;p.rev=42;p.kind=wheel::DATA;p.src=1;p.turn=1;
  auto* data=(const uint8_t*)&p;
  r.feed(b);
  link.receive(r,p,q);
  assert(link.bound && link.transmit(r,p) && udpBytes==28 && !group::nowBytes);
  p.n=p.total=wheel::nowChunk;
  b.mode=wheel::Mode::N1;
  r.feed(b);q.selectMode(b);
  r.begin(1,1000+5*810811/6000);
  link.receive(r,p,q);
  assert(!link.bound && link.transmit(r,p) && udpBytes==28 && group::nowBytes==1470);
  group::enabled=false;
  assert(!link.transmit(r,p) && udpBytes==28); // No silent UDP fallback.
  group::enabled=true;
  p.magic=0x3557;
  assert(!onWheelFrame(data,p.size())); // Ordinary W5 traffic.
  p.magic=wheel::magic;
  assert(!onWheelFrame(data,p.size()+1) && !onWheelFrame(data,27));
  p.rev=43;
  assert(onWheelFrame(data,p.size()) && !q.writeAt);
  p.rev=42;
  now=r.base*1000;
  for(unsigned i=0;i<NowInbox::depth;i++)assert(onWheelFrame(data,p.size()));
  assert(q.drops==1);
  q.drain(r);
  assert(r.received[1]==1 && r.length[1]==wheel::nowChunk);
  b.mode=wheel::Mode::N2;
  q.selectMode(b);
  assert(onWheelFrame(data,p.size()) && q.writeAt==q.readAt);
  p.kind=wheel::START;p.n=p.total=0;p.src=5;
  assert(onWheelFrame(data,p.size()) && q.writeAt!=q.readAt);
  q.drain(r);
  requested={};now=0;
}
static void fifoReading(bool second,unsigned addr,unsigned time,uint8_t* b){
  if(zeroTrial){
    int16_t xyz[]={9,-9,15}; // All composite magnitudes, no neighbours.
    memcpy(b,xyz,sizeof xyz);
    return;
  }
  renderXYZ(second,addr,physical(time),b);
}
static void xQueueOverwrite(int,wheel::Batch* b){
  if(!b->rev)return;
  if(zeroTrial){
    assert(!b->n && b->valid==(b->turn!=2));
    // Spoil one sensor's timing for the second capture, then restore it.
    if(b->turn==1)bmi25::ticks[2]*=2;
    if(b->turn==2)bmi25::ticks[2]/=2;
    return;
  }
  assert(b->schedule==30 && b->rev==42 && b->slot==cell && b->valid && b->n<=wheel::limit);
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
  if(zeroTrial){
    if(published.armed==2)assert(metrics.validMask==11 && metrics.empty==1);
    if(published.armed==3)throw Finished{};
    return;
  }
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
int main(int argc,char** argv){
  drift=argc>1;
  reverseMotion=argc>2;
  for(double& a:offsets)assert(scanf("%lf",&a)==1);
  // Optional second row in hardware order, in mm, for non-concentric mounts.
  for(double& r:radii){
    r=.163;
    if(argc>1 && !strcmp(argv[1],"geometry")){
      assert(scanf("%lf",&r)==1 && r>0);
      r/=1000;
    }
  }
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
    if(!cell)checkModes(line,me);
    assert(receive(line,me)&&requested.revision==42);
    char bad[90];
    snprintf(bad,sizeof(bad),"BWS2 %u 43 0 8000 240 30 1122",me);
    assert(receive(bad,me)&&requested.revision==42);
#else
    assert(sscanf(line,"BW%*u %u",&me)==1);
#ifdef BMI_AIR_REPLAY
    if(!cell)checkModes(line,me);
#endif
    assert(receive(line,me)&&requested.revision==42);
    if(!strncmp(line,"BW2 ",4)){
      for(const char* bad:{"1111","1323","1235","421","43211"}){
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
#ifdef BMI_AIR_REPLAY
  // Same profile, tracker, FIFO, producer and telemetry as a normal run.
  // Two complete empty captures surround an invalid third channel.
  using namespace bmi25;
  zeroTrial=true;cell=5;now=0;published={};requestedLimit=3;
  try {run(nullptr);} catch(Finished&){}
  assert(published.armed==3 && published.good==2 && !published.absHits);
  assert(metrics.validMask==15 && metrics.empty==2 && metrics.off==1);
  for(unsigned i=0;i<4;i++)assert(metrics.emptyWindows[i]==(i==2?2:3));
  Out out;
  tel(out);
  assert(strstr(out.buf,"\"assembled\":false") && strstr(out.buf,"\"empty_windows\":[3,3,2,3]"));
  assert(strstr(out.buf,"\"radio_v\":1,\"radio\":\"U1\",\"now_v\":2"));
  assert(out.n+160<1460); // Allow room for the envelope in add_head().
  // Stress the serializer with long decimal fields and full bit histories.
  // Includes a conservative 160-byte station header and closing brace.
  published.rev=2147483646u;
  published.armed=published.good=published.miss=published.unstable=3001;
  published.period=1000000;published.spread=99999;published.fault=63;
  published.raw=published.absHits=20000000;
  for(unsigned i=0;i<4;i++){
    published.ok[i]=metrics.emptyWindows[i]=3001;
    published.counts[i]=2000000;metrics.frames[i]=999999;metrics.actual[i]=1600000;
  }
  metrics.io=metrics.late=metrics.full=metrics.off=12004;
  metrics.calc=100000;metrics.peak=1024;metrics.last=metrics.first=9999;metrics.empty=3001;
  activeLimit=3001;activeMode=wheel::Mode::N1;
  stats={published.rev,3000,3000,3000,3000,3000,999,9999999,3000,12978,0xffffffffu,false};
  radioTiming={999,999,999,999999,999999,999999,999999,3000,9999,63,3000};
  edgeStats={12004,12004,12004,169,99999,99999,3};
  Out big;
  tel(big);
  assert(big.n+160<1460);
  fprintf(stderr,"Large telemetry with envelope %u / 1460 bytes\n",unsigned(big.n+160));
#endif
}
