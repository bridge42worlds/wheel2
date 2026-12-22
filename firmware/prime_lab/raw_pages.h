#pragma once
// For each XYZ word at most two primes: odd n alone, or both neighbours.
// Even prime 2 contributes 2 and 3 only.
namespace rawpages {
constexpr int perWindow(int frames) { return 6*frames; }
constexpr int firstRows=60, tableRows=60;
template<class F> void pages(int n,int rows,F emit){
  for(int start=0;start<n;start+=rows)
    emit(start,n-start<rows?n-start:rows);
}
inline bool acceptPage(uint64_t& seen,unsigned index){
  if(index>=64 || ((seen>>index)&1))return false;
  seen|=uint64_t(1)<<index;
  return true;
}
}
