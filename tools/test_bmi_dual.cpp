#include "../firmware/prime_lab/bmi_clock_witness.h"
// End-to-end virtual time test of the dual-wheel firmware. The producer
// models four overlapping physical windows per cell. It is independent of
// radio traffic, other boards' readiness and the duration of the computation.
// All angles, speeds, XYZ, clock errors, processing delays, radio delays and
// packet losses are synthetic test inputs. Airtime is serialized on one
// shared channel. The physical tracker, I²C buses and motors are out of scope.
#include "../firmware/prime_lab/bmi_defer.h"
#include "../firmware/prime_lab/bmi_dual_volley.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <deque>
#include <random>
#include <vector>

namespace bd {
// Inspect each record just before compute returns its slot to the producer.
// Validate also non-primes and both copies of repeated MPU samples.
struct QueueProbe {
  static const uint8_t* bytes(const Queue& q,unsigned turn,unsigned sensor,unsigned frames) {
    const auto& entry=q.ring[(turn-1)%kTurns];
    assert(entry.counts[sensor]==frames);
    return entry.bytes[sensor];
  }
};
} // namespace bd

namespace {
constexpr unsigned slots = 12, leader = slots-1, goal = 726;
constexpr unsigned step = 500; // microseconds per simulation tick
constexpr double rpm[2] = {74., 72.5};
#ifdef MPU_DUAL
constexpr bool mixed=true;
static_assert(bd::kFrames>=332, "full MPU6500 FIFO window required");
#else
constexpr bool mixed=false;
#endif
bool evenMpu=true; // #24 at ±8 g, bypass: 0 odd words out of 12,690 FIFO words
bool mpu(unsigned slot){return mixed && slot>=6;}
constexpr unsigned finalDrainUs=11000; // round up the separate MPU FIFO replay
unsigned faster;
using Time = uint32_t;

Time local(unsigned i, Time t) {
  // Different clock offsets and ±20 ppm drift. Leader wraps during the run.
  const int ppm = i == leader ? 0 : int(4*i)-20;
  return 0xf9000000u + 13712311u*i - 13712311u*leader + t +
         Time(int64_t(t)*ppm/1000000);
}

struct Packet {
  bd::Beacon beacon{};
  std::unique_ptr<bd::TableFrame> frame;
  Time submitted, eligible;
  unsigned bytes;
};
struct Received {
  std::shared_ptr<const Packet> packet;
  unsigned to;
  Time at;
};
// Optional replay of the passive P3 payload, separate from radio scheduling.
bool traceClocks=false;
struct Telemetry { int n=0; char buf[1460]{}; };
void add(Telemetry& o,const char* fmt,...){
  va_list ap;va_start(ap,fmt);
  int n=vsnprintf(o.buf+o.n,sizeof(o.buf)-o.n,fmt,ap);va_end(ap);
  assert(n>=0 && o.n+n<int(sizeof o.buf));o.n+=n;
}
struct Cell {
  bd::Sync sync;
  bd::ClockHistory history{};
  Time nextLog=0,claim=0;
  bd::DieReading die{};
  void log(unsigned session,unsigned i,Time t,bool end=false) const {
    Telemetry payload{};
    const int base=900+int(i)*8;
    payload.n=base;
    history.append(payload,session);
    if(payload.n>base)
      std::printf("clock %u %u %u %u %u %s\n",session,i,t,sync.group,end,payload.buf+base);
  }
  bd::Volley volley;
  bd::Queue q;
  std::vector<Received> controls, tables;
  Time txAt = 0, closeAt = 0, doneAt = 0, lastActive = 0;
  unsigned turns = 0, groups = 0, words = 0, checked = 0, duringCalc = 0;
  std::vector<unsigned> wordsAt{0}, closed{0};
};

// Reference geometry. Locations are in order of passage, not wiring order.
// Tangential tolerance ±3 mm on a 163 mm rim and radial tolerance ±2%.
double angle(unsigned sensor) {
  const double shift = 3./163*180/3.141592653589793;
  return (sensor%24)*15. + (sensor%2 ? -shift : shift);
}
double period(unsigned i) { return 60000000./rpm[i/6 ^ faster]; }
double turnStart(unsigned i, unsigned turn) {
  return ((turn-1) + (i<6 ? .06 : .13))*period(i);
}
Time edge(unsigned i, unsigned turn, bool close) {
  const double azimuth = angle(4*i + (close ? 3 : 0)) + (close ? 9. : -9.);
  return Time(std::lround(turnStart(i,turn) + azimuth/360*period(i)));
}

// Fixed sampling grid for each chip, independent of slot boundaries. Synthetic
// signed 16-bit values identify the sensor, turn, sample and axis, so a swap
// or stale buffer changes the reference sequence. No FIFO/I²C model here.
unsigned samples(unsigned i, unsigned turn, unsigned sensor) {
  double center = turnStart(i,turn) + angle(sensor)/360*period(i);
  double halfWidth = period(i)*9./360;
  const double spacing = mpu(i) ? 125. : 625.;
  auto before = [sensor,spacing](double t) { return int(std::ceil(t/spacing - (sensor%7)/7.)); };
  return before(center+halfWidth) - before(center-halfWidth);
}
uint16_t value(unsigned sensor, unsigned turn, unsigned j) {
  int bias = (sensor&1 ? -82 : 82); // radial offset near 1g, ±8g range
  // 8 kHz MPU FIFO contains both copies of every 4 kHz XYZ update. Vary
  // which half of the pair the first frame falls on. Preserve every word.
  if (mpu(sensor/4)) j=3*((j/3 + ((sensor+turn)&1))/2) + j%3;
  uint16_t raw=uint16_t(int((sensor*181+turn*17+j*73)%1801) - 900 + bias);
  // The model generates on the measured sensor grid. Queue and firmware
  // receive these codes unchanged. --full-lsb tests other chip revisions.
  return evenMpu && mpu(sensor/4) ? uint16_t(raw&0xfffeu) : raw;
}

void produce(Cell& c, unsigned i, Time since, bool active, Time now) {
  if (active) {
    // Once started, capture must never pause while the protocol advances.
    assert(!c.lastActive || c.lastActive+step==since);
    c.lastActive = since;
  }
  if (!c.closeAt && active && edge(i,c.turns+1,false)<=since) {
    // Once an entry is accepted, all four windows finish even if the last
    // snapshot is announced before the fourth window closes.
    assert(since-edge(i,c.turns+1,false)<step);
    c.closeAt = edge(i,c.turns+1,true) + (mpu(i)?finalDrainUs:0);
  }
  if (!c.closeAt || since<c.closeAt) return;
  uint8_t bytes[4][6*bd::kFrames];
  const uint8_t* ptr[4];
  uint16_t count[4];
  ++c.turns;
  for (unsigned s=0;s<4;s++) {
    unsigned sensor = i*4+s;
    ptr[s] = bytes[s];
    count[s] = samples(i,c.turns,sensor);
    assert(mpu(i)?(count[s]>=324 && count[s]<=332):(count[s]>=64 && count[s]<=67));
    for (unsigned j=0;j<3u*count[s];j++) {
      uint16_t code = value(sensor,c.turns,j);
      bytes[s][2*j] = uint8_t(code);
      bytes[s][2*j+1] = uint8_t(code>>8);
    }
    c.words += 3*count[s];
  }
  c.wordsAt.push_back(c.words);
  // Include the MPU drain in the budget from the last physical closing edge.
  c.closed.push_back(mixed?now-since+edge(i,c.turns,true):now);
  assert(c.q.push(c.turns,ptr,count));
  c.duringCalc += c.doneAt != 0;
  c.closeAt = 0;
}

// Independent sieve and value-by-value reference. Compute only after the
// common trigger, including for zero-hit batches. Check both interpretations.
void verify(Cell& c, unsigned i) {
  static const auto prime = [] {
    std::array<bool,65536> a{};
    std::fill(a.begin()+2,a.end(),true);
    for (unsigned j=2;j*j<a.size();j++)
      if (a[j]) for (unsigned k=j*j;k<a.size();k+=j) a[k]=false;
    return a;
  }();
  const unsigned first = c.sync.first, last = c.sync.last;
  assert(first==c.q.consumed()+1 && last<=c.turns);
  for (unsigned t=first;t<=last;t++) for(unsigned s=0;s<4;s++) {
    const unsigned sensor=4*i+s, frames=samples(i,t,sensor);
    const auto* p=bd::QueueProbe::bytes(c.q,t,s,frames);
    for (unsigned j=0;j<3*frames;j++)
      assert((p[2*j] | (p[2*j+1]<<8))==value(sensor,t,j));
  }
  assert(c.q.compute(first,last));
  const auto& r = c.q.result;
  assert(r.first==first && r.last==last && r.words==c.wordsAt[last]-c.wordsAt[first-1]);
  unsigned rawHits = 0, hits = 0;
  for (unsigned t=first;t<=last;t++) for (unsigned sensor=i*4;sensor<i*4+4;sensor++) {
    unsigned words = samples(i,t,sensor)*3;
    for (unsigned j=0;j<words;j++) {
      uint16_t raw = value(sensor,t,j);
      for (bool magnitude : {false,true}) {
        unsigned n = magnitude ? unsigned(std::abs(int(int16_t(raw)))) : raw;
        for (int delta : {0,-1,1}) {
          if (delta && (n%2 || (!n && delta<0))) continue;
          if (!prime[n+delta]) continue;
          if (magnitude) { assert(hits<r.n && r.values[hits]==n+delta); ++hits; }
          else ++rawHits;
        }
      }
    }
  }
  assert(hits==r.n && rawHits==r.rawHits);
  assert(!c.q.compute(first,last)); // a retransmitted trigger cannot recount
  c.checked += r.words;
}

struct Group {
  unsigned last[2] = {}, members = 0;
  Time low = UINT32_MAX, high = 0, planned = 0;
  Time cut = 0, confirmed = 0, airPlan = 0, airStart[slots]{}, rfStart[slots]{};
  unsigned aired = 0, assembled = 0;
  uint32_t checksums[2]{};
  std::vector<uint16_t> values[2];
  // One six-bit receipt mask per transmitted fragment, independent of the
  // firmware's own verification. Sender contributes its bit on physical TX.
  std::vector<uint8_t> onAir[slots];

