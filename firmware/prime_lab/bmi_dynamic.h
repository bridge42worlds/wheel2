#pragma once
// Included inside p3::bmi25. Only this task touches the BMI160 buses.
static portMUX_TYPE bwLock=portMUX_INITIALIZER_UNLOCKED;
static bw::Profile requested;
#ifdef BMI_DUAL
struct DualConfig { uint32_t run,slot,n,target; };
static DualConfig requestedDual;
#elif defined(BMI_RADIO)
#include "bmi_radio.h"
static void capture(unsigned n){buffers->tx.push(n);}
#endif
struct Status {
  unsigned rev,armed,good,miss,unstable,period,width,spread,counts[4],ok[4],fault,raw,absHits;
  unsigned mapCode;
#ifdef MPU_DUAL
  unsigned fifoPeak,drains,gateFault[4];
#endif
};
static Status published;
#if defined(BMI_RADIO) && !defined(BMI_DUAL)
// Stationary wheel only. The server sends a relative delay to the common
// epoch. Only the phase source is replaced; use the normal FIFO and radio.
#ifdef BMI_SIM
static uint32_t simEpoch,simSchedule;
#endif
static unsigned requestedLimit=241;
static unsigned activeLimit;
struct Diagnostics {
  unsigned frames[4],io,late,full,off,peak,calc,first,actual[4],last;
  unsigned validMask,empty; // Last capture by hardware channel, cumulative complete zero captures.
  unsigned emptyWindows[4]; // Per hardware channel, even when another window failed.
};
static Diagnostics metrics;
static EdgeStats edgeStats;
#endif
static bw::Track tracking;
static bool parseMap(const char* digits,bw::Profile& p){
  unsigned used=0;
  for(unsigned i=0;i<4;i++){
    if(digits[i]<'1'||digits[i]>'4')return false;
    unsigned hw=digits[i]-'1';
    if(used&(1u<<hw))return false;
#ifdef MPU_DUAL
    // The dedicated 8 kHz MPU FIFO worker cannot overlap gates on one bus.
    if(i && (p.hw[i-1]&1)==(hw&1))return false;
#endif
    used|=1u<<hw;
    p.hw[i]=hw;
  }
  return true;
}
static bool receive(const char* line,unsigned me){
#if defined(BMI_RADIO) && !defined(BMI_DUAL)
  wheel::Mode mode=wheel::Mode::U1;
#endif
#ifdef BMI_SIM
  unsigned deviceId,rev,idx,ms,cycles,schedule; char extra;
  char digits[5]={};
  bool routed=!strncmp(line,"BWS2 ",5);
  if(routed || !strncmp(line,"BWS1 ",5)){
    bw::Profile sim{};
    if(routed){
      int used=0;
      if(sscanf(line,"BWS2 %u %u %u %u %u %u %4s%n",&deviceId,&rev,&idx,&ms,&cycles,&schedule,digits,&used)!=7
          || !used || !parseMap(digits,sim) || !parseMode(line+used,mode))return true;
    }else if(sscanf(line,"BWS1 %u %u %u %u %u %u %c",&deviceId,&rev,&idx,&ms,&cycles,&schedule,&extra)!=6)return true;
    if(deviceId!=me||schedule>31||!rev||idx>=6||ms<6500||ms>20000||!cycles||cycles>=turns)return true;
    uint32_t epoch=micros()+1000u*ms;
    portENTER_CRITICAL(&bwLock);
    if(requested.revision!=rev){
      sim.revision=rev;requested=sim;requestedSlot=idx;simEpoch=epoch;requestedLimit=cycles+1;simSchedule=schedule;
      requestedMode=mode;
    }
    portEXIT_CRITICAL(&bwLock);
    return true;
  }
  if(strncmp(line,"BW1 ",4)||atoi(line+4)!=int(me))return false;
  if(strcmp(strchr(line+4,' ')?strchr(line+4,' '):""," 0"))return true;
#endif
#ifdef BMI_DUAL
  const bool mapped=!strncmp(line,"BD2 ",4);
#else
  const bool mapped=!strncmp(line,"BW2 ",4);
#endif
  if(!mapped && strncmp(line,"BW1 ",4))return false;
  char* end=nullptr;
  unsigned device=strtoul(line+4,&end,10);
  if(device!=me)return true;
  const char* cur=end;
  bw::Profile p{};
  p.revision=strtoul(cur,&end,10);
  if(end==cur)return true;
  if(mapped){
    if(!p.revision || *end!=' ')return true;
    if(!parseMap(end+1,p))return true;
    end+=5;
    if(*end!=' ')return true;
  }
  if(p.revision){
    for(auto& s:p.s){
      for(float* block:{s.bias,s.inward,s.axis,&s.radius,&s.deg}){
        int n=(block==&s.radius||block==&s.deg)?1:3;
        for(int k=0;k<n;k++){
          cur=end;block[k]=strtof(cur,&end);
          if(cur==end||!isfinite(block[k]))return true;
        }
      }
    }
    if(!bw::valid(p))return true;
  }
#ifdef BMI_DUAL
  DualConfig dual{p.revision};
  if(p.revision){
    if(!mapped || p.revision>0x7fffffffu)return true;
    for(auto field:{&dual.slot,&dual.n,&dual.target}){
      if(*end!=' ' || end[1]<'0' || end[1]>'9')return true;
      *field=strtoul(end+1,&end,10);
    }
#ifdef MPU_DUAL
    if(dual.slot<6)return true;
#endif
    if(dual.slot>=12 || (dual.n!=1 && dual.n!=10) || dual.target<dual.n || dual.target>3000)return true;
  }
#elif defined(BMI_RADIO)
  unsigned index=6,cyclesWanted=240;
  if(p.revision){
    cur=end;index=strtoul(cur,&end,10);
    if(cur==end||index>=6)return true;
    if(*end){
      cur=end;cyclesWanted=strtoul(cur,&end,10);
      if(cur==end || cyclesWanted==0 || cyclesWanted>=turns)return true;
      if(!parseMode(end,mode))return true;
      end+=strlen(end);
    }
  }
#endif
  if(*end)return true;
  portENTER_CRITICAL(&bwLock);
#ifdef BMI_DUAL
  // Repeated start datagrams are idempotent. Reconfiguration requires BW1 stop.
  if(!p.revision || !requested.revision){
    requested=p;requestedDual=dual;
  }
#else
  requested=p;
#ifdef BMI_RADIO
  requestedSlot=index;requestedLimit=cyclesWanted+1;requestedMode=mode;
#endif
#endif
  portEXIT_CRITICAL(&bwLock);
  return true;
}
#ifdef MPU_DUAL
#include "mpu_dual_driver.h"
#endif
static bool sample(const bw::Profile& p){
  int16_t xyz[4][3];uint32_t t[4];
  for(unsigned i=0;i<4;i++){
    uint8_t b[6];uint32_t start=micros();
#ifdef MPU_DUAL
    MpuIO io;
    if(!mdual::readXYZ(io,p.hw[i],b))return false;
#else
    if(!read(p.hw[i],0x12,b,6))return false;
#endif
    unsigned dt=micros()-start;
    if(dt>1800)return false;
    t[i]=start+dt/2;
    for(unsigned a=0;a<3;a++)xyz[i][a]=int16_t(b[2*a]+256*b[2*a+1]);
  }
  return tracking.add(p,t,xyz);
}
#ifndef MPU_DUAL
static void readGates(const bw::Plan& plan,Page& p,const bw::Profile& profile){
  const auto& hw=profile.hw;
  __atomic_store_n(&quietUntil18,plan.entry[3]+plan.width+16000,__ATOMIC_RELEASE);
  openGate(hw[0],plan.entry[0]);
  for(unsigned i=0;i<4;i++){
    if(i<3)openGate(hw[i+1],plan.entry[i+1]);
    closeGate(hw[i],plan.entry[i],p.sensor[hw[i]],plan.width);
  }
}
#endif
#ifdef BMI_DUAL
#include "bmi_dual.h"
#else
#ifdef BMI_RADIO
static unsigned computeUs;
#endif
static bool acquire(const bw::Plan& plan,Page& p,const bw::Profile& profile){
  const auto& hw=profile.hw;
  readGates(plan,p,profile);
#ifdef BMI_RADIO
  uint32_t started=micros();
#endif
  bool all=true;
  for(unsigned i=0;i<4;i++){
    if(gate[hw[i]].valid)analyze(hw[i],p.sensor[hw[i]]);
    else all=false;
  }
#ifdef BMI_RADIO
  computeUs=micros()-started;
#endif
  p.complete+=all;
  return all;
}
static void run(void*){
#ifdef BMI_RADIO
  auto& batch=buffers->tx;
#endif
  static Page page;
  bw::Profile p{};
  Status st{};
  uint32_t last=0;
  bool seen=false;
#ifdef BMI_RADIO
#ifdef BMI_SIM
  uint32_t epoch=0;
#endif
  unsigned limit=0;
  Diagnostics diag{};
#endif
  for(;;){
    portENTER_CRITICAL(&bwLock);
    bool change=requested.revision!=p.revision;
    if(change)p=requested;
#ifdef BMI_RADIO
    unsigned slot=requestedSlot;
    if(change){
      limit=activeLimit=requestedLimit;
      activeMode=batch.mode=requestedMode;
#ifdef BMI_SIM
      epoch=simEpoch;batch.schedule=simSchedule;
#else
      batch.schedule=30;
#endif
    }
    metrics=diag;edgeStats=edges;
#endif
    published=st;
    portEXIT_CRITICAL(&bwLock);
    if(change){
#ifdef BMI_RADIO
      batch.rev=0;
      if(mailbox)xQueueOverwrite(mailbox,&batch);
#endif
      page={};st={};seen=false;tracking.clear();
#ifdef BMI_RADIO
      diag={};edges={};edgeMode=batch.schedule;
#endif
      if(!p.revision){
        for(unsigned i=0;i<4;i++)set(i,0x47,0);
      }else{
        for(auto ch:p.hw)st.mapCode=10*st.mapCode+ch+1;
        st.fault=configure(2); // range index 2 = +/-8 g
#ifdef BMI_RADIO
        if(!mailbox)st.fault|=16;
        if(!st.fault)for(unsigned i=0;i<4;i++)
          diag.actual[i]=lround(62500.0*ticks[i]/clockUs[i]*1000.0); // millihertz
#endif
        if(!st.fault)st.rev=p.revision;
      }
      continue;
    }
    if(!st.rev||st.fault||st.armed>=turns){delay(100);continue;}
#ifdef BMI_RADIO
    if(st.armed>=limit){delay(50);continue;}
#endif
#ifdef BMI_SIM
    bw::Plan plan{};
    plan.period=period;plan.width=width;
    for(unsigned i=0;i<4;i++)plan.entry[i]=epoch+period*st.armed+(period*(slot*4+i)+12)/24;
    int32_t lead=int32_t(plan.entry[0]-micros());
    if(lead>84000){delay(10);continue;}
    if(lead<15000){st.miss++;st.fault|=32;continue;}
    bool locked=true;
#else
    if(!sample(p)){tracking.clear();st.unstable++;delay(20);continue;}
    bw::Plan plan{};
    uint32_t now=micros();
    bool locked=tracking.predict(p,now,plan);
#endif
    if(!locked){
      if(tracking.n==bw::Track::size)st.unstable++;
    }else{
      st.period=plan.period;st.width=plan.width;st.spread=lroundf(plan.spread*1000);
      int32_t ahead=int32_t(plan.entry[0]-micros());
      if(ahead>=15000 && ahead<=85000 && (!seen||plan.entry[0]-last>plan.period/2)){
        if(seen){
          unsigned delta=plan.entry[0]-last;
          if(delta>plan.period*3/2)st.miss+=(delta+plan.period/2)/plan.period-1;
        }
        last=plan.entry[0];seen=true;
#ifdef BMI_RADIO
        batch.n=0;
        batch.valid=acquire(plan,page,p);
        batch.rev=p.revision;batch.at=millis();batch.period=plan.period;
        batch.turn=st.armed+1;batch.slot=slot;
#ifdef BMI_RADIO
        if(!st.armed)diag.first=batch.n;
        diag.last=batch.n;
        diag.calc=max(diag.calc,computeUs);
        diag.validMask=diag.io=diag.late=diag.full=diag.off=0;
        for(unsigned i=0;i<4;i++){
          auto& r=page.sensor[i];diag.frames[i]=r.frames;
          if(gate[i].valid){
            diag.validMask|=1u<<i;
            if(st.counts[i]==r.mag.direct+r.mag.below+r.mag.above)diag.emptyWindows[i]++;
          }
          diag.io+=r.io;diag.late+=r.late;diag.full+=r.full;diag.off+=r.off;
          diag.peak=max(diag.peak,r.peak);
        }
#endif
        if(!batch.valid)batch.n=0;
        else if(!batch.n)diag.empty++;
        if(mailbox)xQueueOverwrite(mailbox,&batch);
#else
        acquire(plan,page,p);
#endif
        st.armed++;st.good=page.complete;st.absHits=st.raw=0;
        for(unsigned i=0;i<4;i++){
          auto& r=page.sensor[i];
          st.ok[i]=r.ok;
          st.counts[i]=r.mag.direct+r.mag.below+r.mag.above;
          st.absHits+=st.counts[i];st.raw+=r.raw.direct+r.raw.below+r.raw.above;
        }
#ifdef BMI_RADIO
        if(st.armed==limit)for(unsigned i=0;i<4;i++)set(i,0x47,0);
#else
        if(st.armed==turns)for(unsigned i=0;i<4;i++)set(i,0x47,0);
#endif
        continue;
      }
    }
    delay(23);
  }
}
static void tel(Out& o){
  portENTER_CRITICAL(&bwLock);
  auto r=published;
#ifdef BMI_RADIO
  auto d=metrics;auto timing=radioTiming;auto ed=edgeStats;auto target=activeLimit;auto mode=activeMode;
#endif
#ifdef BMI_RADIO
  auto m=stats;
#endif
  portEXIT_CRITICAL(&bwLock);
  add(o,",\"s\":[],\"bw\":{\"rev\":%u,\"armed\":%u,\"good\":%u,\"miss\":%u,\"unstable\":%u,\"period\":%u,\"width\":%u,\"spread_mdeg\":%u,\"fault\":%u,\"raw\":%u,\"abs\":%u",
    r.rev,r.armed,r.good,r.miss,r.unstable,r.period,r.width,r.spread,r.fault,r.raw,r.absHits);
  add(o,",\"map\":%u",r.mapCode);
#ifdef BMI_RADIO
  auto* queue=__atomic_load_n(&inbox,__ATOMIC_ACQUIRE);
  unsigned dropped=queue?__atomic_load_n(&queue->drops,__ATOMIC_RELAXED):0;
  add(o,",\"radio_v\":1,\"radio\":\"%s\",\"now_v\":%u,\"now_drop\":%u,\"now_fail\":%u",wheel::name(mode),nowReady()?2u:0u,dropped,unsigned(group::wheelTxFailures()));
  add(o,",\"air\":{\"rev\":%u,\"rounds\":%u,\"formed\":%u,\"sent\":%u,\"failed\":%u,\"late\":%u,\"peak_ms\":%u,\"errors\":%u,\"heard_all\":%u,\"total\":%u,\"hash\":%u,\"assembled\":%s}",m.rev,m.rounds,m.formed,m.sent,m.failed,m.late,m.peak,m.errors,m.confirmed,m.total,m.hash,m.assembled?"true":"false");
#endif
#ifdef BMI_RADIO
  add(o,",\"target\":%u,\"start_gaps\":%u",target,timing.startGaps);
  add(o,",\"heard_bits\":\"");
  for(auto v:timing.heard)add(o,"%08x",unsigned(v));
  add(o,"\",\"sent_bits\":\"");
  for(auto v:timing.sent)add(o,"%08x",unsigned(v));
  add(o,"\"");
  add(o,",\"edges\":[%u,%u,%u,%u,%u,%u,%u]",ed.cpuOff,ed.chipOff,ed.both,ed.index,ed.frames,ed.elapsed,ed.span);
  add(o,",\"local_fix\":[%u,%u,%u]",timing.asks,timing.retries,timing.missingSlots);
  add(o,",\"repairs\":[%u,%u]",timing.requests,timing.repairs);
  add(o,",\"rt\":[%u,%u,%u,%u,%u]",timing.form,timing.ready,timing.air,timing.missing,timing.late);
#ifdef BMI_SIM
  const char* captureKey="sim";
#else
  const char* captureKey="capture";
#endif
  add(o,",\"%s\":{\"frames\":[%u,%u,%u,%u],\"mHz\":[%u,%u,%u,%u],\"io\":%u,\"late\":%u,\"full\":%u,\"off\":%u,\"peak\":%u,\"calc_us\":%u,\"first\":%u,\"last\":%u,\"valid_mask\":%u,\"empty\":%u",captureKey,d.frames[0],d.frames[1],d.frames[2],d.frames[3],d.actual[0],d.actual[1],d.actual[2],d.actual[3],d.io,d.late,d.full,d.off,d.peak,d.calc,d.first,d.last,d.validMask,d.empty);
  add(o,",\"empty_windows\":[%u,%u,%u,%u]}",d.emptyWindows[0],d.emptyWindows[1],d.emptyWindows[2],d.emptyWindows[3]);
#endif
  add(o,",\"ok\":[%u,%u,%u,%u],\"counts\":[%u,%u,%u,%u]}",r.ok[0],r.ok[1],r.ok[2],r.ok[3],r.counts[0],r.counts[1],r.counts[2],r.counts[3]);
}
#endif  // BMI_DUAL
