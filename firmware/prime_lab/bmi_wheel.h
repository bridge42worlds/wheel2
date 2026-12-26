#pragma once
// One six-cell wheel. Times in ms relative to the last cell's completed capture.
namespace wheel {
constexpr unsigned chunk=560, limit=1680, all=63;
enum Kind { START=1, DATA, READY, AIR, NEED, NEED_DATA };
struct Packet {
  uint32_t magic,rev,turn,hash;
  uint16_t kind,src,part,total,stamp,n;
  uint16_t v[chunk];
  unsigned size()const{return 28+2*n;}
};
struct Batch {
  uint32_t rev,at,period,turn,slot,n;
  unsigned schedule=30; // physical wheel default, bench can override
  uint16_t v[limit];
  void push(unsigned x){if(n<limit)v[n]=x;n++;}
};
struct Radio {
  Batch latest{};
  uint32_t rev=0,turn=0,base=0,slot=0,deadline=0,last=0;
  unsigned received[6]{},length[6]{},ready=0,total=0,hash=0;
  unsigned rounds=0,formed=0,sent=0,failed=0,late=0,peak=0,errors=0,startGaps=0;
  unsigned air=0,confirmed=0,heard[6]{};
  uint16_t table[6][limit];
  unsigned resend=0;
  unsigned expectThrough=0,requested[6]{},repairs=0,requests=0;
  unsigned repaired=0,nextRequest=0,nextRepair=0;
  unsigned finalSeen=0;
  unsigned localAsks=0,localRetries=0,missingSlots=0,needLocal=0,askedLocal=0,resentLocal=0;
  bool announced=false;
  // If a source packet fails to arrive, request it before the AIR phase.
  // A missing local measurement is never replaced by a previous batch.
  bool recoverLocal(unsigned dt,Packet& p){
    if(dt<100 || dt>=225 || !length[slot])return false;
    unsigned partsDue=needLocal&~resentLocal&((1u<<parts(length[slot]))-1);
    if(partsDue){
      unsigned part=__builtin_ctz(partsDue);
      p.kind=DATA;p.part=part;p.total=length[slot];p.hash=hash;
      p.n=min(chunk,unsigned(p.total-part*chunk));
      memcpy(p.v,table[slot]+part*chunk,p.n*2);
      resentLocal|=1u<<part;localRetries++;
      return true;
    }
    if(!total && !askedLocal && dt>=112+slot*3){
      p.kind=NEED_DATA;p.n=6;p.part=p.total=p.hash=0;
      for(unsigned i=0;i<6;i++){
        unsigned want=length[i]?((1u<<parts(length[i]))-1):7;
        p.v[i]=want&~received[i];
        if(p.v[i])missingSlots|=1u<<i;
      }
      askedLocal=1;localAsks++;return true;
    }
    if(askedLocal && total && !announced && dt>=175+slot*3){
      p.kind=READY;p.n=p.part=0;p.total=total;p.hash=hash;
      announced=true;return true;
    }
    return false;
  }
  bool finalSent=false;
  // Request only demonstrably missing fragments, not all outstanding traffic.
  // A later packet is evidence of progress. The timer covers the last part.
  bool repair(unsigned dt,Packet& p){
    if(!total||ready!=all||dt<260||dt>=756)return false;
    unsigned count=parts(total),mask=(1u<<count)-1;
    unsigned todo=(resend&mask&~repaired);
    if(dt>=600)todo|=mask&~air;
    if(todo && dt>=nextRepair){
      unsigned part=__builtin_ctz(todo);
      p.kind=AIR;p.part=part;p.total=total;p.hash=hash;
      p.n=min(chunk,total-part*chunk);
      for(unsigned j=0;j<p.n;j++)p.v[j]=value(chunk*part+j);
      repaired|=1u<<part;nextRepair=dt+12;repairs++;
      return true;
    }
    const unsigned mode=latest.schedule;
    if((mode==25||mode==27||mode==29||mode==31)&&!finalSent&&air==mask&&dt>=540+slot*4){
      finalSent=true;
      p.kind=READY;p.n=p.part=0;p.total=total;p.hash=hash;
      return true;
    }
    if(haveAir || dt<nextRequest || dt>=736)return false;
    const unsigned endAt=mode<22?(mode==17?684:652):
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
    if(!deadline)return;
    unsigned ms=now-base;
    if(total && !haveForm){rxForm=max(rxForm,ms);haveForm=true;}
    if(ready==all && !haveReady){rxReady=max(rxReady,ms);haveReady=true;}
    if(!total || haveAir)return;
    unsigned mask=(1u<<parts(total))-1;
    for(auto h:heard)if(h!=mask)return;
    rxAir=max(rxAir,ms);haveAir=true;
  }
  bool haveForm=false,haveReady=false,haveAir=false;
  void finish(){
    if(!turn||!deadline)return;
    if(total && air==((1u<<parts(total))-1))sent++;else failed++;
    bool ok=total;
    for(auto bits:heard)ok=ok&&bits==air;
    if(ok&&air==((1u<<parts(total))-1))confirmed++;
    {
      // The telemetry carries a rolling history of the last 256 outcomes.
      // sent+failed is its end index. Never reuse a bit without clearing it.
      unsigned ix=((turn-1)/32)%8,bit=1u<<((turn-1)%32);
      sentBits[ix]&=~bit;heardBits[ix]&=~bit;
      if(total && air==((1u<<parts(total))-1)){
        sentBits[ix]|=bit;
        if(ok)heardBits[ix]|=bit;
      }
    }
    if(total){
      unsigned mask=(1u<<parts(total))-1;
      for(unsigned i=0;i<6;i++)missing+=__builtin_popcount(mask&~heard[i]);
    }
    deadline=0;
  }
  static unsigned parts(unsigned n){return (n+chunk-1)/chunk;}
  void assemble(){
    if(total)return;
    for(unsigned i=0;i<6;i++)
      if(!length[i]||received[i]!=(1u<<parts(length[i]))-1)return;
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
    ready=total=hash=air=0;
    resend=repaired=nextRequest=nextRepair=expectThrough=finalSeen=0;
    finalSent=announced=false;needLocal=askedLocal=resentLocal=0;
    for(auto& mask:requested)mask=0;
    haveForm=haveReady=haveAir=false;
    for(int i=0;i<6;i++)received[i]=length[i]=heard[i]=0;
    // Freshness relative to physical spacing, reject previous/next revolution.
    int age=int32_t(t-latest.at);
    if(deadline<400||!latest.n||latest.n>limit||abs(age-int((5-slot)*latest.period/6000))>int(latest.period/9000)){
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
    if(bytes<28||p.magic!=0x31545742||!rev||p.rev!=rev||p.src>=6||p.src==slot||
       p.n>chunk||bytes!=p.size())return;
    if(p.kind==START && p.src==5 && !p.n && p.turn>turn && p.turn<=3000 && p.stamp<=16){
#ifndef BMI_SIM
      begin(p.turn,t-p.stamp);
#endif
      return;
    }
    if(p.kind==AIR&&(!deadline||p.turn!=turn||t-base>=deadline))rxLate++;
    if(!deadline||p.turn!=turn||t-base>=deadline)return;
    unsigned i=p.src;
    if(latest.schedule>=30 && p.kind==NEED_DATA && p.n==6){
      needLocal|=p.v[slot]&7u;return;
    }
    if(p.kind==DATA&&p.total&&p.total<=limit&&p.part<parts(p.total)&&
       p.n==min(chunk,unsigned(p.total-p.part*chunk))&&(!length[i]||length[i]==p.total)){
      unsigned bit=1u<<p.part;
      if(received[i]&bit)return;
      length[i]=p.total;received[i]|=bit;
      memcpy(table[i]+chunk*p.part,p.v,2*p.n);assemble();
    }
    if(!total||p.hash!=hash||p.total!=total)return;
    if(p.kind==READY)ready|=1u<<i;
    if(p.kind==READY && p.stamp>=540)finalSeen|=1u<<i;
    if(p.kind==NEED && p.n==12)
      resend|=p.v[2*slot]|(unsigned(p.v[2*slot+1])<<16);
    if(p.kind==AIR&&p.part<parts(total)&&p.n==min(chunk,total-p.part*chunk)){
      for(unsigned j=0;j<p.n;j++)if(p.v[j]!=value(chunk*p.part+j))return;
      heard[i]|=1u<<p.part;
      expectThrough=max(expectThrough,6u*p.part+i);
    }
  }
  uint16_t value(unsigned k)const{
    for(int i=0;i<6;i++){if(k<length[i])return table[i][k];k-=length[i];}
    return 0;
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
      p.total=length[slot];if(!p.total)return false;
      p.part=k%parts(p.total);
      p.n=min(chunk,unsigned(p.total-p.part*chunk));
      memcpy(p.v,table[slot]+chunk*p.part,2*p.n);
      return true;
    }
    if(!total)return false;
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
      if(p.part>=parts(p.total))return false;
      p.n=min(chunk,unsigned(p.total-p.part*chunk));
      memcpy(p.v,table[slot]+chunk*p.part,p.n*2);
    }else if(k<12){p.kind=READY;return total>0;}
    else{
      if(ready!=all||!total)return false;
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
    if(p.kind==AIR){
      air|=1u<<p.part;heard[slot]=air;
      if(p.stamp>peak)peak=p.stamp;
    }
  }
};
}