  // The independent sieve already checked each list. Now build each complete
  // ordered sequence from its six sources, then check the lists and air bytes
  // of each of the six broadcasters against that reference, including repeats.
  void verifyAssembly(Cell* cells, unsigned i, unsigned group) {
    const auto& tab=cells[i].volley.table;
    if(!tab.assembled() || (assembled & (1u<<i)))return;
    unsigned w=i/6;
    unsigned wheelMask=63u<<(w*6);
    if(!(assembled & wheelMask)) {
      checksums[w]=tab.checksum;
      for(unsigned slot=6*w;slot<6*w+6;slot++){
        auto& c=cells[slot];
        assert(c.groups==group && !c.doneAt);
        const auto& r=c.q.result;
        assert(r.last==last[w]);
        values[w].insert(values[w].end(),r.values,r.values+r.n);
      }
    }
    assert(tab.checksum==checksums[w] && tab.total==values[w].size());
    for(unsigned j=0;j<tab.total;j++)assert(tab.at(j)==values[w][j]);
    assembled|=1u<<i;
    onAir[i].resize(std::max(1u,(tab.total+bd::TableFrame::chunk-1)/bd::TableFrame::chunk));
  }
  void checkAir(const bd::TableFrame& f, Time t){
    unsigned i=f.slot;
    assert(i<slots && assembled==0xfff && airStart[i]);
    const auto& list=values[i/6];
    assert(f.total==list.size() && f.part<onAir[i].size());
    const unsigned offset=f.part*bd::TableFrame::chunk;
    assert(f.n==std::min(bd::TableFrame::chunk,f.total-offset));
    assert(std::equal(f.values,f.values+f.n,list.begin()+offset));
    onAir[i][f.part]|=1u<<(i%6);
    if(!rfStart[i])rfStart[i]=t;
  }
};

// One shared 24 Mbps broadcast channel, 100 us per frame for MAC/PHY and
// contention overhead. No simultaneous on-air frames. A firmware send only
// accepts into the per-device three-item SW queue. The driver's 8 ms expiry
// is tested at handoff, never while the radio waits for the shared channel.
struct Radio {
  bd::Witness observers[3]{};
  Time nextReport=0;
  std::mt19937 observerNoise{44}; // independent of the simulated wheel traffic
  void report(Time t){
    for (unsigned k=0;k<3;k++){
      char msg[480]; // leave 980 B for fixed telemetry
      unsigned len=observers[k].format(msg,sizeof msg,501+k);
      if(len) std::printf("observer %u %u %s\n",k,t,msg);
    }
    nextReport=t+1000000;
  }
  void observe(const bd::Beacon& b,Time t){
    const uint8_t src[6]={0,1,2,3,4,5};
    const int ppm[]={11,-7,5};
    for(unsigned k=0;k<3;k++){
      if(observerNoise()%50==0 || t%13700000<12000)continue;
      Time at=t+50+observerNoise()%451;
      Time rx=0xff000000u+100000000u*k+at+Time(int64_t(at)*ppm[k]/1000000);
      bd::DieReading die{rx-at%1000000,int(350+k*10+at/10000000),true};
      auto& w=observers[k];
      if(w.receive(src,b,rx,die)){
        assert(!w.receive(src,b,rx+70,die));
        auto other=b;
        other.slot=0; other.tick+=1000000;
        assert(!w.receive(src,other,rx+80,die));
        char small[60];
        assert(!w.format(small,sizeof small,501+k));
      }
    }
    if(t>=nextReport)report(t);
  }
  static constexpr unsigned bins=128;
  std::vector<Received> arrivals[bins];
  std::deque<std::shared_ptr<Packet>> queues[slots];
  std::shared_ptr<Packet> pending[slots];
  Time deviceFree[slots]{}, idle=0;
  unsigned beaconLoss=0, dataLoss=0, rxPeak=0, tablePeak=0, rxOverflow=0;
  unsigned rejected=0, expired=0, dataFrames=0, airFrames=0, busy=0;
  std::mt19937 rng;
  const unsigned lossDenom;
  explicit Radio(unsigned seed, bool stress):rng(seed),lossDenom(stress?50:200){}

