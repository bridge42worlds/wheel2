#pragma once
#include <stdint.h>
namespace turns {
// Angles in 1/20 degree. Interpolate on the appropriate side of the top.
// The same boundary expression is used on adjacent turns, including 360 degrees.
inline int64_t boundary(int64_t prev,int64_t top,int64_t next,int angle) {
  return angle<0 ? prev+(top-prev)*(7200+angle)/7200 : top+(next-top)*angle/7200;
}
inline bool close_group(uint32_t completed,uint32_t batch,uint32_t limit) {
  return completed==limit || completed%batch==0;
}
}
