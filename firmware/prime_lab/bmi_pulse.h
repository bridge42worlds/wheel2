#pragma once
#include "pulse_tx.h"
// One four-channel cell per slot. All times below use the group's clock
// relative to the agreed measurement epoch, never the time of packet receipt.
namespace wheel {
constexpr unsigned pulseLimit=512, CLOSED=7;
struct PulseLog {
  unsigned close,first,size,queued,heard,flags;
  uint32_t passes[6];  // slot index, local slot = queued, others = received
  pulse_tx::Report tx;
  unsigned late,closed,data,ready,started,requests,retries,inbox,rejected;
};
struct PulseList {
  Batch batch;
  uint8_t used[4097];
  void clear(PulseConfig cfg){
    batch.mode=Mode::N1;batch.n=0;batch.pulse=cfg;
    if(cfg.unique)memset(used,0,sizeof used);
  }
  void push(unsigned v){
    if(batch.pulse.unique){
      auto& word=used[v>>3];unsigned bit=1u<<(v&7);
      if(word&bit)return;
      word|=bit;
    }
    batch.push(v);
  }
};
struct PulseCapture {
  PulseList pair[2];
  // A phase correction near the top can briefly move a sample back across
  // the gate. Keep the list writable until we see a sustained exit.
  static constexpr unsigned exitMs=48, minTurnMs=550;
  unsigned closed=0,done[4]{},lastEntry[4]{},lastIn[4]{},due[4]{},lastTime=0;
  unsigned period=882,bad=0,merged=0,ignored=0;
  bool outside[4]{},inside[4]{},leaving[4]{},invalid[2]{};
  PulseConfig cfg;
  void reset(PulseConfig c){
    cfg=c;closed=lastTime=bad=merged=ignored=0;period=882;
    invalid[0]=invalid[1]=false;
    for(int i=0;i<4;i++){
      done[i]=lastEntry[i]=lastIn[i]=due[i]=0;
      inside[i]=outside[i]=leaving[i]=false;
    }
    for(auto& l:pair)l.clear(c);
  }
  void damage(unsigned seq){
    if(seq>closed && seq<=closed+2)invalid[(seq-1)&1]=true;
  }
  void interrupt(){
    damage(closed+1);
    if(cfg.span<30)for(auto n:done)damage(n/cfg.span+1);
  }
  void frame(unsigned ms,unsigned periodUs){
    if(periodUs>=700000 && periodUs<=1100000)period=(periodUs+500)/1000;
    if(lastTime && (ms<lastTime || ms-lastTime>40))interrupt();
    lastTime=ms;
  }
  // Ignore a partial passage already in progress on entry. Once a channel
  // exits it can start writing the following list while its neighbours finish.
  unsigned sample(unsigned i,int angle,unsigned ms){
    if(cfg.span>=30){
      if(angle==36000)damage(closed+1);
      return closed+1;
    }
    bool in=angle>=-750&&angle<750;
    if(angle==36000)damage(done[i]/cfg.span+1);
    if(inside[i] && (!in || ms-lastIn[i]>=exitMs)){
      leaving[i]=true;
      if(ms-lastIn[i]>=exitMs){
        done[i]++;inside[i]=leaving[i]=false;
      }
    }
    // Advance the ordinal of a missing crossing, never fabricate a good
    // crossing. Bound catch-up to the double buffer and retire in order.
    while(!inside[i] && due[i] && ms>due[i]+min(period*2/5,1250u-period)){
      unsigned seq=done[i]/cfg.span+1;
      if(seq>closed+2)return 0;
      damage(seq);
      done[i]++;due[i]+=period;
    }
    if(angle==36000)return 0;
    if(!in){
      outside[i]=true;
      if(!due[i])due[i]=ms+unsigned((36000-750-angle)%36000)*period/36000;
      return 0;
    }
    if(!outside[i])return 0;
    if(!inside[i]){
      // A later echo of a sealed list stays in XYZ as interval 0.
      if(done[i] && ms-lastEntry[i]<minTurnMs){ignored++;return 0;}
      inside[i]=true;lastEntry[i]=ms;due[i]=ms+period;
    }else if(leaving[i]){
      merged++;
    }
    leaving[i]=false;lastIn[i]=ms;
    unsigned seq=done[i]/cfg.span+1;
    if(seq>closed+2){interrupt();return 0;}
    return seq;
  }
  bool ready(unsigned ms)const{
    if(cfg.span>=30)return ms>=(closed+1)*cfg.span*1000;
    for(auto n:done)if(n<(closed+1)*cfg.span)return false;
    return true;
  }
  PulseList& list(unsigned seq){return pair[(seq-1)&1];}
  template<class Send> void publish(unsigned ms,unsigned rev,unsigned slot,unsigned group,int64_t epoch,Send send){
    auto& list=pair[closed&1];auto& b=list.batch;
    b.rev=rev;b.slot=slot;b.group=group;b.epoch=epoch;b.turn=++closed;b.at=ms;
    b.valid=!invalid[(closed-1)&1] && b.n<=nowLimit;
    if(!send(b)||!b.valid)bad++;
    invalid[(closed-1)&1]=false;
    list.clear(cfg);
  }
};

// The leader may only schedule a group once all six CLOSED records agree.
// Only DATA/READY traffic is staggered. Every AIR fragment of every pass
// has the same absolute deadline for all six transmitters.
struct PulseRadio {
  static constexpr unsigned airAt=238;
  uint32_t rev=0,seq=0,slot=0,group=0,now=0,base=0,ready=0,closed=0,expire=0,next=0;
  int64_t epoch=0;
  unsigned total=0,hash=0,configId=0,announce=0,lastKey=0,requested=0,retry=0;
  unsigned lengths[6]{},got[6]{},heard[6][20]{};
  unsigned txPass(const Packet& p)const{
    return p.kind==AIR?(p.stamp-airAt)/cfg.step/parts(total):0;
  }
  unsigned formed=0,sent=0,confirmed=0,errors=0,failed=0,missing=0;
  bool busy=false;
  PulseConfig cfg;
  PulseLog log{};
  uint16_t lists[6][nowLimit],values[6*nowLimit];
  uint8_t used[4097];
  bool viaNow()const{return true;}
  static unsigned parts(unsigned n){return n?(n+nowChunk-1)/nowChunk:1;}
  static unsigned mask(unsigned n){return (1u<<parts(n))-1;}
  // If the next list is ready while we still lack START, the barrier
  // missed a turn. Retire it via poll/finish so the trace stays complete.
  // Once START exists the active burst always keeps its reserved airtime.
  void successor(const Batch& b){
    if(busy&&!base&&b.rev==rev&&b.group==group&&b.turn>seq)
      log.flags|=4;
  }
  void feed(const Batch& b){
    if(rev!=b.rev){
      rev=b.rev;formed=sent=confirmed=errors=failed=missing=0;
    }
    seq=b.turn;slot=b.slot;group=b.group;epoch=b.epoch;cfg=b.pulse;
    configId=cfg.span|(cfg.passes<<8)|(cfg.unique<<16)|(cfg.step<<17);
    busy=true;now=b.at;log={b.at,0,0,0,0,0};
    base=ready=total=hash=announce=lastKey=requested=retry=0;
    next=b.at;closed=1u<<slot;expire=b.at+1350;
    memset(got,0,sizeof got);memset(lengths,0,sizeof lengths);
    memset(heard,0,sizeof heard);
    if(!b.valid||b.n>nowLimit){log.flags=b.n>nowLimit?1:16;expire=now;return;}
    lengths[slot]=b.n;got[slot]=mask(b.n);
    memcpy(lists[slot],b.v,2*b.n);
  }
  void assemble(){
    if(ready)return;
    for(unsigned i=0;i<6;i++)if(got[i]!=mask(lengths[i]))return;
    hash=2166136261u^configId;
    if(cfg.unique)memset(used,0,sizeof used);
    for(unsigned i=0;i<6;i++){
      hash=(hash^lengths[i])*16777619u;
      for(unsigned j=0;j<lengths[i];j++){
        unsigned v=lists[i][j];
        hash=(hash^v)*16777619u;
        if(cfg.unique){
          auto& w=used[v>>3];unsigned bit=1u<<(v&7);
          if(w&bit)continue;
          w|=bit;
        }
        values[total++]=v;
      }
    }
    log.size=total;formed++;
    unsigned budget=airAt+(parts(total)*cfg.passes-1)*cfg.step+24;
    // Never truncate a list or spill a long burst into the following cycle.
    if(budget>max(740u,cfg.span*700u)){log.flags|=2;return;}
    expire=base+budget;
    ready=1u<<slot;
  }
  void input(const Packet& p,unsigned bytes,uint32_t){
    if(!busy||log.flags||bytes<header||p.magic!=magic||p.rev!=rev||p.turn!=seq||
       p.src>=6||p.src==slot||p.n>nowChunk||bytes!=p.size())return;
    unsigned i=p.src;
    if(p.kind==CLOSED && !p.n && p.hash==configId){closed|=1u<<i;return;}
    if(p.kind==START && i==5 && !base && !p.n && p.hash>=now && p.hash<=now+60){
      base=p.hash;expire=base+airAt+24;return;
    }
    if(!base||now>=expire)return;
    if(p.kind==DATA && !ready && p.total<=nowLimit && p.part<parts(p.total) &&
       p.n==min(nowChunk,unsigned(p.total-p.part*nowChunk)) && (!got[i]||lengths[i]==p.total)){
      unsigned bit=1u<<p.part;
      if(got[i]&bit)return;
      for(unsigned j=0;j<p.n;j++)if(p.v[j]>32769)return;
      lengths[i]=p.total;got[i]|=bit;
      memcpy(lists[i]+nowChunk*p.part,p.v,2*p.n);assemble();return;
    }
    if(p.kind==NEED_DATA&&p.n==6){retry|=p.v[slot]&got[slot];return;}
    if(!ready)return;
    if(p.hash!=hash||p.total!=total){log.rejected|=1u<<i;return;}
    if(p.kind==READY){ready|=1u<<i;return;}
    if(p.kind!=AIR||p.part>=parts(total)||p.stamp<airAt)return;
    unsigned k=(p.stamp-airAt)/cfg.step,pass=k/parts(total);
    if(pass>=cfg.passes||k%parts(total)!=p.part||
       p.n!=min(nowChunk,total-nowChunk*p.part)||memcmp(p.v,values+nowChunk*p.part,2*p.n))return;
    heard[i][pass]|=1u<<p.part;
  }
  void finish(){
    log.closed=closed;log.started=base!=0;log.ready=ready;log.requests=requested;
    for(unsigned i=0;i<6;i++)if(got[i]==mask(lengths[i]))log.data|=1u<<i;
    for(unsigned j=0;j<cfg.passes;j++){
      if(heard[slot][j]==mask(total))log.queued++;
      bool full=true;
      for(unsigned i=0;i<6;i++){
        if(heard[i][j]==mask(total))log.passes[i]|=1u<<j;
        else full=false;
        if(ready)missing+=__builtin_popcount(mask(total)&~heard[i][j]);
      }
      log.heard+=full;
    }
    if(ready==all)log.late|=((1u<<cfg.passes)-1)&~(log.passes[slot]|log.tx.fail[pulse_tx::QUEUE]);
    if(ready!=all)log.flags|=4;
    if(log.queued==cfg.passes)sent++;else {failed++;log.flags|=8;}
    if(log.heard==cfg.passes)confirmed++;
    busy=false;
  }
  bool poll(unsigned ms,Packet& p){
    now=ms;
    if(!busy)return false;
    if(now>=expire||log.flags){finish();return false;}
    p.magic=magic;p.rev=rev;p.turn=seq;p.src=slot;p.part=p.total=p.n=p.stamp=0;p.hash=configId;
    if(!base){
      if(slot==5&&closed==all){base=ms+32;expire=base+airAt+24;}
      else{
        if(ms<next||slot==5)return false;
        next=ms+26+slot;p.kind=CLOSED;return true;
      }
    }
    if(ms<base){
      if(slot!=5||announce>=5||ms+32<base+6*announce)return false;
      announce++;p.kind=START;p.hash=base;return true;
    }
    unsigned dt=ms-base;p.stamp=dt;
    if(dt<15)return false;
    if(dt<183){
      unsigned k=(dt-15)/4,part=k/6;
      // The ordinary one-packet list gets a second staggered copy in
      // the unused fragment round. Repairs finish before the READY window.
      if(part==1 && parts(lengths[slot])==1)part=0;
      if(dt>=88 && retry && ((dt-88)/2)%6==slot){
        part=__builtin_ctz(retry);retry&=~(1u<<part);log.retries++;
      }else if(!ready && requested<3 && dt>=90+slot*3+requested*29){
        requested++;p.kind=NEED_DATA;p.n=6;
        for(unsigned i=0;i<6;i++)p.v[i]=(got[i]?mask(lengths[i]):7u)&~got[i];
        return true;
      }else if(k%6!=slot||part>=parts(lengths[slot])||k+1<=lastKey)return false;
      else lastKey=k+1;
      p.kind=DATA;p.total=lengths[slot];p.part=part;
      p.n=min(nowChunk,unsigned(p.total-part*nowChunk));
      memcpy(p.v,lists[slot]+nowChunk*part,p.n*2);return true;
    }
    if(!ready)return false;
    p.total=total;p.hash=hash;
    if(dt<airAt){
      // Four announcements with a 13 ms cadence. AIR remains at base+238.
      unsigned dtReady=dt-183, k=(dtReady/13)*6+(dtReady%13)/2;
      if(dtReady%13>=12||k>=24||k%6!=slot||k+32<=lastKey)return false;
      lastKey=k+32;p.kind=READY;return true;
    }
    unsigned k=(dt-airAt)/cfg.step;
    if(ready!=all||k>=cfg.passes*parts(total)||k+64<=lastKey)return false;
    lastKey=k+64;
    if((dt-airAt)%cfg.step>3){log.late|=1u<<(k/parts(total));return false;}
    p.kind=AIR;p.part=k%parts(total);p.n=min(nowChunk,total-p.part*nowChunk);
    memcpy(p.v,values+p.part*nowChunk,p.n*2);return true;
  }
  void result(const Packet& p,bool ok){
    if(!ok){errors++;log.tx.fail[pulse_tx::QUEUE]|=pulse_tx::resultBit(p.kind,txPass(p));return;}
    if(p.kind==AIR){
      if(!log.first)log.first=now;
      heard[slot][(p.stamp-airAt)/cfg.step/parts(total)]|=1u<<p.part;
    }
  }
};
}
