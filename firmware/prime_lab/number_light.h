#pragma once
#include <stdint.h>

// Numeric Morse only. One unit is 500 ms, the gap between digits is 4 units.
// Every ID on the wheel has its own pattern within a common 20 s period.
namespace number_light {
constexpr uint32_t unit=500, cycle=20000, hour=3600000;
inline bool on(unsigned id,uint32_t elapsed){
  if(!id || id>99)return false;
  unsigned tick=(elapsed%cycle)/unit;
  for(unsigned div=id>=10?10:1;div;div/=10){
    unsigned d=(id/div)%10;
    for(unsigned k=0;k<5;k++){
      bool dot=d<=5 ? k<d : k>=d-5;
      unsigned length=dot?1:3;
      if(tick<length)return true;
      tick-=length;
      unsigned pause=k==4?4:1;
      if(tick<pause)return false;
      tick-=pause;
    }
  }
  return false;
}
}
