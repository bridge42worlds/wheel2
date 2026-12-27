// Integration of the real tracker, two-bus driver, enqueueGates and raw ring.
// The two host threads have separate simulated wire clocks. This exercises
// task ownership and joins, not hardware RTOS latency or the radio.
#define MPU_DUAL
#include "fifo_model.h"
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <new>
#include <thread>
#include "../../firmware/prime_lab/bmi_defer.h"
#include "../../firmware/prime_lab/bmi_tracker.h"
#include "../../firmware/prime_lab/mpu_dual_config.h"

namespace bd {
struct QueueProbe {
  static unsigned check(const Queue& q,unsigned turn,unsigned position,unsigned ch,
                        unsigned expected){
    const auto& row=q.ring[(turn-1)%kTurns];
    CHECK(row.counts[position]==expected);
    auto bytes=row.bytes[position];
    for(unsigned j=0;j<3*expected;++j)
      CHECK((bytes[2*j]+256*bytes[2*j+1])==word(ch,j/3,j%3));
    return 3*expected;
  }
};
}

namespace {
constexpr int pdPASS=1,pdTRUE=1,portMAX_DELAY=-1,MALLOC_CAP_SPIRAM=1,MALLOC_CAP_8BIT=2;
void* heap_caps_calloc(size_t n,size_t size,int){return std::calloc(n,size);}
struct EndWorker {};
struct Mailbox {
  explicit Mailbox(size_t n):size(n){CHECK(n<=sizeof(payload));}
  size_t size;
  std::mutex lock;
  std::condition_variable ready;
  uint8_t payload[64]{};
  bool full=false,done=false;
  unsigned sent=0,received=0;
};
using QueueHandle_t=Mailbox*;
Mailbox* xQueueCreate(unsigned depth,size_t size){CHECK(depth==1);return new Mailbox(size);}
template<class T> int xQueueSend(Mailbox* m,const T* item,int){
  std::lock_guard<std::mutex> guard(m->lock);
  CHECK(m->size==sizeof(T) && !m->full);
  std::memcpy(m->payload,item,m->size);
  ++m->sent;
  m->full=true;
  m->ready.notify_one();
  return pdTRUE;
}
template<class T> int xQueueReceive(Mailbox* m,T* item,int){
  std::unique_lock<std::mutex> guard(m->lock);
  CHECK(m->size==sizeof(T));
  CHECK(m->ready.wait_for(guard,std::chrono::seconds(5),[&]{return m->full||m->done;}));
  if(m->done)throw EndWorker{};
  std::memcpy(item,m->payload,m->size);
  ++m->received;
  m->full=false;
  return pdTRUE;
}

std::thread worker;
thread_local unsigned owner=0;
int xTaskCreatePinnedToCore(void(*entry)(void*),const char*,int,void* arg,int,void*,int core){
  CHECK(core==0);
  worker=std::thread([=]{
    owner=1;
    try{entry(arg);}catch(const EndWorker&){}
  });
  return pdPASS;
}
Bus wires[]={Bus(0,120),Bus(0,240)};
uint8_t regs[4][256]{};
bool capturing=false;
uint32_t micros(){return wires[owner].now();}
void waitFor(uint32_t due){wires[owner].waitUntil(due);}
struct Wire {
  unsigned id,ch=0,count=0;
  uint8_t reg=0,value=0;
  void beginTransmission(uint8_t addr){
    CHECK(addr==0x68||addr==0x69);
    CHECK(!capturing || id==owner);
    ch=2*(addr-0x68)+id;
    count=0;
  }
  void write(uint8_t b){if(count++)value=b;else reg=b;}
  int endTransmission(){
    CHECK(count==2);
    regs[ch][reg]=value;
    if(reg==0x23|| (reg==0x6a && value))
      return wires[id].write(ch,reg,value)?0:1;
    CHECK(!capturing);
    return 0;
  }
} controllers[]={{0},{1}};

namespace bmi25 {
Wire& bus(unsigned i){return controllers[i&1];}
uint8_t address(unsigned i){return 0x68+i/2;}
bool read(unsigned ch,uint8_t reg,uint8_t* data,unsigned len){
  CHECK(ch<4 && (!capturing || owner==(ch&1)));
  if(reg==0x72||reg==0x74||reg==0x3a)return wires[ch&1].read(ch,reg,data,len);
  CHECK(!capturing && len==1);
  *data=regs[ch][reg];
  return true;
}
static uint32_t quietUntil18;
#include "../../firmware/prime_lab/mpu_dual_driver.h"
struct Page {};
struct Status {
  unsigned armed,good,fifoPeak,drains,gateFault[4],ok[4],counts[4];
};
static bd::Queue raw;
static auto* rawQueue=&raw;
#include "../../firmware/prime_lab/bmi_dual_enqueue.h"
}
using namespace bmi25;

bw::Plan predict(bw::Profile& p,uint32_t now,double rpm){
  const double omega=bw::tau*rpm/60;
  p.revision=1;
  constexpr float deg[]={0,12.1f,29.85f,44.5f};
  for(unsigned i=0;i<4;i++)p.s[i]={{},{1,0,0},{0,0,1},.161f,deg[i]};
  CHECK(bw::valid(p));
  bw::Track tracker{};
  for(int k=bw::Track::size-1;k>=0;k--){
    uint32_t t[4];
    int16_t xyz[4][3]{};
    for(unsigned i=0;i<4;i++){
      int32_t us=-20000*k-int32_t(310*i);
      t[i]=now+us;
      double a=omega*(us-35000)*1e-6-bw::tau*(.025+deg[i]/360.);
      xyz[i][0]=int16_t(std::lround(4096*(p.s[i].radius*omega*omega/9.80665-std::cos(a))));
      xyz[i][1]=int16_t(std::lround(4096*std::sin(a)));
    }
    CHECK(tracker.add(p,t,xyz));
  }
  bw::Plan plan{};
  CHECK(tracker.predict(p,now,plan) && std::abs(int32_t(plan.entry[0]-now)-35000)<500);
  return plan;
}
unsigned capture(bw::Profile p,Status& st,double rpm,int failed=-1){
  static uint32_t now=0xffff2000u;
  auto plan=predict(p,now,rpm);
  for(unsigned i=0;i<2;i++){
    auto& w=wires[i];
    w.t=2ull*now;
    w.fault=failed>=0 && int(i)==(failed&1) ? NackBurst : OK;
    w.badCh=unsigned(failed);
    w.jitterSeed=now+i;
    for(unsigned ch=i;ch<4;ch+=2){
      w.s[ch].phase=1+(now+ch*41)%238;
      w.s[ch].period=247+2*ch;
    }
  }
  now+=plan.period;
  Page page;
  capturing=true;
  unsigned err=enqueueGates(plan,page,p,st);
  capturing=false;
  CHECK(mpuRequest->sent==mpuRequest->received && mpuDone->sent==mpuDone->received);
  CHECK(mpuRequest->sent==mpuDone->received);
  if(err)return err;
  CHECK(quietUntil18==plan.entry[3]+plan.width+16000);
  CHECK(st.good==st.armed && raw.ready()==st.armed && st.drains>=20*st.good);
  CHECK(st.fifoPeak>0 && st.fifoPeak<512);
  for(unsigned i=0;i<4;i++){
    unsigned ch=p.hw[i];
    const auto& sensor=wires[ch&1].s[ch];
    CHECK(!sensor.active && !sensor.overflow && !sensor.underflow && !sensor.count());
    CHECK(st.ok[ch]==st.good && !st.gateFault[ch]);
    CHECK(mpuBuffers->windows[ch].start-plan.entry[i]<=500);
    bd::QueueProbe::check(raw,st.armed,i,ch,sensor.generated);
  }
  return 0;
}
} // namespace

