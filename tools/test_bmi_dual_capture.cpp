// zig c++ -std=c++17 -O2 tools/test_bmi_dual_capture.cpp -o build/test_bmi_dual_capture.exe
// Real BMI_DUAL parser, FIFO gates, producer, control task and telemetry.
// The mock runs one board as the leader and eleven complete radio peers.
#ifdef NDEBUG
#undef NDEBUG
#endif
#define BMI_WINDOWS
#define BMI_RADIO
#define BMI_AIR_REPLAY
#define BMI_DUAL
#include "bmi_mock.h"
#include "../firmware/prime_lab/bmi_dual_volley.h"
#include <deque>
#include <algorithm>
#include <new>
#include <string>
#include <vector>
using std::isfinite;
using QueueHandle_t = int;
using portMUX_TYPE = int;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(x) ((void)(x))
#define portEXIT_CRITICAL(x) ((void)(x))
constexpr int pdTRUE=1, pdPASS=1, MALLOC_CAP_SPIRAM=1, MALLOC_CAP_8BIT=2;
static void* heap_caps_calloc(size_t a, size_t b, int) { return calloc(a,b); }
static int xTaskCreatePinnedToCore(void(*)(void*),const char*,int,void*,int,void*,int core) {
  assert(core==0);
  return pdPASS;
}
static size_t packetSize;
static std::deque<std::vector<uint8_t>> inbox;
static int xQueueCreate(int count,size_t size) {
  assert(count==32);
  packetSize=size;
  return 1;
}
static void xQueueReset(int) { inbox.clear(); }
static int xQueueSend(int,const void* frame,int) {
  const auto *p=static_cast<const uint8_t*>(frame);
  inbox.emplace_back(p,p+packetSize);
  assert(inbox.size()<=32);
  return pdTRUE;
}
static int xQueueReceive(int,void* frame,int) {
  if(inbox.empty())return 0;
  memcpy(frame,inbox.front().data(),packetSize);
  inbox.pop_front();
  return pdTRUE;
}
static bd::Sync peers[bd::leader];
static bd::Volley volleys[bd::leader];
static void broadcast(const bd::TableFrame& f,unsigned len){
  for(unsigned k=0;k<bd::leader;k++)
    if(k!=f.slot)volleys[k].receive(peers[k],f,len,now);
}
static uint32_t deadline;
namespace group {
bool wheelReady(){return true;}
uint32_t wheelTxFailures(){return 0;}
bool wheelSend(const uint8_t* data,int len){
  if(!memcmp(data,"BDT2",4)){
    bd::TableFrame f{};
    assert(len>=40 && len<=int(sizeof f));
    memcpy(&f,data,len);
    assert(f.slot==bd::leader);
    broadcast(f,len);
    return true;
  }
  bd::Beacon b;
  assert(len==4+sizeof b && !memcmp(data,"BDS2",4));
  memcpy(&b,data+4,sizeof b);
  assert(b.slot==bd::leader && b.magic==bd::magic && !b.fault);
  if(b.planned)deadline=b.planned;
  for(auto& p:peers)p.receive(b,now);
  return true;
}
}
#include "../firmware/prime_lab/bmi25_four.h"

static unsigned currentTurn;
static const unsigned channelTag[]={11,13,17,19};
static const unsigned turnTag[]={23,29,31,37,41,43,47,53,59,61};
static double omega;
static void sensorReading(bool second,unsigned addr,uint8_t* b){
  // Synthetic acceleration for map 3412, 15 degrees between sensor centres.
  unsigned slot=(2*addr+second+2)%4;
  double a=(now-140)*1e-6*omega-slot*bw::tau/24;
  int16_t xyz[]={int16_t(lround(4096*(.163*omega*omega/9.80665-cos(a)))),
                 int16_t(lround(4096*sin(a))),0};
  memcpy(b,xyz,6);
}
static void fifoReading(bool second,unsigned addr,unsigned time,uint8_t* b){
  unsigned hw=2*addr+second;
  unsigned frame=(time-bmi25::bus(hw).flush[addr])/625;
  uint16_t xyz[]={uint16_t(-int(channelTag[hw])),uint16_t(frame%2?2:6),
                  uint16_t(turnTag[currentTurn-1])};
  memcpy(b,xyz,6);
}
static bw::Plan plan(){
  bw::Plan p{};
  p.period=bmi25::period;
  p.width=bmi25::width;
  for(unsigned i=0;i<4;i++)p.entry[i]=now+30000+p.period*i/24;
  return p;
}