  bool enqueue(unsigned i,Time t, unsigned bytes, const bd::Beacon* beacon,
               const bd::TableFrame* frame){
    if(queues[i].size()>=3){++rejected;return false;}
    assert(bytes<=1470);
    auto p=std::make_shared<Packet>();
    p->submitted=t;p->eligible=t+500+rng()%1001;p->bytes=bytes;
    if(frame){
      assert(frame->slot==i);
      p->frame=std::make_unique<bd::TableFrame>(*frame);
    }else p->beacon=*beacon;
    queues[i].push_back(p);
    return true;
  }
  void schedule(const std::shared_ptr<Packet>& p, unsigned to, Time at){
    arrivals[((at+step-1)/step)%bins].push_back({p,to,at});
  }
  void advance(Time t, Cell* cells, std::vector<Group>& groups){
    // Model a single outstanding transmission per agent. A pending frame
    // may wait for another agent's packet to finish without expiring.
    for(;;){
      unsigned who=slots;
      for(unsigned i=0;i<slots;i++){
        auto& q=queues[i];
        if(!pending[i] && !q.empty()){
          Time handoff=std::max(deviceFree[i],q.front()->eligible);
          if(handoff>t)continue;
          if(handoff-q.front()->submitted>8000)++expired;
          else {
            pending[i]=q.front();
            pending[i]->eligible=handoff;
          }
          deviceFree[i]=handoff+1000;
          q.pop_front();
        }
        if(pending[i] && (who==slots || pending[i]->eligible<pending[who]->eligible))who=i;
      }
      if(who==slots || idle>t)break;
      auto p=std::move(pending[who]);
      Time start=std::max(idle,p->eligible),duration=100+(p->bytes+2)/3;
      busy+=duration;idle=start+duration;
      deviceFree[who]=std::max(deviceFree[who],idle+100);
      if(traceClocks && who==leader && !p->frame)observe(p->beacon,idle);
      if(p->frame){
        ++dataFrames;
        if(p->frame->kind==bd::TableFrame::Air){
          ++airFrames;
          groups.at(p->frame->group).checkAir(*p->frame,start);
        }
      }
      // Stochastic 0.5% or 2% loss per delivery, 12ms common outages, occasional
      // delayed duplicates and 50–500us of RX latency. Opposite-wheel frames
      // consume the same RF channel but never enter a table RX queue.
      for(unsigned to=0;to<slots;to++){
        if(who==to || (p->frame && who/6!=to/6))continue;
        if(rng()%lossDenom==0 || start%13700000<12000){
          ++(p->frame?dataLoss:beaconLoss);
          continue;
        }
        Time arrival=idle+50+rng()%451;
        schedule(p,to,arrival);
        if(rng()%300==0)schedule(p,to,arrival+55000);
      }
    }
    auto& bin=arrivals[(t/step)%bins];
    for(auto& rx:bin){
      assert(rx.at<=t && t-rx.at<step);
      auto& c=cells[rx.to];
      if (mpu(rx.to) && rx.to!=leader && !rx.packet->frame && rx.packet->beacon.slot!=leader)
        continue; // firmware filters peer beacons before the RX inbox
      auto& inbox=rx.packet->frame?c.tables:c.controls;
      unsigned& peak=rx.packet->frame?tablePeak:rxPeak;
      const unsigned depth=mpu(rx.to) && rx.to==leader && !rx.packet->frame ? bd::mpuControlDepth : 32;
      if(inbox.size()<depth)inbox.push_back(std::move(rx));
      else ++rxOverflow;
      peak=std::max(peak,unsigned(inbox.size()));
    }
    bin.clear();
  }
};

unsigned replay(unsigned n, unsigned fastWheel, bool stress=false, unsigned seed=0) {
  faster = fastWheel;
  const unsigned slower = 1-faster;
  std::unique_ptr<Cell[]> cells(new Cell[slots]());
  if(!seed)seed=1923+n;
  Radio radio(seed,stress);
  std::vector<Group> groups(goal+1);
  Time epoch = 0, elapsed = 0;
  const unsigned session=481+n;
  unsigned repairs=0;
  for (unsigned i=0;i<slots;i++) {
    auto& c = cells[i];
    c.q.reset();
    c.sync.reset(session,i,n,goal,local(i,0));
    c.txAt = i*1200;
  }
  for (Time t=0;t<900000000;t+=step) {
    radio.advance(t,cells.get(),groups);
    if (!epoch && cells[leader].sync.capture(local(leader,t)))
      epoch = t + cells[leader].sync.epoch - local(leader,t);
    bool done = true;
    for (unsigned i=0;i<slots;i++) {
      auto& c = cells[i];
      auto& s = c.sync;
      Time now = local(i,t);
      if (epoch) produce(c,i,t-epoch,s.capture(now),t);
      if (t%1000) { done=false; continue; } // 1ms worker cadence
      // The radio worker also does the counting. RX still timestamps packets
      // during that interval, while the other core keeps collecting windows.
      if (c.doneAt && c.doneAt>t) { done = false; continue; }
      if (c.doneAt) {
        verify(c,i);
        s.complete(now);
        if(traceClocks)c.history.record(session,bd::Compute,s.group,c.claim,s.duration,c.die,s.rawEcho);
        c.volley.prepare(s,session,i,c.q.result,now);
        c.doneAt = 0;
      }
      for (const auto& rx:c.controls) s.receive(rx.packet->beacon,local(i,rx.at));
      c.controls.clear();
      for (const auto& rx:c.tables){
        const auto& f=*rx.packet->frame;
        assert(f.slot/6==i/6 && f.slot!=i);
        if(f.kind==bd::TableFrame::Air && f.group==s.group)
          groups.at(f.group).onAir[f.slot].at(f.part)|=1u<<(i%6);
        c.volley.receive(s,f,rx.packet->bytes,local(i,rx.at));
      }
      c.tables.clear();
      unsigned prevPhase=s.phase;
      s.tick(now,c.q.ready());
      if(i==leader && prevPhase==bd::Collecting && s.phase==bd::Prepared)
        groups.at(s.group).cut=t;
      if(i==leader && prevPhase==bd::AirDone && s.confirmedGroup==s.group){
        groups.at(s.group).confirmed=t;
        for(const auto& parts:groups.at(s.group).onAir){
          assert(!parts.empty() && std::all_of(parts.begin(),parts.end(),[](uint8_t x){return x==63;}));
        }
      }
      c.volley.poll(s,now);
      if (s.fault) {
        std::fprintf(stderr,"N=%u t=%u slot=%u fault=%u phase=%u group=%u ready=%u consumed=%u\n",
                     n,t,i,unsigned(s.fault),unsigned(s.phase),s.group,c.q.ready(),c.q.consumed());
        std::abort();
      }
      if (s.due(now)) {
        c.claim=now;
        ++c.groups;
        assert(!c.doneAt && s.group==c.groups && s.group<=goal);
        auto& g = groups[s.group];
        unsigned wheel = i/6;
        assert(!g.last[wheel] || g.last[wheel]==s.last);
        assert(s.first==groups[s.group-1].last[wheel]+1);
        assert(s.last>=std::min(goal,s.first+n-1));
        assert(!g.members || g.planned==s.planned);
        assert(!(g.members & (1u<<i)));
        g.last[wheel]=s.last;
        g.members|=1u<<i;
        g.planned=s.planned;
        g.low=std::min(g.low,t);
        g.high=std::max(g.high,t);
        // Neither wheel may start until all twelve have a full prefix.
        for (unsigned k=0;k<slots;k++) {
          unsigned prev = groups[s.group-1].last[k/6];
          assert(cells[k].q.ready()>=std::min(goal,prev+n));
          if (k/6==wheel) assert(cells[k].q.ready()>=s.last);
        }
        // Scale computation with FIFO rate (2–3 ms per BMI turn or
        // 10–15 ms per MPU turn). Keep acquiring until storage is released.
        c.doneAt = t + (2000 + 250*(i%5))*(s.last-s.first+1)*(mpu(i)?5:1);
      }
      if (!c.doneAt) {
        if(c.volley.group && c.volley.group==s.group){
          auto& g=groups.at(s.group);
          g.verifyAssembly(cells.get(),i,s.group);
          if(s.phase==bd::AirDone)g.aired|=1u<<i;
          bd::TableFrame f{};
          if(unsigned len=c.volley.next(s,f,now)){
            unsigned w=i/6;
            assert(f.session==session && f.group==s.group && f.last==g.last[w] &&
                   f.first==groups[s.group-1].last[w]+1);
            bool accepted=radio.enqueue(i,t,len,nullptr,&f);
            const unsigned prior=c.volley.table.repairs;
            c.volley.sent(accepted,now);
            repairs+=c.volley.table.repairs-prior;
            if(accepted && f.kind==bd::TableFrame::Air && !g.airStart[i]){
              assert(g.assembled==0xfff && s.phase==bd::AirRunning);
              assert(!g.airPlan || g.airPlan==s.airPlanned);
              assert(c.volley.table.firstAir==now);
              g.airPlan=s.airPlanned;
              g.airStart[i]=t;
              if(traceClocks)c.history.record(session,bd::Reemit,s.group,now,0,c.die,s.rawEcho);
            }
          }
        }
        if(t>=c.txAt){
          auto packet = s.beacon(now);
          c.txAt = t + 15000;
          radio.enqueue(i,t,4+sizeof packet,&packet,nullptr);
        }
      }
      if(traceClocks && !s.finished && t>=c.nextLog){
        c.die={now,int(370+i+t/10000000u),true};
        c.history.record(session,bd::Periodic,s.group,now,0,c.die,s.rawEcho);
        c.log(session,i,t);
        c.nextLog=t+1000000;
      }
      done &= s.finished && !c.closeAt && !c.doneAt;
    }
    if (done) { elapsed = t-epoch; break; }
  }
  assert(elapsed>=600000000 && epoch && radio.beaconLoss && radio.dataLoss && repairs);
  if(traceClocks)radio.report(radio.idle);
  unsigned count = cells[leader].groups;
  unsigned spread = 0, extras = 0, peak = 0, captured = 0, checked = 0, pending = 0;
  unsigned confirmedByBoards = 0;
  unsigned capturedWords = 0, checkedWords = 0, pendingWords = 0, overlap = 0;
  unsigned wheelWords[2]{}, wheelPeaks[2]{}, wheelMaxTable[2]{};
  unsigned enqueueSpread=0, rfSpread=0, fromCut=0, fromCapture=0, singleLate=0, budgetLate=0;
  unsigned maxAir=0, maxTable=0, primes[2]{};
  std::vector<Time> durations;
  const Time periodMin=Time(60000000./rpm[0]);
  for (unsigned j=1;j<=count;j++) {
    const auto& g = groups[j];
    assert(g.members==0xfff && g.assembled==0xfff && g.aired==0xfff);
    assert(g.cut && g.confirmed && g.confirmed>g.cut);
    const auto& prev=groups[j-1];
    const unsigned budget=std::min(n,goal-std::min(prev.last[0],prev.last[1]));
    Time capture=0;
    for(unsigned i=0;i<slots;i++){
      assert(g.airStart[i] && g.rfStart[i] && g.rfStart[i]>=g.airStart[i]);
      // The last batch is eligible once both wheels reached R and each
      // advanced at least once. Earlier batches require N new turns each.
      unsigned needed=prev.last[i/6]+n;
      if(j==count)needed=std::max(prev.last[i/6]+1,std::min(goal,needed));
      capture=std::max(capture,cells[i].closed.at(needed));
      assert(cells[i].closed.at(g.last[i/6])<=g.cut);
    }
    for(unsigned w=0;w<2;w++){
      maxTable=std::max(maxTable,unsigned(g.values[w].size()));
      wheelMaxTable[w]=std::max(wheelMaxTable[w],unsigned(g.values[w].size()));
      primes[w]+=unsigned(g.values[w].size());
    }
    auto skew=[](const Time (&times)[slots]){
      auto pair=std::minmax_element(times,times+slots);
      return *pair.second-*pair.first;
    };
    enqueueSpread=std::max(enqueueSpread,skew(g.airStart));
    rfSpread=std::max(rfSpread,skew(g.rfStart));
    maxAir=std::max(maxAir,g.confirmed-*std::min_element(g.airStart,g.airStart+slots));
    fromCut=std::max(fromCut,g.confirmed-g.cut);
    Time dt=g.confirmed-capture;
    fromCapture=std::max(fromCapture,dt);
    singleLate+=dt>periodMin;
    budgetLate+=dt>periodMin*budget;
    durations.push_back(dt);
    spread=std::max(spread,g.high-g.low);
    extras += (g.last[faster]-groups[j-1].last[faster]==n+1 &&
               g.last[slower]-groups[j-1].last[slower]==n);
    if (j<count) assert(std::min(g.last[0],g.last[1])<goal);
  }
  assert(extras && spread<=12000 && enqueueSpread<=12000);
  unsigned finalTurns[2];
  for (unsigned w=0;w<2;w++) finalTurns[w]=groups[count].last[w]-groups[count-1].last[w];
  assert(finalTurns[slower]==(goal-1)%n+1); // group 73 really did process the six remaining turns
  for (unsigned i=0;i<slots;i++) {
    const auto& c = cells[i];
    unsigned used = groups[count].last[i/6];
    unsigned expected = 0;
    while (edge(i,expected+1,false)<=c.lastActive) ++expected;
    assert(c.turns==expected);
    if(traceClocks)c.log(session,i,elapsed,true);
    confirmedByBoards+=c.sync.confirmedGroup;
    assert(c.sync.finished && c.sync.confirmedGroup==count);
    assert(c.groups==count && used>=goal && c.q.consumed()==used && c.q.ready()==c.turns);
    assert(c.checked==c.wordsAt[used]);
    peak=std::max(peak,unsigned(c.q.peak()));
    wheelPeaks[i/6]=std::max(wheelPeaks[i/6],unsigned(c.q.peak()));
    wheelWords[i/6]+=c.checked;
    captured+=4*c.turns;
    checked+=4*used;
    pending+=4*(c.turns-used);
    capturedWords+=c.words;
    checkedWords+=c.checked;
    pendingWords+=c.words-c.wordsAt[used];
    overlap+=c.duringCalc;
  }
  assert(captured==checked+pending && capturedWords==checkedWords+pendingWords);
  assert(peak<bd::kTurns && overlap);
  std::printf("N=%u rpm=%.1f/%.1f loss=%.1f%% seconds=%.3f groups=%u turns=%u/%u extra_groups=%u final=%u/%u "
              "windows=%u processed=%u tail=%u words=%u processed_words=%u tail_words=%u "
              "peak=%u/%u worst_start_us=%u pushes_during_calc=%u\n",
              n,rpm[faster],rpm[slower],100./radio.lossDenom,elapsed/1e6,count,groups[count].last[0],groups[count].last[1],
              extras,finalTurns[0],finalTurns[1],
              captured,checked,pending,capturedWords,checkedWords,pendingWords,
              peak,bd::kTurns,spread,overlap);
  std::sort(durations.begin(),durations.end());
  std::printf("  confirmed=%u/%u primes=%u/%u largest_table=%u frames=%u air=%u repairs=%u "
              "rx_peak=%u/%u loss_control=%u loss_table=%u overflow=%u rejected=%u expired=%u busy=%.1f%%\n"
              "  skew_enqueue_us=%u skew_rf_us=%u air_max_ms=%.1f cut_max_ms=%.1f "
              "capture_p95_ms=%.1f capture_max_ms=%.1f over_one_turn=%u over_budget=%u\n",
              confirmedByBoards,slots*count,primes[0],primes[1],maxTable,radio.dataFrames,
              radio.airFrames,repairs,radio.rxPeak,radio.tablePeak,radio.beaconLoss,
              radio.dataLoss,radio.rxOverflow,radio.rejected,radio.expired,100.*radio.busy/(epoch+elapsed),
              enqueueSpread,rfSpread,maxAir/1000.,fromCut/1000.,
              durations[(count*95-1)/100]/1000.,fromCapture/1000.,singleLate,budgetLate);
  if(mixed)std::printf("  mixed=BMI160/MPU6500 hz=1600/8000 wheel_words=%u/%u wheel_peak=%u/%u "
                       "wheel_largest=%u/%u seed=%u final_drain_us=%u lsb=%s\n",
                       wheelWords[0],wheelWords[1],wheelPeaks[0],wheelPeaks[1],
                       wheelMaxTable[0],wheelMaxTable[1],seed,finalDrainUs,evenMpu?"even":"full");
  std::fflush(stdout);
  assert(!radio.rxOverflow);
  return budgetLate;
}
} // namespace

