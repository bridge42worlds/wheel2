#pragma once
// One four-channel cell per slot. All times below use the group's clock
// relative to the agreed measurement epoch, never the time of packet receipt.
namespace wheel {
constexpr unsigned pulseLimit=512, CLOSED=7;
struct PulseLog {
  unsigned close,first,size,queued,heard,flags;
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
  unsigned closed=0,done[4]{},lastEntry[4]{},lastTime=0;
  bool outside[4]{},inside[4]{},fault=false;
  PulseConfig cfg;
  void reset(PulseConfig c){
    cfg=c;closed=lastTime=0;fault=false;
    for(int i=0;i<4;i++){done[i]=lastEntry[i]=0;inside[i]=outside[i]=false;}
    for(auto& l:pair)l.clear(c);
  }
  // Ignore a partial passage already in progress on entry. Once a channel
  // exits it can start writing the following list while its neighbours finish.
  unsigned sample(unsigned i,int angle,unsigned ms){
    if(angle==36000)fault=true;
    if(cfg.span>=30)return closed+1;
    bool in=angle>=-750&&angle<750;
    if(!in){
      outside[i]=true;
      if(inside[i]){done[i]++;inside[i]=false;}
      return 0;
    }
    if(!outside[i])return 0;
    if(!inside[i]){
      if(done[i] && (ms-lastEntry[i]<550 || ms-lastEntry[i]>1250))fault=true;
      inside[i]=true;lastEntry[i]=ms;
    }
    unsigned seq=done[i]/cfg.span+1;
    if(seq>closed+2)fault=true;
    return fault?0:seq;
  }
  bool ready(unsigned ms)const{
    if(fault)return false;
    if(cfg.span>=30)return ms>=(closed+1)*cfg.span*1000;
    for(auto n:done)if(n<(closed+1)*cfg.span)return false;
    return true;
  }
  PulseList& list(unsigned seq){return pair[(seq-1)&1];}
  template<class Send> void publish(unsigned ms,unsigned rev,unsigned slot,unsigned group,int64_t epoch,Send send){
    auto& list=pair[closed&1];auto& b=list.batch;
    b.rev=rev;b.slot=slot;b.group=group;b.epoch=epoch;b.turn=++closed;b.at=ms;
    b.valid=b.n<=nowLimit;
    if(!send(b))fault=true;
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
  unsigned formed=0,sent=0,confirmed=0,errors=0,failed=0,missing=0;
  bool busy=false;
  PulseConfig cfg;
  PulseLog log{};
  uint16_t lists[6][nowLimit],values[6*nowLimit];
  uint8_t used[4097];
  bool viaNow()const{return true;}
  static unsigned parts(unsigned n){return n?(n+nowChunk-1)/nowChunk:1;}
  static unsigned mask(unsigned n){return (1u<<parts(n))-1;}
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
    if(!b.valid||b.n>nowLimit){log.flags=1;expire=now;return;}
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
    if(!ready||p.hash!=hash||p.total!=total)return;
    if(p.kind==READY){ready|=1u<<i;return;}
    if(p.kind!=AIR||p.part>=parts(total)||p.stamp<airAt)return;
    unsigned k=(p.stamp-airAt)/cfg.step,pass=k/parts(total);
    if(pass>=cfg.passes||k%parts(total)!=p.part||
       p.n!=min(nowChunk,total-nowChunk*p.part)||memcmp(p.v,values+nowChunk*p.part,2*p.n))return;
    heard[i][pass]|=1u<<p.part;
  }
  void finish(){
    for(unsigned j=0;j<cfg.passes;j++){
      if(heard[slot][j]==mask(total))log.queued++;
      bool full=true;
      for(unsigned i=0;i<6;i++){
        full&=heard[i][j]==mask(total);
        if(ready)missing+=__builtin_popcount(mask(total)&~heard[i][j]);
      }
      log.heard+=full;
    }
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
      if(slot!=5||announce>=3||ms+32<base+6*announce)return false;
      announce++;p.kind=START;p.hash=base;return true;
    }
    unsigned dt=ms-base;p.stamp=dt;
    if(dt<15)return false;
    if(dt<183){
      unsigned k=(dt-15)/4,part=k/6;
      if(dt>=100 && retry){
        part=__builtin_ctz(retry);retry&=~(1u<<part);
      }else if(dt>=100 && !ready && requested<2 && dt>=110+slot*3+requested*36){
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
      unsigned k=(dt-183)/3;
      if(k>=18||k%6!=slot||k+32<=lastKey)return false;
      lastKey=k+32;p.kind=READY;return true;
    }
    unsigned k=(dt-airAt)/cfg.step;
    if(ready!=all||k>=cfg.passes*parts(total)||k+64<=lastKey)return false;
    lastKey=k+64;
    if((dt-airAt)%cfg.step>3)return false;
    p.kind=AIR;p.part=k%parts(total);p.n=min(nowChunk,total-p.part*nowChunk);
    memcpy(p.v,values+p.part*nowChunk,p.n*2);return true;
  }
  void result(const Packet& p,bool ok){
    if(!ok){errors++;return;}
    if(p.kind==AIR){
      if(!log.first)log.first=now;
      heard[slot][(p.stamp-airAt)/cfg.step/parts(total)]|=1u<<p.part;
    }
  }
};
}
