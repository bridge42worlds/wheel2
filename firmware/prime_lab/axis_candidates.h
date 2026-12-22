#pragma once
// Raw unsigned axis words are at most 18 bits. Preserve the input first.
// Negative one is never represented by unsigned wraparound.
template<class Emit>
inline void axisCandidates(uint32_t n, bool neighbors, Emit emit){
  emit(n);
  if(neighbors && !(n&1)){
    if(n) emit(n-1);
    emit(n+1);
  }
}