static bool driving;
static uint32_t stopAt, nextTurn, nextBeacon;
static std::vector<uint16_t> expected;
static unsigned words;
static void tick(unsigned){
  using namespace bmi25;
  if(omega){
    // Producer-only replay. Let the real tracker choose the start of every
    // window, with the global origin supplied by a mock control task.
    assert(now<stopAt && !published.fault && !published.miss);
    if(streaming.run && !dualPublished.accepting){
      dualPublished.run=streaming.run;
      dualPublished.origin=now+650000;
      dualPublished.accepting=true;
    }
    if(published.armed==10)throw Finished{};
    currentTurn=rawQueue->ready()+1;
    return;
  }
  if(!driving)return; // no nested callbacks from the mock I2C delays
  assert(now<stopAt && !dualPublished.fault);
  if(!deadline || now<deadline){
    assert(!rawQueue->consumed() && !rawQueue->result.words);
    assert(!dualPublished.groups && !dualPublished.hits);
  }
  if(dualPublished.finished)throw Finished{};
  if(dualPublished.accepting && now>=dualPublished.origin && now>=nextTurn &&
      currentTurn<streaming.target){
    ++currentTurn;
    nextTurn=now+period;
    driving=false;
    Page page{};
    assert(enqueueGates(plan(),page,requested,published)==0);
    assert(rawQueue->ready()==currentTurn);
    for(unsigned hw:{2u,3u,0u,1u}){ // 3412 follows the physical map
      const auto& g=gate[hw];
      assert(g.valid && g.prefix>0 && g.end>g.prefix);
      assert((g.end-g.prefix)/6>=64 && (g.end-g.prefix)/6<=65);
      for(unsigned i=g.prefix/6+1;i<=g.end/6;i++){
        words+=3;
        expected.push_back(channelTag[hw]);
        expected.push_back(i%2?2:5);
        expected.push_back(i%2?3:7);
        expected.push_back(turnTag[currentTurn-1]);
      }
    }
    memset(bytes,0,4*1024); // next capture may immediately overwrite FIFO buffers
    driving=true;
  }
  for(unsigned i=0;i<bd::leader;i++){
    auto& p=peers[i];
    auto& v=volleys[i];
    p.tick(now,currentTurn);
    assert(!p.fault);
    if(p.due(now)){
      p.complete(now);
      static bd::Result sample;
      sample.first=p.first; sample.last=p.last;
      sample.n=i+1;
      for(unsigned k=0;k<sample.n;k++)sample.values[k]=i<6?17:23;
      v.prepare(p,streaming.run,i,sample,now);
    }
    v.poll(p,now);
    bd::TableFrame packet;
    if(unsigned len=v.next(p,packet,now)){
      v.sent(true,now);
      broadcast(packet,len);
      const auto old=dualRadio->head;
      assert(onWheelFrame((const uint8_t*)&packet,len));
      assert(dualRadio->head==old+(i>=6));
    }
    if(now>=nextBeacon){
      auto b=p.beacon(now);
      uint8_t frame[4+sizeof b]={'B','D','S','2'};
      memcpy(frame+4,&b,sizeof b);
      assert(onWheelFrame(frame,sizeof frame));
    }
  }
  if(now>=nextBeacon)nextBeacon=now+15000;
}