int main(){
  CHECK(beginMpu());
  for(auto& chip:regs)chip[0x75]=0x70;
  regs[3][0x75]=0x68;
  CHECK(configureMpu()==8);
  regs[3][0x75]=0x70;
  CHECK(configureMpu()==0);
  bw::Profile p{};
  for(unsigned group:{1,10}){
    raw.reset();
    Status st{};
    for(unsigned turn=0;turn<40;turn++){
      for(unsigned i=0;i<4;i++)p.hw[i]=(turn+(turn&4 ? 3 : 1)*i)%4;
      CHECK(capture(p,st,turn%2 ? 72.5 : 74)==0);
      if(st.good%group==0){
        CHECK(raw.compute(st.good-group+1,st.good));
        CHECK(raw.result.words>3700*group && raw.result.n>0);
      }
    }
    CHECK(raw.consumed()==40 && raw.peak()==group);
  }
  for(int failed=0;failed<4;failed++){
    raw.reset();
    Status st{};
    CHECK(capture(p,st,72.5,failed)==33);
    CHECK(st.gateFault[failed]==mdual::BusFailure && !raw.ready() && !st.good);
    for(unsigned i=0;i<4;i++)CHECK(!wires[i&1].s[i].active);
    // A missed turn must not be skipped. A new series may reuse the workers.
    CHECK(capture(p,st,72.5)==34 && !raw.ready());
    st={};
    CHECK(capture(p,st,72.5)==0 && raw.ready()==1);
  }
  unsigned jobs=mpuRequest->sent;
  for(unsigned bad:{0,1,4}){
    raw.reset();
    Status st{};
    p.hw[0]=uint8_t(bad);
    CHECK(capture(p,st,74)==33 && !raw.ready() && mpuRequest->sent==jobs);
  }
  stopMpu();
  CHECK(!onlineMpu);
  {
    std::lock_guard<std::mutex> guard(mpuRequest->lock);
    mpuRequest->done=true;
    mpuRequest->ready.notify_one();
  }
  worker.join();
  delete mpuRequest;
  delete mpuDone;
  std::free(mpuBuffers);
  std::printf("MPU6500 driver: %u joined bus pairs, both directions, 1/10 turns,"
              " raw order, invalid maps, bus faults and recovery OK\n",jobs);
}
