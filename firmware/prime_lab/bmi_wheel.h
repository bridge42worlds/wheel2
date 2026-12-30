#pragma once
// The group task owns the ESP-NOW callbacks, broadcast peer and TX queue.
namespace group {
bool wheelReady();
bool wheelSend(const uint8_t* data,int len);
uint32_t wheelTxFailures();
}
// One six-cell wheel. Times in ms relative to the last cell's completed capture.
namespace wheel {
constexpr unsigned chunk=560, limit=1680, all=63;
constexpr unsigned nowChunk=721, nowLimit=3*nowChunk, header=28;
constexpr uint32_t magic=0x31545742;
enum class Mode : uint8_t { U1, U2, N1, N2 };
inline bool usesNow(Mode m){return m==Mode::N1 || m==Mode::N2;}
inline bool individual(Mode m){return m==Mode::U2 || m==Mode::N2;}
inline const char* name(Mode m){
  switch(m){
    case Mode::N1:return "N1";
    case Mode::N2:return "N2";
    case Mode::U2:return "U2";
    default:return "U1";
  }
}
enum Kind { START=1, DATA, READY, AIR, NEED, NEED_DATA };
struct Packet {
  uint32_t magic,rev,turn,hash;
  uint16_t kind,src,part,total,stamp,n;
  uint16_t v[nowChunk];
  unsigned size()const{return header+2*n;}
};
struct PulseConfig {
  unsigned span=0, passes=1, unique=0, step=24;
  bool valid()const{
    return (span==1||span==2||span==5||span==10||span==30||span==60) &&
      passes>=1 && passes<=20 && unique<=1 && (step==12||step==16||step==24||step==32) &&
      (span!=1 || (passes-1)*step<=456);
  }
};
struct Batch {
  uint32_t rev,at,period,turn,slot,n;
  unsigned schedule=30; // physical wheel default, bench can override
  bool valid=false; // Set only after all four windows have been examined.
  Mode mode=Mode::U1;
  uint16_t v[nowLimit];
#ifdef BMI_CAL_AIR
  PulseConfig pulse{};
  int64_t epoch=0;
  unsigned group=0;
#endif
  unsigned capacity()const{return usesNow(mode)?nowLimit:limit;}
  void push(unsigned x){if(n<capacity())v[n]=x;n++;}
};
struct Radio {
  Batch latest{};
  uint32_t rev=0,turn=0,base=0,slot=0,deadline=0,last=0;
  unsigned received[6]{},length[6]{},ready=0,total=0,hash=0;
  unsigned rounds=0,formed=0,sent=0,failed=0,late=0,peak=0,errors=0,startGaps=0;
  unsigned air=0,confirmed=0,heard[6]{};
  uint16_t table[6][nowLimit];
  unsigned localSent=0;
  bool localOnly()const{return individual(latest.mode);}
  bool viaNow()const{return usesNow(latest.mode);}
  unsigned width()const{return viaNow()?nowChunk:chunk;}
  unsigned resend=0;
  unsigned expectThrough=0,requested[6]{},repairs=0,requests=0;
  unsigned repaired=0,nextRequest=0,nextRepair=0;
  unsigned finalSeen=0;
  unsigned localAsks=0,localRetries=0,missingSlots=0,needLocal=0,askedLocal=0,resentLocal=0;
  unsigned secondLocal=0,airPass=0,repeated[2]{};
  static constexpr unsigned nowAirAt=238,secondLocalAt=147;
  unsigned nowEnd()const{return nowAirAt+24*parts(total);}
  bool announced=false;
  // Only assemble() sets our own READY bit. An empty table also needs
  // explicit DATA and AIR packets, each with a header and no values.
  bool assembled()const{return ready!=0;}
  // If a source packet fails to arrive, request it before the AIR phase.
  // A missing local measurement is never replaced by a previous batch.
  bool recoverLocal(unsigned dt,Packet& p){
    if(dt<100 || dt>=(viaNow()?183u:225u) || !received[slot])return false;
    unsigned partsDue=needLocal&~resentLocal&((1u<<parts(length[slot]))-1);
    if(partsDue){
      unsigned part=__builtin_ctz(partsDue);
      p.kind=DATA;p.part=part;p.total=length[slot];p.hash=hash;
      p.n=min(width(),unsigned(p.total-part*width()));
      memcpy(p.v,table[slot]+part*width(),p.n*2);
      resentLocal|=1u<<part;localRetries++;
      return true;
    }
    if(!assembled() && ((!askedLocal && dt>=112+slot*3) ||
                       (viaNow() && askedLocal==1 && dt>=secondLocalAt+slot*3))){
      p.kind=NEED_DATA;p.n=6;p.part=p.total=p.hash=0;
      for(unsigned i=0;i<6;i++){
        unsigned want=received[i]?((1u<<parts(length[i]))-1):7;
        p.v[i]=want&~received[i];
        if(p.v[i])missingSlots|=1u<<i;
      }
      askedLocal++;localAsks++;return true;
    }
    if(!viaNow() && askedLocal && assembled() && !announced && dt>=175+slot*3){
      p.kind=READY;p.n=p.part=0;p.total=total;p.hash=hash;
      announced=true;return true;
    }
    return false;
  }
  bool finalSent=false;
  // Request only demonstrably missing fragments, not all outstanding traffic.
  // A later packet is evidence of progress. The timer covers the last part.
  bool repair(unsigned dt,Packet& p){
    if(ready!=all||dt<260||dt>=756)return false;
    unsigned count=parts(total),mask=(1u<<count)-1;
    unsigned todo=(resend&mask&~repaired);
    if(dt>=(viaNow()?nowEnd():600))todo|=mask&~air;
    if(todo && dt>=nextRepair){
      unsigned part=__builtin_ctz(todo);
      p.kind=AIR;p.part=part;p.total=total;p.hash=hash;
      p.n=min(width(),total-part*width());
      for(unsigned j=0;j<p.n;j++)p.v[j]=value(width()*part+j);
      repaired|=1u<<part;nextRepair=dt+12;repairs++;
      return true;
    }
    const unsigned mode=viaNow()?30:latest.schedule;
    if((mode==25||mode==27||mode==29||mode==31)&&!finalSent&&air==mask&&dt>=540+slot*4){
      finalSent=true;
      p.kind=READY;p.n=p.part=0;p.total=total;p.hash=hash;
      return true;
    }
    if(haveAir || dt>=736)return false;
    // At most two more selective requests, 40 ms apart. Only open a
    // round if all six slots fit. A clean exchange needs no extra payload.
    const unsigned retryAt=nowEnd()+40*(airPass+1);
    if(viaNow() && airPass<2 && retryAt+15<736 && dt>=retryAt+slot*3){
      airPass++;nextRequest=dt;
      for(auto& v:requested)v=0;
    }
    if(dt<nextRequest)return false;
    const unsigned endAt=viaNow()?nowEnd()+10:mode<22?(mode==17?684:652):
      (mode==22||mode==24?700:(mode==23||mode==28||mode==30?680:714));
    bool any=false;
    for(unsigned i=0;i<6;i++){
      unsigned missing=mask&~heard[i]&~requested[i];
      if(i==slot)missing=0;
      if(mode>=22 && dt<endAt+slot*3){
        // Another source can overtake us. Only newer fragments from the
        // same sender (or its end marker) are evidence of a gap.
        if(!(finalSeen&(1u<<i))){
          for(unsigned j=0;j<count;j++)
            if(!(heard[i]>>(j+1)))missing&=~(1u<<j);
        }
      }else if(dt<endAt+slot*3){
        for(unsigned j=0;j<count;j++)
          if(6*j+i+3>expectThrough)missing&=~(1u<<j);
      }
      p.v[2*i]=missing;p.v[2*i+1]=missing>>16;
      if(missing){requested[i]|=missing;any=true;}
    }
    if(!any)return false;
    p.kind=NEED;p.part=0;p.n=12;p.total=total;p.hash=hash;
    nextRequest=dt+25;requests++;
    return true;
  }
  uint32_t heardBits[8]{},sentBits[8]{};
  unsigned rxForm=0,rxReady=0,rxAir=0,missing=0,rxLate=0;
  void timing(uint32_t now){
    if(!deadline||localOnly())return;
    unsigned ms=now-base;
    if(assembled() && !haveForm){rxForm=max(rxForm,ms);haveForm=true;}
    if(ready==all && !haveReady){rxReady=max(rxReady,ms);haveReady=true;}
    if(!assembled() || haveAir)return;
    unsigned mask=(1u<<parts(total))-1;
    for(auto h:heard)if(h!=mask)return;
    rxAir=max(rxAir,ms);haveAir=true;
  }
  bool haveForm=false,haveReady=false,haveAir=false;
  void finish(){
    if(!turn||!deadline)return;
    const bool transmitted=localOnly() ? (received[slot] && localSent==received[slot])
                                       : (assembled() && air==((1u<<parts(total))-1));
    if(transmitted)sent++;else failed++;
    bool ok=transmitted && !localOnly();
    for(auto bits:heard)ok=ok&&bits==air;
    if(ok)confirmed++;
    {
      // The telemetry carries a rolling history of the last 256 outcomes.
      // sent+failed is its end index. Never reuse a bit without clearing it.
      unsigned ix=((turn-1)/32)%8,bit=1u<<((turn-1)%32);
      sentBits[ix]&=~bit;heardBits[ix]&=~bit;
      if(transmitted){
        sentBits[ix]|=bit;
        if(ok)heardBits[ix]|=bit;
      }
    }
    if(assembled()){
      unsigned mask=(1u<<parts(total))-1;
      for(unsigned i=0;i<6;i++)missing+=__builtin_popcount(mask&~heard[i]);
    }
    deadline=0;
  }
  unsigned parts(unsigned n)const{return n?(n+width()-1)/width():1;}
  void assemble(){
    if(assembled())return;
    for(unsigned i=0;i<6;i++)
      if(received[i]!=(1u<<parts(length[i]))-1)return;
    hash=2166136261u;
    for(unsigned i=0;i<6;i++){
      total+=length[i];
      hash=(hash^length[i])*16777619u;
      for(unsigned j=0;j<length[i];j++)hash=(hash^table[i][j])*16777619u;
    }
    ready=1u<<slot;formed++;
  }
  void begin(unsigned seq,uint32_t t){
    if(seq<=turn || seq>3000)return;
    finish();
    // A missed group of STARTs must leave a failed turn, including when
    // its bit position still contains a success from 256 revolutions ago.
    for(unsigned k=turn;k<seq-1;k++){
      unsigned ix=k/32%8,bit=1u<<(k%32);
      sentBits[ix]&=~bit;heardBits[ix]&=~bit;
      startGaps++;failed++;rounds++;
    }
    turn=seq;base=t;last=0;rounds++;
    deadline=latest.period/1000-20;
    ready=total=hash=air=localSent=0;
    resend=repaired=nextRequest=nextRepair=expectThrough=finalSeen=0;
    finalSent=announced=false;needLocal=askedLocal=resentLocal=0;
    secondLocal=airPass=repeated[0]=repeated[1]=0;
    for(auto& mask:requested)mask=0;
    haveForm=haveReady=haveAir=false;
    for(int i=0;i<6;i++)received[i]=length[i]=heard[i]=0;
    // Freshness relative to physical spacing, reject previous/next revolution.
    int age=int32_t(t-latest.at);
    #ifdef BMI_CAL_AIR
    // These batches close on a common clock; slot 5 announces after a 45 ms margin.
    if(latest.turn!=seq+1 || age < -10 || age>120){late++;return;}
    age=int((5-slot)*latest.period/6000);
#endif
    if(deadline<400||!latest.valid||latest.n>latest.capacity()||abs(age-int((5-slot)*latest.period/6000))>int(latest.period/9000)){
      late++;return;
    }
    length[slot]=latest.n;received[slot]=(1u<<parts(latest.n))-1;
    memcpy(table[slot],latest.v,latest.n*2);
  }
  void feed(const Batch& b){
    if(rev!=b.rev){finish();rev=b.rev;turn=deadline=0;slot=b.slot;}
    latest=b;
#ifndef BMI_SIM
    if(rev && slot==5 && b.turn>1 && b.turn-1>turn)begin(b.turn-1,b.at);
#endif
  }
  void input(const Packet& p,unsigned bytes,uint32_t t){
    if(bytes<header||p.magic!=magic||!rev||p.rev!=rev||p.src>=6||p.src==slot||
       p.n>width()||bytes!=p.size())return;
    if(p.kind==START && p.src==5 && !p.n && p.turn>turn && p.turn<=3000 && p.stamp<=16){
#ifndef BMI_SIM
      begin(p.turn,t-p.stamp);
#endif
      return;
    }
    if(localOnly())return;
    if(p.kind==AIR&&(!deadline||p.turn!=turn||t-base>=deadline))rxLate++;
    if(!deadline||p.turn!=turn||t-base>=deadline)return;
    unsigned i=p.src;
    if((viaNow()||latest.schedule>=30) && p.kind==NEED_DATA && p.n==6){
      unsigned want=p.v[slot]&7u;
      if(viaNow() && p.stamp>=secondLocalAt){
        resentLocal&=~(want&~secondLocal);secondLocal|=want;
      }
      needLocal|=want;return;
    }
    if(p.kind==DATA&&p.total<=latest.capacity()&&p.part<parts(p.total)&&
       p.n==min(width(),unsigned(p.total-p.part*width()))&&(!received[i]||length[i]==p.total)){
      unsigned bit=1u<<p.part;
      if(received[i]&bit)return;
      length[i]=p.total;received[i]|=bit;
      memcpy(table[i]+width()*p.part,p.v,2*p.n);assemble();
    }
    if(!assembled()||p.hash!=hash||p.total!=total)return;
    if(p.kind==READY)ready|=1u<<i;
    if(p.kind==READY && p.stamp>=540)finalSeen|=1u<<i;
    if(p.kind==NEED && p.n==12){
      unsigned want=p.v[2*slot]|(unsigned(p.v[2*slot+1])<<16);
      if(viaNow() && p.stamp>=nowEnd()+40){
        auto& pass=repeated[p.stamp>=nowEnd()+80?1:0];
        repaired&=~(want&~pass);pass|=want;
      }
      resend|=want;
    }
    if(p.kind==AIR&&p.part<parts(total)&&p.n==min(width(),total-p.part*width())){
      for(unsigned j=0;j<p.n;j++)if(p.v[j]!=value(width()*p.part+j))return;
      heard[i]|=1u<<p.part;
      expectThrough=max(expectThrough,6u*p.part+i);
    }
  }
  uint16_t value(unsigned k)const{
    for(int i=0;i<6;i++){if(k<length[i])return table[i][k];k-=length[i];}
    return 0;
  }
  // Explicit modes: up to three local packets, one slot per fragment.
  // The 24 Mbps ESP-NOW schedule reserves 18 x 6 AIR slots at 4 ms.
  // UDP U2 only emits local DATA. Its slots allow for the extra AP hop.
  bool explicitPoll(unsigned dt,Packet& p){
    p.magic=magic;p.rev=rev;p.turn=turn;p.src=slot;p.stamp=dt;
    p.n=p.part=0;p.total=total;p.hash=hash;
    if(dt<15){
#ifndef BMI_SIM
      if(slot==5 && dt/5+1>last){last=dt/5+1;p.kind=START;return true;}
#endif
      return false;
    }
    const unsigned step=viaNow()?4:13;
    unsigned k=(dt-15)/step;
    if(k<18 && k%6==slot && k+4>last && received[slot] && k/6<parts(length[slot])){
      last=k+4;
      p.kind=DATA;p.part=k/6;p.total=length[slot];
      p.n=min(width(),unsigned(p.total-p.part*width()));
      memcpy(p.v,table[slot]+p.part*width(),2*p.n);
      return true;
    }
    if(localOnly())return false;
    if(recoverLocal(dt,p))return true;
    if(!assembled())return false;
    if(dt>=183 && dt<237){
      k=(dt-183)/3; // Three short READY copies, still before the first AIR slot.
      if(k%6==slot && k+22>last){last=k+22;p.kind=READY;return true;}
    }
    if(dt<nowAirAt || ready!=all)return false;
    k=(dt-nowAirAt)/4;
    if(k%6==slot && k+40>last && k/6<parts(total)){
      last=k+40;p.kind=AIR;p.part=k/6;
      p.n=min(width(),total-p.part*width());
      for(unsigned j=0;j<p.n;j++)p.v[j]=value(p.part*width()+j);
      return true;
    }
    return repair(dt,p);
  }
  // 74 rpm. Space large packets, leave a gap for the access point to drain.
  // 1 = one pass, 2 = two passes, 3 = missing parts requested by peers.
  bool scheduled(unsigned dt,Packet& p){
    unsigned k,phase;
    const unsigned mode=latest.schedule;
    if(mode>=8){
      // Optimised for a single DATA packet per cell, 3-4 AIR parts.
      struct Timing {unsigned dataCopies,dataStep,readyAt,readyStep,airAt,pace;};
      static constexpr Timing settings[]={
        {2,10,150,5,260,13}, {2,10,150,5,260,15},
        {1,13,130,5,235,14}, {2,9,140,4,240,12},
        {2,11,165,6,285,14}, {2,10,150,5,260,14},
        {2,10,150,5,260,13}, {1,14,140,5,250,15},
        {1,13,130,5,220,13}, {1,13,130,5,235,14},
        {2,9,140,4,230,12}, {1,12,115,5,205,12},
        {1,11,110,5,195,14}, {2,9,140,4,230,13},
        {1,13,130,5,220,13}, {1,12,115,5,205,12},
        {2,9,140,4,230,12}, {1,13,130,5,220,13},
        {1,12,120,5,215,14}, {1,12,115,5,205,12},
        {1,12,115,5,205,12}, {1,13,130,5,220,13},
        {1,12,115,5,205,12}, {1,13,130,5,225,13}
      };
      if(mode>=8+sizeof(settings)/sizeof(*settings))return false;
      const auto& z=settings[mode-8];
      if(dt<15){k=dt/5;phase=START;}
      else if(dt<15+z.dataStep*z.dataCopies*6){k=(dt-15)/z.dataStep;phase=DATA;}
      else if(dt<z.readyAt)return false;
      else if(dt<z.readyAt+12*z.readyStep){k=(dt-z.readyAt)/z.readyStep;phase=READY;}
      else if(dt<z.airAt)return false;
      else if(mode==14 && dt>=635){
        if(dt<665){k=(dt-635)/5;phase=NEED;}
        else if(dt<710)return false;
        else{k=(dt-710)/3;phase=6;}
      }else{k=(dt-z.airAt)/z.pace;phase=AIR;}
    }else if(mode>=4){
      // For small local tables leave airtime between phases. At 74 rpm
      // and four full parts the last scheduled packet is before 740 ms.
      const unsigned dataStep=mode==4?10:11;
      const unsigned readyAt=mode==4?210:(mode==6?125:165);
      const unsigned airAt=mode==4?370:(mode==6?270:320);
      const unsigned pace=mode==4?15:(mode==6?17:(mode==7?12:16));
      if(dt<15){k=dt/5;phase=START;}
      else if(dt<15+dataStep*(mode==4?18u:(mode==6?6u:12u))){
        k=(dt-15)/dataStep;phase=DATA;
      }else if(dt<readyAt)return false;
      else if(dt<readyAt+72){k=(dt-readyAt)/6;phase=READY;}
      else if(dt<airAt)return false;
      else if(mode==7 && dt>=640){
        if(dt<676){k=(dt-640)/6;phase=NEED;}
        else if(dt<710)return false;
        else{k=(dt-710)/3;phase=6;}
      }else{k=(dt-airAt)/pace;phase=AIR;}
    }else if(dt<15){k=dt/5;phase=START;}
    else if(dt<177){k=(dt-15)/9;phase=DATA;}
    else if(dt<195)return false;
    else if(dt<267){k=(dt-195)/4;phase=READY;}
    else if(dt<280)return false;
    else if(latest.schedule==3 && dt>=580){
      if(dt<640){k=(dt-580)/5;phase=NEED;}
      else if(dt<650)return false;
      else{k=(dt-650)/5;phase=6;}
    }else{
      k=(dt-280)/(latest.schedule==2?10:12);phase=AIR;
    }
    unsigned key=phase*256+k;
    if(key<=last)return false;
    last=key;
    p.magic=0x31545742;p.rev=rev;p.turn=turn;p.src=slot;p.stamp=dt;
    p.n=p.part=0;p.total=total;p.hash=hash;p.kind=phase;
    if(phase==START){
#ifdef BMI_SIM
      return slot==5 && (mode<4 || k==0);
#else
      // The real wheel is triggered by the last cell. Each START carries its
      // original offset so receiving the second or third one is sufficient.
      return slot==5;
#endif
    }
    if(k%6!=slot)return false;
    k/=6;
    if(phase==DATA){
      if(!received[slot])return false;
      p.total=length[slot];
      p.part=k%parts(p.total);
      p.n=min(chunk,unsigned(p.total-p.part*chunk));
      memcpy(p.v,table[slot]+chunk*p.part,2*p.n);
      return true;
    }
    if(!assembled())return false;
    if(phase==READY)return true;
    unsigned count=parts(total);
    if(phase==NEED){
      if((mode==7||mode==14) && haveAir)return false;
      p.n=12;
      for(unsigned i=0;i<6;i++){
        unsigned mask=((1u<<count)-1)&~heard[i];
        p.v[2*i]=mask;p.v[2*i+1]=mask>>16;
      }
      return true;
    }
    if(ready!=all)return false;
    if(phase==6){
      if(k>=count||!((resend|~air)&(1u<<k)))return false;
    }else if(k>=count*(latest.schedule==2?2u:1u))return false;
    p.kind=AIR;p.part=k%count;
    p.n=min(chunk,total-p.part*chunk);
    for(unsigned j=0;j<p.n;j++)p.v[j]=value(chunk*p.part+j);
    return true;
  }
  bool poll(uint32_t t,Packet& p){
    if(!deadline)return false;
    unsigned dt=t-base;
    if(dt>=deadline){finish();return false;}
    if(viaNow()||localOnly())return explicitPoll(dt,p);
    if(latest.schedule){
      if(scheduled(dt,p))return true;
      if(latest.schedule<16)return false;
      p.magic=0x31545742;p.rev=rev;p.turn=turn;p.src=slot;p.stamp=dt;
      if(latest.schedule>=30&&recoverLocal(dt,p))return true;
      return repair(dt,p);
    }
    unsigned k=dt/5;
    if(k+1<=last)return false;
    last=k+1;
    p.magic=0x31545742;p.rev=rev;p.turn=turn;p.src=slot;p.stamp=dt;
    p.n=p.part=0;p.total=total;p.hash=hash;
    if(k<3){p.kind=START;return slot==5;}
    k-=3;
    if(k%6!=slot)return false;
    k/=6;
    if(k<9){
      p.kind=DATA;p.part=k%3;p.total=length[slot];
      if(!received[slot]||p.part>=parts(p.total))return false;
      p.n=min(chunk,unsigned(p.total-p.part*chunk));
      memcpy(p.v,table[slot]+chunk*p.part,p.n*2);
    }else if(k<12){p.kind=READY;return assembled();}
    else{
      if(ready!=all)return false;
      unsigned count=parts(total);
      unsigned copies=min(3u,unsigned((deadline-375)/(30*count)));
      if(k-12>=count*copies)return false;
      p.kind=AIR;p.part=(k-12)%count;
      p.n=min(chunk,total-p.part*chunk);
      for(unsigned j=0;j<p.n;j++)p.v[j]=value(p.part*chunk+j);
    }
    return true;
  }
  void result(const Packet& p,bool ok){
    if(!ok){errors++;return;}
    if(localOnly() && p.kind==DATA){
      localSent|=1u<<p.part;
      if(p.stamp>peak)peak=p.stamp;
    }
    if(p.kind==AIR){
      air|=1u<<p.part;heard[slot]=air;
      if(p.stamp>peak)peak=p.stamp;
    }
  }
};
}
