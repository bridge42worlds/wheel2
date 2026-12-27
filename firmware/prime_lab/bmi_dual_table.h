#pragma once
// One instance per ESP, owned by the radio task. Only the six ordered source
// lists occupy PSRAM. The five copies received in the volley are checked
// against those lists as they arrive, never retained as extra tables.
#include "bmi_defer.h"
#include <stddef.h>

namespace bd {
constexpr uint32_t tableMagic = 0x32544442u; // "BDT2" on little-endian ESP32
struct TableFrame {
  enum : uint8_t { Data = 1, Air, NeedData, NeedAir };
  static constexpr unsigned chunk = 714;
  uint32_t magic, session, group, first, last;
  uint8_t slot, kind;
  uint16_t part;
  uint32_t total, checksum; // for a request: total=0, checksum is the 32-part missing mask
  uint16_t n, target;       // target is a global source slot, for requests only
  uint32_t crc;
  uint16_t values[chunk];
  unsigned size() const { return 40u + 2u*n; }
};
static_assert(offsetof(TableFrame,slot)==20 && offsetof(TableFrame,crc)==36 &&
              offsetof(TableFrame,values)==40 && sizeof(TableFrame)==1468,
              "BDT2 must fit one ESP-NOW v2 frame");

class Table {
  static constexpr unsigned peers = 6;
  static constexpr unsigned blocks =
    ((peers*kValues + TableFrame::chunk - 1)/TableFrame::chunk + 31)/32;
  uint32_t cadence() const {
#ifdef MPU_DUAL
    // Short one-/two-turn bursts can use 5 ms. Sustain 6 ms on longer
    // sweeps so that clock beacons still get through under heavy load.
    if(s.slot>=6)return s.last-s.first<2 ? 5000u : 6000u;
#endif
    return 16000;
  }
  uint32_t secondAirDelay() const {
#ifdef MPU_DUAL
    // First frames start together. Stagger follow-up traffic by 1 ms.
    if(s.slot>=6)return 9000u+(s.slot-6)*1000u;
#endif
    return 9000u+s.slot*1200u;
  }
  struct Receipt {
    uint32_t bits[blocks], askAt;
    unsigned count;
  };
  struct State {
    uint32_t session, group, first, last, maxLocal;
    uint32_t lengths[peers], repair[blocks];
    Receipt data[peers], air[peers];
    uint32_t sendAt, askAt, began;
    unsigned cursor, self, pending, source, askFrom;
    uint8_t slot, pendingKind;
    bool formed, emitting, verified;
  } s{};
  uint16_t rows[peers][kValues];