int main(int argc,char** argv) {
  bool stress=false, requestedMixed=false, sensitivity=false;
  for(int i=1;i<argc;i++){
    if(!std::strcmp(argv[i],"--stress"))stress=true;
    else if(!std::strcmp(argv[i],"--mixed"))requestedMixed=true;
    else if(!std::strcmp(argv[i],"--clock-test"))traceClocks=true;
    else if(mixed && !std::strcmp(argv[i],"--full-lsb"))evenMpu=false;
    else if(!std::strcmp(argv[i],"--sensitivity"))sensitivity=true;
    else return 2;
  }
  if(requestedMixed!=mixed){
    std::fprintf(stderr,"Use --mixed with a -DMPU_DUAL build only. Run tools/test_bmi_dual.py --mixed.\n");
    return 2;
  }
  // Keep all integrity assertions fatal. Finish all timing profiles before
  // reporting a nonzero exit on any overrun, including for new seeds.
  unsigned late=0;
  if(traceClocks){
    if(!mixed || sensitivity || stress)return 2;
    late+=replay(1,1,true);
    late+=replay(10,1,true);
  } else if(sensitivity) {
    if(!mixed || stress)return 2;
    for(unsigned seed : {502u,92313u})
      for(unsigned fast : {0u,1u})late+=replay(1,fast,true,seed);
  } else {
    for(unsigned fast : {0u,1u}) {
      late+=replay(1,fast);
      late+=replay(10,fast);
    }
    if(stress)for(unsigned fast=0;fast<(mixed?2u:1u);fast++) {
      late+=replay(1,fast,true);
      late+=replay(10,fast,true);
    }
  }
  if(late)std::fprintf(stderr,"%u groups exceeded the turn budget\n",late);
  return late?EXIT_FAILURE:EXIT_SUCCESS;
}
