#pragma once
// Dedicated D8/D9 bench. Two FIFO length snapshots delimit each window.
// Discard the prefix and leave post-window arrivals out of the analysis.
#ifdef BMI25_CADENCE
uint32_t quietUntil18;
#endif
namespace bmi25 {
struct Plan {uint8_t range,conf,down; uint32_t us;};
constexpr Plan plan[]={
#ifdef BMI25_CADENCE
 {3,0x2c,0,40541}};
#else
 {3,0x2c,0,40541},{3,0x2c,128,40541},{3,0x1c,128,40541},{3,0x0c,128,40541},
 {5,0x2c,0,40541},{8,0x2c,0,40541},{12,0x2c,0,40541},
 {3,0x2c,0,41363},{12,0x2c,0,41363},{3,0x2c,0,40541}};
#endif
struct Result {
 unsigned ticks,clockUs,calOff,fill90;
 unsigned cfg,err,io,late,full,n,frames,us,lo,hi,peak,readMax,jitter,off,repeat,prime,minus,plus,both,pmin,pmax;
 unsigned odd[3],bits[3],zeros[3]; uint64_t diff[3]; int64_t sum[3];
};
static Result results[sizeof(plan)/sizeof(*plan)];
static unsigned done,turn;
static PrimeStats checks;
static uint8_t data[1024];
static bool read(uint8_t reg,uint8_t* b,size_t n){
 Wire.beginTransmission(0x69);Wire.write(reg);
 if(Wire.endTransmission(false)||Wire.requestFrom(0x69,n)!=n)return false;
 while(n--) *b++=Wire.read();
 return true;
}
static bool set(uint8_t reg,uint8_t v){
 Wire.beginTransmission(0x69);Wire.write(reg);Wire.write(v);
 bool ok=Wire.endTransmission()==0;
 delay(2);
 uint8_t b;
 return ok && (reg==0x7e || (read(reg,&b,1)&&b==v));
}
static bool length(unsigned& count,uint32_t& t){
 uint8_t b[2];
 bool ok=read(0x22,b,2);t=micros();
 if(!ok)return false;
 count=b[0]+256*(b[1]&7);
 return count%6==0;
}
static void capture(Result& r,Plan p){
 if(!set(0x7e,0xb0)){r.io++;return;}
 unsigned pre,end;uint32_t start,stop;
 if(!length(pre,start)){r.io++;return;}
 while(int32_t(start+p.us-micros())>2300)vTaskDelay(1);
 while(int32_t(start+p.us-micros())>300){}
 if(!length(end,stop)||end<=pre){r.io++;return;}
 const unsigned elapsed=stop-start, delta=abs(int(elapsed)-int(p.us));
 if(delta>r.jitter)r.jitter=delta;
 if(end>r.peak)r.peak=end;
 if(end>=1020){r.full++;return;}
 for(unsigned k=0;k<end;k+=120)
   if(!read(0x24,data+k,min(120u,end-k))){r.io++;return;}
 unsigned dt=micros()-stop;
 if(dt>r.readMax)r.readMax=dt;
 if(delta>500){r.late++;return;}
 unsigned frames=(end-pre)/6;
 if(frames<elapsed/625||frames>(elapsed+624)/625)r.off++;
 if(!r.n||frames<r.lo)r.lo=frames;
 if(frames>r.hi)r.hi=frames;
 if(r.clockUs){
   double estimate=double(elapsed)*r.ticks/(16.0*r.clockUs);
   if(frames<floor(estimate)||frames>ceil(estimate))r.calOff++;
 }
 r.us+=elapsed;r.frames+=frames;
 unsigned hits=0;int last[3]={};
 for(unsigned k=pre;k<end;k+=6){
   if(k>pre && !memcmp(data+k,data+k-6,6))r.repeat++;
   for(int j=0;j<3;j++){
     auto b=data+k+j*2;
     uint16_t x=b[0]+256*b[1];int y=int16_t(x);
     r.sum[j]+=y;r.bits[j]|=x;r.zeros[j]|=uint16_t(~x);r.odd[j]+=x&1;
     if(k>pre){int64_t d=y-last[j];r.diff[j]+=d*d;}
     last[j]=y;
     if(prime_small(x,checks)){r.prime++;hits++;}
     if(!(x&1)){
       bool l=x && prime_small(x-1,checks),h=prime_small(x+1,checks);
       r.minus+=l;r.plus+=h;r.both+=l&&h;hits+=l+h;
     }
   }
 }
 if(!r.n||hits<r.pmin)r.pmin=hits;
 if(hits>r.pmax)r.pmax=hits;
 r.n++;
}
static void run(void*){
 delay(72000);
 uint8_t id=0;
 for(unsigned j=0;j<sizeof(plan)/sizeof(*plan);j++){
   auto& r=results[j];auto p=plan[j];
   bool ok=read(0,&id,1)&&id==0xd1 && set(0x7e,0x11);
   delay(20);
   ok=ok&&set(0x47,0)&&set(0x40,p.conf)&&set(0x41,p.range)&&set(0x45,p.down)&&set(0x47,0x40);
   delay(60);
   uint8_t status[2]={};
   r.cfg=ok&&read(2,status,2)&&(status[1]&48)==16;
   r.err=status[0];
#ifdef BMI25_CADENCE
   if(r.cfg){
     auto stamp=[](uint32_t& val,uint32_t& at){
       uint8_t b[3];
       if(!read(0x18,b,3))return false;
       at=micros();val=b[0]|(b[1]<<8)|(b[2]<<16);return true;
     };
     uint32_t a,b,t,u;
     if(stamp(a,t)){
       delay(5000);
       if(stamp(b,u)){r.ticks=(b-a)&0xffffff;r.clockUs=u-t;}
     }
     if(set(0x7e,0xb0)){
       delay(88);uint32_t ts;length(r.fill90,ts);
     }
   }
   uint32_t due=micros()+50000;
#endif
   if(r.cfg)for(unsigned i=0;i<240;i++){
     __atomic_store_n(&turn,i+1,__ATOMIC_RELAXED);
#ifdef BMI25_CADENCE
     while(int32_t(due-micros())>22000)delay(1);
     __atomic_store_n(&quietUntil18,due+60000,__ATOMIC_RELEASE);
     while(int32_t(due-micros())>2500)delay(1);
     while(int32_t(due-micros())>0){}
     due+=810811;
#endif
     capture(r,p);
     delay(25);
   }
   if(id==0xd1)set(0x47,0);
   __atomic_store_n(&done,j+1,__ATOMIC_RELEASE);
 }
 __atomic_store_n(&turn,0,__ATOMIC_RELAXED);
 vTaskDelete(nullptr);
}
static void tel(Out& o){
 static unsigned page;
 unsigned n=__atomic_load_n(&done,__ATOMIC_ACQUIRE);
 add(o,",\"s\":[],\"b25\":[%u,%u",n,__atomic_load_n(&turn,__ATOMIC_RELAXED));
 if(n){
   unsigned j=page++%n;auto p=plan[j];auto& r=results[j];
   for(unsigned x:{j,unsigned(p.range),unsigned(p.conf),unsigned(p.down),unsigned(p.us),r.cfg,r.err,r.io,r.late,r.full,r.n,r.frames,r.us,r.lo,r.hi,r.peak,r.readMax,r.jitter,r.off,r.repeat,r.prime,r.minus,r.plus,r.both,r.pmin,r.pmax})add(o,",%u",x);
#ifdef BMI25_CADENCE
   add(o,",%u,%u,%u,%u",r.ticks,r.clockUs,r.calOff,r.fill90);
#endif
   for(int a=0;a<3;a++)add(o,",%u,%u,%llu,%lld",r.odd[a],r.bits[a]&r.zeros[a],r.diff[a],r.sum[a]);
 }
 add(o,"]");
}
}