  // CRC-32/ISO-HDLC. Individual frame CRC covers header and only the used
  // words. The wheel checksum also commits to the six list boundaries.
  struct CrcTable {
    uint32_t v[256]{};
    constexpr CrcTable() {
      for(unsigned i=0;i<256;i++){
        uint32_t x=i;
        for(int j=0;j<8;j++)x=(x>>1)^((x&1)?0xedb88320u:0u);
        v[i]=x;
      }
    }
  };
  static uint32_t update(uint32_t x,const void* data,unsigned len){
    static constexpr CrcTable lut{};
    auto p=static_cast<const uint8_t*>(data);
    while(len--)x=lut.v[uint8_t(x^*p++)]^(x>>8);
    return x;
  }
  static uint32_t frameCrc(const TableFrame& f){
    return ~update(update(UINT32_MAX,&f,offsetof(TableFrame,crc)),f.values,2*f.n);
  }
  static unsigned parts(uint32_t n){
    return n?(n+TableFrame::chunk-1)/TableFrame::chunk:1; // explicit empty frame
  }
  static unsigned width(uint32_t n,unsigned part){
    const unsigned remain=n-part*TableFrame::chunk;
    return remain<TableFrame::chunk?remain:TableFrame::chunk;
  }
  static uint32_t wanted(unsigned n,unsigned block){
    if(n<=32*block)return 0;
    n-=32*block;
    return n>=32?UINT32_MAX:(1u<<n)-1u;
  }
  static bool before(uint32_t a,uint32_t b){return int32_t(a-b)<0;}
  // Walk only the segments touched by this part, including empty sources.
  bool slice(uint16_t* out,const uint16_t* in,unsigned at,unsigned n)const{
    for(unsigned i=0;i<peers && n;i++){
      if(at>=s.lengths[i]){at-=s.lengths[i];continue;}
      unsigned take=s.lengths[i]-at;
      if(take>n)take=n;
      if(out){memcpy(out,rows[i]+at,2*take);out+=take;}
      else {if(memcmp(in,rows[i]+at,2*take))return false;in+=take;}
      n-=take;at=0;
    }
    return !n;
  }
  void checkReady(){
    if(s.emitting){
      const unsigned n=parts(total);
      if(s.cursor<n)return;
      for(unsigned i=0;i<peers;i++)if(i!=s.self && s.air[i].count<n)return;
      s.verified=true;
    }else if(!s.formed){
      if(s.cursor<parts(s.lengths[s.self]))return;
      for(unsigned i=0;i<peers;i++)
        if(i!=s.self && (!s.data[i].count || s.data[i].count<parts(s.lengths[i])))return;
      uint32_t c=UINT32_MAX;
      for(unsigned i=0;i<peers;i++){
        total+=s.lengths[i];
        c=update(c,&s.lengths[i],4);
        c=update(c,rows[i],2*s.lengths[i]);
      }
      checksum=~c;
      s.formed=true;
    }
  }
  void phase(uint32_t now){
    s.began=now;
    s.cursor=s.pendingKind=0;
    memset(s.repair,0,sizeof s.repair);
    // DATA is staggered from the outset. AIR fragment zero is submitted
    // immediately at the common deadline. Later fragments are interleaved.
    s.sendAt=now+(s.emitting?0:s.slot*1000u);
    s.askAt=now+17000+s.slot*700u;
    auto receipts=s.emitting?s.air:s.data;
    for(unsigned i=0;i<peers;i++)receipts[i].askAt=s.askAt;
  }
  // Ask one wheel-local sender for up to 32 missing fragments. Allow the
  // normal sweep to finish first. Missing source metadata is recovered by
  // requesting block zero. Re-request until every hole has been filled.
  bool request(TableFrame& f,uint32_t now){
    if(before(now,s.askAt))return false;
    for(unsigned k=0;k<peers;k++){
      const unsigned i=(s.askFrom+k)%peers;
      if(i==s.self)continue;
      auto& r=s.emitting?s.air[i]:s.data[i];
      if(before(now,r.askAt))continue;
      const bool unknown=!s.emitting&&!r.count;
      const unsigned n=parts(s.emitting?total:s.lengths[i]);
      if(r.count>=n ||
          before(now,s.began+17000u+(n-1)*cadence()+(s.emitting?8000u:0u)))continue;
      for(unsigned b=0;b*32<n;b++){
        const uint32_t mask=unknown?UINT32_MAX:wanted(n,b)&~r.bits[b];
        if(!mask)continue;
        s.source=i;
        f.kind=s.emitting?TableFrame::NeedAir:TableFrame::NeedData;
        f.target=uint16_t(s.slot-s.self+i);
        f.part=uint16_t(32*b);
        f.checksum=mask;
        return true;
      }
    }
    return false;
  }

public:
  uint32_t total=0,checksum=0,repairs=0,tx=0,firstAir=0;
  uint8_t fault=0;
  bool assembled()const{return s.formed;}
  bool aired()const{return s.verified;}
  bool airSent()const{return s.emitting && s.cursor>0;}
  uint16_t at(uint32_t i)const{
    uint16_t word=0;
    if(s.formed && i<total)slice(&word,nullptr,i,1);
    return word;
  }
  void begin(uint32_t session,uint32_t group,uint8_t slot,uint32_t first,uint32_t last,
             const uint16_t* values,uint32_t n,uint32_t now){
    // No full buffer clear and no dynamic allocation in either phase.
    memset(&s,0,sizeof s);
    total=checksum=repairs=tx=firstAir=fault=0;
    if(!session || !group || slot>=12 || !first || first>last ||
        last-first>=kTurns || (n&&!values)){fault=64;return;}
    s.maxLocal=(last-first+1)*(kValues/kTurns);
    if(n>s.maxLocal){fault=64;return;}
    s.session=session;s.group=group;s.slot=slot;s.first=first;s.last=last;
    s.self=slot%peers;
    s.lengths[s.self]=n;
    if(n)memcpy(rows[s.self],values,2*n);
    phase(now);
  }
  void startAir(uint32_t now){
    if(fault || s.emitting)return;
    if(!s.formed){fault=65;return;}
    s.emitting=true;
    phase(now);
  }
  void receive(const TableFrame& f,unsigned len,uint32_t /*now*/){
    if(fault || !s.session || len<40 || len>sizeof f || f.magic!=tableMagic ||
       f.session!=s.session || f.group!=s.group || f.first!=s.first || f.last!=s.last ||
       f.slot/peers!=s.slot/peers || f.slot==s.slot ||
       f.n>TableFrame::chunk || len!=f.size() || f.crc!=frameCrc(f))return;
    const unsigned i=f.slot%peers;
    if(f.kind==TableFrame::NeedData || f.kind==TableFrame::NeedAir){
      if(f.target!=s.slot || f.n || f.total || (f.part%32) ||
          (f.kind==TableFrame::NeedAir)!=s.emitting)return;
      const unsigned b=f.part/32;
      if(b<blocks)s.repair[b]|=f.checksum&wanted(s.cursor,b);
      return;
    }
    const bool air=f.kind==TableFrame::Air;
    if(f.target || (!air && (f.kind!=TableFrame::Data || s.emitting)) ||
       (air && !s.formed) || f.total>(air?peers:1)*s.maxLocal ||
       f.part>=parts(f.total) || f.n!=width(f.total,f.part))return;
    auto& receipt=air?s.air[i]:s.data[i];
    const unsigned offset=f.part*TableFrame::chunk;
    const uint32_t bit=1u<<(f.part%32);
    auto& bits=receipt.bits[f.part/32];
    if(air){
      // An AIR packet can reach a peer just before its own local deadline.
      if(f.total!=total || f.checksum!=checksum ||
         !slice(nullptr,f.values,offset,f.n)){fault=66;return;}
    }else{
      if(f.checksum)return;
      if(receipt.count && s.lengths[i]!=f.total){fault=67;return;}
      s.lengths[i]=f.total;
      if(bits&bit){
        if(memcmp(rows[i]+offset,f.values,2*f.n))fault=67;
        return;
      }
      memcpy(rows[i]+offset,f.values,2*f.n);
    }
    if(bits&bit)return;
    bits|=bit;
    ++receipt.count;
    checkReady();
  }
  // Immediately pass each non-empty result to the radio and then call sent().
  unsigned next(TableFrame& f,uint32_t now){
    if(fault || !s.session || s.pendingKind)return 0;
    const uint32_t n=s.emitting?total:s.lengths[s.self];
    const unsigned count=parts(n);
    const bool due=!before(now,s.sendAt);
    unsigned part=count;
    if(due){
      if(s.cursor<count)part=s.cursor;
      else for(unsigned b=0;b*32<count;b++){
        if(!s.repair[b])continue;
        part=32*b+__builtin_ctz(s.repair[b]);break;
      }
    }
    memset(&f,0,40);
    if(part<count){
      f.kind=s.emitting?TableFrame::Air:TableFrame::Data;
      f.part=uint16_t(part);f.total=n;f.n=uint16_t(width(n,part));
      if(s.emitting){
        f.checksum=checksum;
        if(!slice(f.values,nullptr,part*TableFrame::chunk,f.n)){fault=68;return 0;}
      }else memcpy(f.values,rows[s.self]+part*TableFrame::chunk,2*f.n);
    }else if((s.emitting?s.verified:s.formed) || !request(f,now))return 0;
    f.magic=tableMagic;f.session=s.session;f.group=s.group;f.slot=s.slot;
    f.first=s.first;f.last=s.last;
    f.crc=frameCrc(f);
    s.pendingKind=f.kind;s.pending=f.part;
    return f.size();
  }
  void sent(bool ok,uint32_t now){
    if(!s.pendingKind)return;
    const uint8_t kind=s.pendingKind;s.pendingKind=0;
    if(!ok)return; // no advancement on local queue rejection
    ++tx;
    if(kind==TableFrame::NeedData || kind==TableFrame::NeedAir){
      auto& r=s.emitting?s.air[s.source]:s.data[s.source];
      r.askAt=now+26000u;
      s.askFrom=(s.source+1)%peers;
      s.askAt=now+2000u;
      return;
    }
    if(s.pending==s.cursor){
      if(s.emitting && !s.cursor)firstAir=now;
      ++s.cursor;
      s.sendAt=now+(s.emitting && s.cursor==1?secondAirDelay():cadence());
      checkReady();
    }else{
      s.repair[s.pending/32]&=~(1u<<(s.pending%32));
      ++repairs;
      // A repair is a full-size frame, just like a normal fragment.
      s.sendAt=now+(cadence()<10000u ? cadence() : 10000u);
    }
  }
};
} // namespace bd