static std::string profile(unsigned revision,const char* map="3412"){
  std::string s="BD2 61 "+std::to_string(revision)+" "+map;
  for(int i=0;i<4;i++)s+=" 0 0 0 1 0 0 0 0 1 0.163 "+std::to_string(15*i);
  return s;
}
static void trial(unsigned n){
  using namespace bmi25;
  unsigned revision=100+n;
  std::string command=profile(revision)+" 11 "+std::to_string(n)+" "+std::to_string(n);
  assert(receive(command.c_str(),61) && receive(command.c_str(),61));
  assert(receive((profile(revision+1)+" 0 1 240").c_str(),61));
  assert(requestedDual.run==revision && requestedDual.slot==11 && requestedDual.n==n);
  assert(requested.revision==revision && requestedDual.target==n);
  streaming=requestedDual;
  published={};
  for(auto hw:requested.hw)published.mapCode=10*published.mapCode+hw+1;
  assert(published.mapCode==3412);
  for(unsigned i=0;i<bd::leader;i++){
    peers[i].reset(revision,i,n,n,now);volleys[i].group=0;
  }
  deadline=nextTurn=nextBeacon=currentTurn=words=0;
  expected.clear();
  stopAt=now+15000000;
  driving=true;
  try { dualTask(nullptr); } catch(Finished&) {}
  driving=false;
  assert(deadline && dualPublished.started>=deadline && dualPublished.finished);
  assert(dualPublished.groups==1 && dualPublished.first==1 && dualPublished.last==n);
  assert(dualPublished.consumed==n && dualPublished.ready==n && dualPublished.peak==n);
  assert(published.armed==n && published.good==n);
  for(auto ok:published.ok)assert(ok==n);
  assert(dualPublished.words==words && dualPublished.hits==expected.size());
  assert(dualPublished.formed==1 && dualPublished.reemitted==1 && dualPublished.confirmed==1);
  assert(dualPublished.total==45+expected.size() && dualPublished.maxCycle);
  for(auto& v:volleys)assert(v.table.aired());
  for(unsigned j=0;j<45;j++)assert(dualRadio->volley.table.at(j)==23);
  for(unsigned j=0;j<expected.size();j++)assert(dualRadio->volley.table.at(45+j)==expected[j]);
  assert(std::equal(expected.begin(),expected.end(),rawQueue->result.values));
  Out o{};
  tel(o);
  assert(strstr(o.buf,"\"clk\":[") && clockHistory.run==revision);
  unsigned marked[3]={};
  for(unsigned k=0;k<clockHistory.seq && k<bd::ClockHistory::depth;k++){
    const auto& row=clockHistory.rows[k];
    assert(!row.echo.valid); // slot 11 is the reference, never a fake zero-delay observation
    ++marked[row.kind];
    if(row.kind==bd::Compute)assert(row.at==dualPublished.started && row.duration==dualPublished.duration);
    if(row.kind==bd::Reemit)assert(row.at==dualPublished.airStart);
  }
  assert(marked[0] && marked[1]==1 && marked[2]==1);
  Out full{}; full.n=1440;
  clockHistory.append(full,revision);
  assert(full.n==1440);
  clockHistory.append(full,revision+1);
  assert(full.n==1440);
  assert(strstr(o.buf,"\"done\":true") && strstr(o.buf,"\"tail\":0,"));
  assert(strstr(o.buf,"\"map\":3412,") && strstr(o.buf,"\"now_v\":2,"));
  assert(receive("BW1 61 0",61) && !requested.revision && !requestedDual.run);
  printf("N=%u windows=%u words=%u ABS=%u telemetry=%d bytes\n",n,4*n,words,dualPublished.hits,o.n);
}

static void producer(double rpm){
  using namespace bmi25;
  rawQueue->reset();
  streaming={};
  dualPublished={};
  published={};
  assert(receive((profile(200)+" 11 10 10").c_str(),61));
  stopAt=now+20000000;
  omega=bw::tau*rpm/60;
  try {run(nullptr);} catch(Finished&) {}
  omega=0;
  assert(published.good==10 && published.mapCode==3412);
  assert(rawQueue->ready()==10 && !rawQueue->consumed() && !rawQueue->result.words);
  assert(fabs(published.period-60000000/rpm)<1000);
  for(unsigned n:published.ok)assert(n==10);
  assert(receive("BW1 61 0",61));
  printf("%.2f rpm: 40/40 predicted windows, period=%u us\n",rpm,published.period);
}

int main(){
  using namespace bmi25;
  assert(beginDual() && configure(2)==0);
  for(const char* suffix:{" 12 1 1"," 0 3 10"," 0 10 9"," 0 1 3001"," 0 1 5 junk"}){
    assert(receive((profile(1)+suffix).c_str(),61) && !requested.revision);
  }
  assert(receive((profile(1,"3123")+" 0 1 1").c_str(),61) && !requested.revision);
  char order[]="1234";
  do{
    assert(receive((profile(1,order)+" 0 1 1").c_str(),61) && requested.revision==1);
    for(int j=0;j<4;++j)assert(requested.hw[j]+1==order[j]-'0');
    assert(receive("BW1 61 0",61) && !requested.revision);
  }while(std::next_permutation(order,order+4));
  assert(receive((profile(1)+" 0 1 1").c_str(),62) && !requested.revision);
  trial(1);
  trial(10);
  rawQueue->reset();
  Status st{};
  Page page{};
  auto bad=plan();
  bad.width=106250; // more than 1020 bytes including prefix
  assert(enqueueGates(bad,page,requested,st)==33);
  assert(page.sensor[0].full && !rawQueue->ready() && !st.good && st.armed==1);
  assert(enqueueGates(plan(),page,requested,st)==34 && !rawQueue->ready());
  producer(74);
  producer(72.53);
  rawQueue->~Queue();
  dualRadio->~DualRadio();
  free(dualRadio);
  free(rawQueue);
  free(bytes);
}
