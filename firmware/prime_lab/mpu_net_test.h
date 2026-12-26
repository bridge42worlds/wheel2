#pragma once
static bool setup_chip(Sens&, bool);
// MPU_BOOT_TEST only, included in namespace p3. Same XYZ FIFO layout as mpu24.
// Status 1 running, 2 frozen and drained, 3 failed, 4 unexpected chip/init error.
static volatile int32_t bench[4][10];
static int probe[2][4];

struct Bin { int n,sum[3],pr; float mean,m2,lo,hi; };
static Bin cur[4], (*hist)[4];
static int published;
static volatile int phase,tot[8][7];
static PrimeStats checks;
#ifdef MPU_BIT_AUDIT
// One independent run. No normalisation in the primary prime count.
static constexpr int RUNS=1, SECONDS_PER_RUN=60;
static PrimeStats shifted;
static volatile unsigned masks[12], odd[12], hits[12], shiftedHits[12];
#else
static constexpr int RUNS=2, SECONDS_PER_RUN=600;
#endif
static void observe(int i,int16_t* v) {
  Bin& b=cur[i]; float sq=0;
  for(int k=0;k<3;k++) {
    b.sum[k]+=v[k]; sq+=float(v[k])*v[k];
#ifdef MPU_BIT_AUDIT
    int axis=3*i+k;
    uint16_t raw=uint16_t(v[k]);
    masks[axis]|=raw;
    odd[axis]+=raw&1;
    if(prime_small(raw,checks)) {hits[axis]++; b.pr++;}
    if(prime_small(raw>>1,shifted)) shiftedHits[axis]++;
#else
    if(phase==2 && prime_small(uint16_t(v[k]),checks)) b.pr++;
#endif
  }
  float a=sqrtf(sq)*(1e6f/8192), diff=a-b.mean;
  if(!b.n || a<b.lo) b.lo=a;
  if(a>b.hi) b.hi=a;
  b.mean+=diff/float(++b.n); b.m2+=diff*(a-b.mean);
}

