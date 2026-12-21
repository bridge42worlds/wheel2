#pragma once
#include <stdint.h>
#include <string.h>

namespace table3 {
constexpr uint32_t magic=0x33545752;
constexpr unsigned capacity=24576, maxFrame=1470;
enum Kind:uint8_t { PART=1, ASK=2, REPORT=3 };
#pragma pack(push,1)
struct Header {
  uint32_t tag,session,group,bytes;
  uint16_t frame,index;
  uint8_t wheel,sender,kind,round;
};
#pragma pack(pop)
static_assert(sizeof(Header)==24,"wire format");
struct Mask {
  uint8_t bits[16]{};
  bool has(unsigned i) const {return i<128 && (bits[i/8] & (1u<<(i%8)));}
  void set(unsigned i) {if(i<128)bits[i/8]|=1u<<(i%8);}
  unsigned missing(unsigned count) const {
    unsigned n=0;
    for(unsigned i=0;i<count;i++) if(!has(i))++n;
    return n;
  }
};
inline bool valid(const Header &h){
  return h.tag==magic && h.session && h.group && h.sender && (h.wheel==1||h.wheel==2)
      && h.frame>=250 && h.frame<=maxFrame && h.bytes<=capacity && h.round<5;
}
inline unsigned chunk(const Header &h){return h.frame-sizeof(Header);}
inline unsigned parts(const Header &h){return h.bytes ? (h.bytes+chunk(h)-1)/chunk(h):1;}
inline bool same(const Header &x,const Header &y){
  return valid(x) && valid(y) && x.session==y.session && x.group==y.group && x.bytes==y.bytes &&
         x.frame==y.frame && x.wheel==y.wheel && x.sender==y.sender;
}
inline unsigned length(const Header &h){
  if(!valid(h)||h.index>=parts(h))return 0;
  const unsigned left=h.bytes-chunk(h)*h.index;
  return sizeof(Header)+(left<chunk(h)?left:chunk(h));
}
struct Receiver {
  Header key{};
  Mask received{};
  uint8_t data[capacity];
  bool conflict=false;
  void reset(Header h){key=h;received=Mask{};conflict=false;}
  bool take(const Header &h, const uint8_t* payload, unsigned total){
    if(!same(key,h)||h.kind!=PART||!length(h)||total!=length(h))return false;
    auto dst=data+chunk(h)*h.index;
    if(received.has(h.index)){
      if(memcmp(dst,payload,total-sizeof(Header)))conflict=true;
      return !conflict;
    }
    memcpy(dst,payload,total-sizeof(Header));received.set(h.index);
    return true;
  }
  bool ready() const {return valid(key) && !conflict && !received.missing(parts(key));}
};
}
