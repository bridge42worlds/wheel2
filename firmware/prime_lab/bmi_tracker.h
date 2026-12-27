#pragma once
// Portable controller. Local timestamps in us, XYZ in signed 4096 LSB/g.
// Offsets are the measured delays from slot 1, in the direction of travel.
namespace bw {
constexpr float tau=6.28318530718f;
struct Sensor {float bias[3],inward[3],axis[3],radius,deg;};
// s[] is in passage order. hw[] selects the hardware channel A68,B68,A69,B69.
struct Profile {
  unsigned revision;
  Sensor s[4];
  uint8_t hw[4]={0,1,2,3};
};
struct Plan {uint32_t entry[4],width,period;float spread;};
struct Point {uint32_t t;float r,h;};
inline float dot(const float* a,const float* b){
  return a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
}
inline bool valid(const Profile& p){
  if(!p.revision)return false;
  for(int i=0;i<4;i++){
    auto& s=p.s[i];
    float step=i?s.deg-p.s[i-1].deg:15;
    if(!(step>=12 && step<=17.8f && (i||s.deg==0) &&
         s.radius>=.03f && s.radius<=1.5f && dot(s.bias,s.bias)<1 &&
         fabsf(dot(s.inward,s.inward)-1)<.01f && fabsf(dot(s.axis,s.axis)-1)<.01f &&
         fabsf(dot(s.inward,s.axis))<.12f))return false;
  }
  return true;
}
struct Track {
  static constexpr int size=48;
  Point samples[4][size];
  unsigned head=0,n=0;
  void clear(){head=n=0;}
  bool add(const Profile& p,const uint32_t t[4],const int16_t xyz[4][3]){
    if(n && t[0]-samples[0][(head+size-1)%size].t>300000)clear();
    for(int i=0;i<4;i++){
      auto& s=p.s[i];float f[3],tangent[3];
      for(int k=0;k<3;k++){
        if(abs(int(xyz[i][k]))>=32700){clear();return false;}
        f[k]=xyz[i][k]/4096.f-s.bias[k];
        int a=(k+1)%3,b=(k+2)%3;
        tangent[k]=s.axis[a]*s.inward[b]-s.axis[b]*s.inward[a];
      }
      samples[i][head]={t[i],dot(f,s.inward),dot(f,tangent)};
    }
    head=(head+1)%size;
    if(n<size)n++;
    return true;
  }
  // Least squares at a trial frequency. Independent sine and cosine gains
  // permit an elliptical trace. Constant radial term checks omega^2*r/g.
  struct Fit {float err,top,center,amplitude;};
  Fit fit(unsigned i,float w,uint32_t now)const{
    float c=0,s=0,cc=0,ss=0,cs=0,r=0,h=0,rc=0,rs=0,hc=0,hs=0,q=0;
    for(unsigned k=0;k<n;k++){
      auto& x=samples[i][k];
      float a=w*int32_t(x.t-now)*1e-6f,u=cosf(a),v=sinf(a);
      c+=u;s+=v;cc+=u*u;ss+=v*v;cs+=u*v;
      r+=x.r;h+=x.h;rc+=x.r*u;rs+=x.r*v;hc+=x.h*u;hs+=x.h*v;
      q+=x.r*x.r+x.h*x.h;
    }
    q-=(r*r+h*h)/n;
    cc-=c*c/n;ss-=s*s/n;cs-=c*s/n;
    rc-=r*c/n;rs-=r*s/n;hc-=h*c/n;hs-=h*s/n;
    float det=cc*ss-cs*cs;
    if(det<1)return {1e6f,0,0,0};
    float a=(rc*ss-rs*cs)/det,b=(rs*cc-rc*cs)/det;
    float d=(hc*ss-hs*cs)/det,e=(hs*cc-hc*cs)/det;
    // Tangential zero crossing with negative radial gravity = upper point.
    float top=atan2f(-d,e);
    if(a*e-b*d>0)top+=tau/2;
    return {(q-a*rc-b*rs-d*hc-e*hs)/n,top,(r-a*c-b*s)/n,fabsf(a*e-b*d)};
  }
  bool predict(const Profile& p,uint32_t now,Plan& plan)const{
    if(n<size||now-samples[0][(head+size-1)%size].t>50000)return false;
    float w=0,best=1e6f;
    for(float step:{.4f,.04f,.004f}){
      float mid=w?w:7.6f;
      best=1e6f;
      for(int k=-5;k<=5;k++){
        float trial=mid+step*k;
        auto f=fit(0,trial,now);
        if(f.err<best){best=f.err;w=trial;}
      }
    }
    if(w<6.f||w>9.2f)return false;
    float center[4],mean=0;
    for(int i=0;i<4;i++){
      Fit f=fit(i,w,now);
      if(!(f.err<.0036f && f.amplitude>.65f && f.amplitude<1.4f &&
           fabsf(f.center-p.s[i].radius*w*w/9.80665f)<.09f))return false;
      float v=f.top-p.s[i].deg*tau/360;
      center[i]=i?center[0]+remainderf(v-center[0],tau):v;
      mean+=center[i]/4;
    }
    float spread=0;
    for(float x:center)spread=fmaxf(spread,fabsf(x-mean)*360/tau);
    if(spread>1.0f)return false;
    float us=1e6f/w;
    plan.period=lroundf(tau*us);
    plan.width=lroundf(tau*us/20);
    plan.spread=spread;
    float ahead=fmodf(mean-tau/40+2*tau,tau);
    for(int i=0;i<4;i++)plan.entry[i]=now+uint32_t(lroundf((ahead+p.s[i].deg*tau/360)*us));
    return true;
  }
};
}