#ifdef MPU_RAW_PROBE
// ACCEL_CONFIG2, CONFIG, SMPLRT_DIV, ACCEL_CONFIG. One row at a time.
static const uint8_t modes[][4]={{0,2,0,8},{8,2,0,8},{8,0,1,8},{8,0,0,8},{8,0,1,0},{8,2,0,0},{0,2,0,0},{8,0,1,16},{8,0,1,24}
#ifdef MPU_SIM16
,{0,2,0,16},{8,2,0,24}
#endif
};
static constexpr int NM=sizeof(modes)/sizeof(modes[0]);
static int diag[NM][4][20];
static int readyModes;
#endif
#ifdef MPU_SIM16
static bool simTel(Out&);
#endif
static bool long_tel(Out& o) {
#ifdef MPU_SIM16
  return simTel(o);
#endif
#ifdef MPU_RAW_PROBE
  { int n=__atomic_load_n(&readyModes,__ATOMIC_ACQUIRE);
  if(!n) return false;
  static unsigned page=0;
  int m=page++%n;
  add(o,",\"s\":[],\"ready\":%d,\"row\":%d,\"reg\":[%d,%d,%d,%d],\"diag\":[",n,m,modes[m][0],modes[m][1],modes[m][2],modes[m][3]);
  for(int i=0;i<4;++i) {
    add(o,"%s[",i?",":"");
    for(int j=0;j<20;++j) add(o,"%s%d",j?",":"",diag[m][i][j]);
    add(o,"]");
  }
  add(o,"]"); return true; }
#endif
  if(!phase) return false;
  int n=__atomic_load_n(&published,__ATOMIC_ACQUIRE);
  add(o,",\"s\":[],\"phase\":%d,\"bins\":%d,\"tot\":[",phase,n);
  for(int i=0;i<8;i++) {
    auto t=tot[i];
    add(o,"%s[%d,%d,%d,%d,%d,%d,%d]",i?",":"",t[0],t[1],t[2],t[3],t[4],t[5],t[6]);
  }
#ifdef MPU_BIT_AUDIT
  add(o,"],\"words\":[%u,%u],\"audit\":[",unsigned(checks.cand),unsigned(shifted.cand));
  for(int i=0;i<12;i++)
    add(o,"%s[%u,%u,%u,%u]",i?",":"",masks[i],odd[i],hits[i],shiftedHits[i]);
  add(o,"]");
  return true;
#else
  add(o,"],\"sec\":[");
  static unsigned replay=0;
  for(int k=0;k<3 && k<n;k++) {
    int idx=(k==2 && n>3)?(replay++%(n-2)):n-1-k;
    add(o,"%s[%d",k?",":"",idx);
    for(const Bin& b:hist[idx])
      add(o,",[%d,%d,%d,%d,%d,%d,%d,%d,%d]",b.n,b.sum[0],b.sum[1],b.sum[2],int(b.mean+.5f),
        int(sqrtf(fmaxf(0,b.m2)/(b.n?b.n:1))+.5f),int(b.lo),int(b.hi),b.pr);
    add(o,"]");
  }
  add(o,"]"); return true;
#endif
}
struct BenchSensor {
  uint8_t who;
  uint32_t startUs=0, stopUs=0;
  uint32_t elapsed() const { return startUs ? (stopUs ? stopUs : micros())-startUs : 0; }
  TwoWire *bus;
  uint8_t addr;
  uint32_t frames, peak, gap, errors, overflow, last;
  int16_t xyz[3];
  bool writeReg(uint8_t reg, uint8_t val) {
    bus->beginTransmission(addr);
    bus->write(reg); bus->write(val);
    return bus->endTransmission() == 0;
  }
  bool readReg(uint8_t reg, uint8_t *out, size_t len) {
    bus->beginTransmission(addr); bus->write(reg);
    if (bus->endTransmission(false) || bus->requestFrom(addr,len)!=len) return false;
    while (len--) *out++ = bus->read();
    return true;
  }
  bool matches(uint8_t reg,uint8_t value) {
    uint8_t actual;
    return readReg(reg,&actual,1) && actual==value;
  }
  bool configure() {
    uint8_t id;
    if (!readReg(0x75,&id,1) || (id!=0x70 && (id & 0x7e)!=0x68) || !writeReg(0x6b,0x80)) return false;
    who=id;
    delay(120);
    if (!writeReg(0x6b,1)) return false;
    delay(40);
    // DLPF 2, divider 0, +/-4g, only XYZ in FIFO.
    return writeReg(0x1a,2) && writeReg(0x19,0) && writeReg(0x1c,8) &&
           writeReg(0x38,0x10) && writeReg(0x23,0) && writeReg(0x6a,4) &&
           matches(0x19,0) && matches(0x1a,2) && matches(0x1c,8);
  }
  bool beginCapture() {
    if (!writeReg(0x6a,0x40)) return false;
    last=startUs=micros();
    return writeReg(0x23,8) && matches(0x23,8) && matches(0x6a,0x40);
  }
  bool freeze() {
    bool ok=writeReg(0x23,0);
    stopUs=micros();
    return ok && matches(0x23,0);
  }
  bool drained() {
    uint8_t b[2],status;
    if(!readReg(0x3a,&status,1) || !readReg(0x72,b,2)) return false;
    if(status&16) ++overflow;
    return !overflow && !b[0] && !b[1];
  }
  bool service(int i) {
    uint32_t now=micros();
    if(now-last>gap) gap=now-last; last=now;
    uint8_t status,b[96];
    if (!readReg(0x3a,&status,1) || !readReg(0x72,b,2)) return false;
    uint32_t count=b[0]*256u+b[1];
    if(count>peak) peak=count;
    if ((status&16) || count>=512) {++overflow; return false;}
    for (unsigned left=count/6; left;) {
      unsigned n=left<16u ? left : 16u;
      if (!readReg(0x74,b,6*n)) return false;

      for (unsigned j=0;j<6*n;j+=6) {
        for (int k=0;k<3;k++) xyz[k]=int16_t(b[j+2*k]*256+b[j+2*k+1]);
        observe(i,xyz); ++frames;
      }
      left-=n;
    }
    return true;
  }
};


