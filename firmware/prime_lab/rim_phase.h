#pragma once
#include <stdint.h>
#include <math.h>

// Local cell clock in turns. The fit sees only completed revolutions.
// All four sensors share the same speed; individual phase offsets are frozen
// after acquisition. No threshold on the current sample participates in its gate.
namespace rimphase {
inline float wrap(float x){return x-floorf(x+.5f);}
struct Fit {
  float x,y,z,xx,xy,yy,xz,yz;
  unsigned n;
  void add(float a,float b,float energy){
    x+=a;y+=b;z+=energy;xx+=a*a;xy+=a*b;yy+=b*b;xz+=a*energy;yz+=b*energy;n++;
  }
  bool top(float& phase)const{
    if(n<60)return false;
    float a=xx-x*x/n,b=xy-x*y/n,c=yy-y*y/n,d=a*c-b*b;
    if(d<.12f*n*n)return false;
    float u=xz-x*z/n,v=yz-y*z/n;
    float p=(c*u-b*v)/d,q=(a*v-b*u)/d;
    if(p*p+q*q<.36f)return false;
    phase=atan2f(-q,-p)/6.28318530718f;
    return true;
  }
};
struct Clock {
  Fit fit[4]{};
  float top[4]{},period=0,previous=0;
  int64_t origin=0,last=0;
  unsigned updates=0;
  void reset(int64_t now,float seed){
    *this=Clock{};
    origin=last=now;period=previous=seed;
  }
  bool advance(){
    float z[4],err[4];
    unsigned n=0;
    for(unsigned i=0;i<4;i++){
      if(!fit[i].top(z[i])){if(!updates)return false;continue;}
      if(updates){
        float e=wrap(z[i]-top[i]);
        if(fabsf(e)>.12f)continue;
        unsigned j=n++;
        while(j && err[j-1]>e){err[j]=err[j-1];j--;}
        err[j]=e;
      }
    }
    float shift=0;
    if(updates){
      if(n<3)return false;
      shift=(err[(n-1)/2]+err[n/2])*.5f;
      // The observed phase refers to the middle of the last revolution.
      // Extrapolate to the boundary using the previous phase difference.
      float measured=(previous+period)*.5f+shift*period;
      float next=.35f*period+.65f*measured;
      if(next<700000 || next>1100000)return false;
      previous=period;period=next;
    }
    origin+=int64_t(previous+.5f);
    for(unsigned i=0;i<4;i++){
      top[i]=updates?wrap(top[i]+shift):z[i];
      fit[i]=Fit{};
    }
    updates++;
    return true;
  }
  void tick(int64_t us,float seed){
    if(!period || us-last>40000 || us<=last)reset(us,seed);
    last=us;
    if(us-origin>=period && !advance())reset(us,seed);
  }
  // Negative angle before top. Invalid estimates are distinct from zero degrees.
  int angle(unsigned i,int64_t us,float energy,int correction=0){
    float p=float(us-origin)/period;
    fit[i].add(cosf(p*6.28318530718f),sinf(p*6.28318530718f),energy);
    return updates>=2?int(lroundf(wrap(p-top[i]-correction/36000.f)*36000.f)):36000;
  }
};
inline bool inside(int angle){return angle>=-750 && angle<750;}
}