#ifdef MPU_RAW_PROBE
static bool inspectRaw(BenchSensor& x,int mode,int slot) {
  const auto c=modes[mode];
  auto r=diag[mode][slot];
  const uint8_t reg[]={0x1d,0x1a,0x19,0x1c};
  if(!x.writeReg(0x23,0) || !x.writeReg(0x6a,0)) return false;
  for(int k=0;k<4;++k) if(!x.writeReg(reg[k],c[k]) || !x.matches(reg[k],c[k])) return false;
  delay(25);
  uint8_t bytes[96],status;
  for(int j=0;j<64;j++) {
    if(!x.readReg(0x3b,bytes,6)) return false;
    for(int k=0;k<3;++k) {
      r[1+k]|=(bytes[2*k]<<8)|bytes[2*k+1];
      r[7]+=bytes[2*k+1]&1;
    }
  }
  for(int j=0;j<24;j++) {
    if(s_on || !x.writeReg(0x6a,4) || !x.readReg(0x3a,&status,1) || !x.writeReg(0x6a,0x40)) return false;
    uint32_t t=micros();
    if(!x.writeReg(0x23,8)) return false;
    delayMicroseconds(j%2?7850:2850);
    uint32_t dt=micros()-t;
    if(!x.writeReg(0x23,0) || !x.readReg(0x3a,&status,1) || !x.readReg(0x72,bytes,2)) return false;
    unsigned count=bytes[0]*256+bytes[1];
    if((status&16) || count>=512 || !count || count%6) {++r[11]; continue;}
    int base=j%2?14:12;
    r[base]+=count/6; r[base+1]+=dt; r[16+j%2]++;
    uint8_t prev[6]={}; bool first=true;
    while(count) {
      unsigned len=count>96?96:count;
      if(!x.readReg(0x74,bytes,len)) return false;
      for(unsigned z=0;z<len;z+=6) {
        uint8_t* a=bytes+z;
        for(int k=0;k<3;k++) {
          int word=(a[2*k]<<8)|a[2*k+1];
          r[4+k]|=word;
          r[8]+=word&1;
          r[18]+=(word==2);
          r[19]+=(word==0x7fff || word==0x8000);
        }
        if(!first) {++r[9]; if(!memcmp(prev,a,6)) ++r[10];}
        memcpy(prev,a,6); first=false;
      }
      count-=len;
    }
    delay(1);
  }
  return true;
}
#endif
#ifdef MPU_SIM16
#ifdef MPU_TEMP24
// Called only on the bus-owning task, never inside capture or parallel drains.
static BenchSensor* tempDevices;
static portMUX_TYPE tempLock24=portMUX_INITIALIZER_UNLOCKED;
struct MpuTemp { int raw[4],who[4]; unsigned mask,errors,reads,peakUs,stamp; };
static MpuTemp temperature24;
static void sampleTemp24(){
  if(!tempDevices)return;
  uint32_t now=millis();
  if(temperature24.reads && now-temperature24.stamp<2000)return;
  MpuTemp v=temperature24;
  v.mask=0; v.stamp=now; ++v.reads;
  uint32_t start=micros();
  for(int i=0;i<4;i++){
    auto& m=tempDevices[i];
    uint8_t b[2];
    v.who[i]=m.who;
    if(m.readReg(0x41,b,2)){
      v.raw[i]=int16_t(256*b[0]+b[1]);
      v.mask|=1u<<i;
    }else ++v.errors;
  }
  unsigned elapsed=micros()-start;
  if(elapsed>v.peakUs)v.peakUs=elapsed;
  portENTER_CRITICAL(&tempLock24);
  temperature24=v;
  portEXIT_CRITICAL(&tempLock24);
}
static void emitTemp24(Out& o){
  portENTER_CRITICAL(&tempLock24);
  auto v=temperature24;
  portEXIT_CRITICAL(&tempLock24);
  if(!v.reads)return;
  add(o,",\"mt\":[%u,%u,%u,%u,%u",v.mask,v.errors,v.reads,v.peakUs,unsigned(millis()-v.stamp));
  for(int i=0;i<4;i++)add(o,",%d,%d",v.who[i],v.raw[i]);
  add(o,"]");
}
#endif
#include "mpu_sim16.h"
#endif
static void run_fifo_test() {
  if (s_s[0].fed || s_on) return;
  Wire.setClock(400000);
  Wire1.setClock(400000);
  static BenchSensor m[4]={};
  for(int i=0;i<4;++i) {
    if(probe[i/2][2+i%2]<=0) continue;
    m[i].bus=i<2 ? &Wire : &Wire1;
    m[i].addr=0x68+i%2;
    bench[i][0]=m[i].configure()?1:4;
  }
  for(int i=0;i<4;++i) if(bench[i][0]!=1) return;
#ifdef MPU_RAW_PROBE
#ifdef MPU_SIM16
#ifdef MPU_TEMP24
  tempDevices=m;
#endif
  simulate16(m);
#else
  for(int mode=0;mode<NM;mode++) {
    for(int i=0;i<4;i++) diag[mode][i][0]=inspectRaw(m[i],mode,i)?1:-1;
    __atomic_store_n(&readyModes,mode+1,__ATOMIC_RELEASE);
  }
#endif
  for(int i=0;i<4;i++) m[i].configure();
  for(int i=0;i<2;i++) if(s_s[i].ok && is_mpu(s_s[i])) setup_chip(s_s[i],false);
  return;
#endif
  hist=(Bin(*)[4])heap_caps_calloc(RUNS*SECONDS_PER_RUN,sizeof(*hist),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  if(!hist) {phase=-9; return;}
  delay(8000);
  for(int run=0;run<RUNS && phase>=0;run++) {
    phase=run+1;
    for(int i=0;i<4;i++) {
      auto& x=m[i];
      x.frames=x.peak=x.gap=x.overflow=x.stopUs=0;
      uint8_t status;
      if(!x.writeReg(0x6a,4) || !x.readReg(0x3a,&status,1) || !x.beginCapture()) {phase=-1-i;break;}
    }
    uint32_t start=micros(), boundary=1000000;
    while(phase>0) {
      vTaskDelay(3);
      uint32_t elapsed=micros()-start;
      bool stop=elapsed>=SECONDS_PER_RUN*1000000UL || s_on;
      if(stop) for(int i=0;i<4;i++) if(!m[i].freeze()) phase=-1-i;
      for(int i=0;i<4;i++) {
        auto& x=m[i];
        bool ok=x.service(i) && (!stop || x.drained());
        auto r=tot[run*4+i];
        r[0]=x.frames; r[1]=x.elapsed(); r[2]=x.peak; r[3]=x.gap; r[4]=x.overflow;
        r[6]=ok?(stop?2:1):3;
        if(!ok) phase=-1-i;
      }
      if(s_on) phase=-10;
      if(phase<0) break;
      if(elapsed>=boundary) {
        int n=published;
        memcpy(hist[n],cur,sizeof cur);
        for(int i=0;i<4;i++) tot[run*4+i][5]+=cur[i].pr;
        memset(cur,0,sizeof cur);
        __atomic_store_n(&published,n+1,__ATOMIC_RELEASE);
        boundary+=1000000;
      }
      if(stop) break;
    }
  }
  if(phase>0) phase=3;
  for(int i=0;i<4;++i) if(m[i].bus) m[i].writeReg(0x23,0);
  for(int i=0;i<2;++i)
    if(s_s[i].ok && is_mpu(s_s[i])) s_s[i].mpu.fifo_begin();
}
