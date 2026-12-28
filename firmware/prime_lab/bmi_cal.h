#pragma once
// Diagnostic image only. Keep raw ±8 g XYZ apart from prime inputs.
// The ring spans slightly more than a 1 s telemetry interval.
namespace bcal {
struct Frame {int64_t us; uint8_t xyz[6];};
constexpr unsigned N=18;
static Frame ring[N][4];
// Bosch 0x20/21: signed 1/512 K from 23 C. -32768 means unavailable.
static int16_t tempRaw[4]={-32768,-32768,-32768,-32768};
static unsigned tempErrors=0;
static unsigned head, count, present, errors;
static portMUX_TYPE mux=portMUX_INITIALIZER_UNLOCKED;
#ifdef BMI_CAL_FAST
// One overlapping snapshot per second. Send five MTU-sized pages; retain the
// usual 16 Hz XYZ stream independently for phase, speed and motor supervision.
struct NormFrame { int64_t start; uint16_t delta[4], magnitude[4]; };
static NormFrame normRing[160], normCopy[160];
static unsigned normHead, normCount, copied;
static unsigned slowReads, failedReads;
static NormFrame norms(const Frame (&frame)[4]){
  NormFrame row{};
  row.start=frame[0].us;
  for(unsigned i=0;i<4;i++){
    auto b=frame[i].xyz;
    float sum=0;
    for(unsigned j=0;j<6;j+=2){
      float axis=int16_t(uint16_t(b[j])|(uint16_t(b[j+1])<<8));
      sum+=axis*axis;
    }
    row.magnitude[i]=uint16_t(sqrtf(sum)+0.5f);
    row.delta[i]=uint16_t(frame[i].us-row.start);
  }
  return row;
}
static bool normPage(Out& o,unsigned page){
  if(page==0){
    portENTER_CRITICAL(&mux);
    copied=normCount;
    for(unsigned j=0;j<copied;j++)normCopy[j]=normRing[(normHead+160-copied+j)%160];
    portEXIT_CRITICAL(&mux);
  }
  unsigned first=32*page;
  if(first>=copied)return false;
  int64_t base=normCopy[first].start;
  add(o,",\"base\":%lld,\"norm\":\"",(long long)base);
  static const char hex[]="0123456789abcdef";
  for(unsigned j=first;j<copied && j<first+32;j++){
    const auto& row=normCopy[j];
    for(unsigned i=0;i<4;i++){
      int64_t dt=(row.start+row.delta[i]-base+4)/8;
      if(dt<0 || dt>65535 || o.n+8>=int(sizeof o.b))return false;
      uint32_t v=uint32_t(dt)<<16 | row.magnitude[i];
      for(int shift=28;shift>=0;shift-=4)o.b[o.n++]=hex[(v>>shift)&15];
    }
  }
  add(o,"\"");
  return !o.over;
}
#endif
static TwoWire& bus(unsigned i){return i&1?Wire1:Wire;}
static uint8_t addr(unsigned i){return 0x68+i/2;}
static bool read(unsigned i,uint8_t reg,uint8_t* b,size_t n){
  auto& w=bus(i);
  w.beginTransmission(addr(i));w.write(reg);
  if(w.endTransmission(false)||w.requestFrom(addr(i),n)!=n)return false;
  while(n--)*b++=w.read();
  return true;
}
#ifdef MPU_DUAL
struct CalIO {
  uint32_t now(){return micros();}
  void waitUntil(uint32_t target){
    while(int32_t(target-micros())>0)delay(1);
  }
  bool read(unsigned i,uint8_t reg,uint8_t* b,unsigned n){
    return bcal::read(i,reg,b,n);
  }
  bool write(unsigned i,uint8_t reg,uint8_t value){
    auto& w=bus(i);
    w.beginTransmission(addr(i));w.write(reg);w.write(value);
    return !w.endTransmission();
  }
};
static CalIO calIO;
#else
static bool set(unsigned i,uint8_t reg,uint8_t value){
  auto& w=bus(i);
  w.beginTransmission(addr(i));w.write(reg);w.write(value);
  if(w.endTransmission())return false;
  delay(reg==0x7e?20:2);
  uint8_t b;
  return reg==0x7e||(read(i,reg,&b,1)&&b==value);
}
#endif
// Only while acquisition is suspended. Probe the entire bus, including
// previously configured addresses, and always return to 400 kHz before retrying.
struct Probe {int stage[4],id[2][4],line[2],state[4];};
static Probe latestProbe;
static void diagnose(Probe& p){
  p.line[0]=digitalRead(SDA1_PIN)+2*digitalRead(SCL1_PIN);
  p.line[1]=digitalRead(SDA2_PIN)+2*digitalRead(SCL2_PIN);
  for(int k=0;k<2;k++){
    if(k){Wire.setClock(100000);Wire1.setClock(100000);}
    for(unsigned i=0;i<4;i++){
      uint8_t b[4];
#ifdef MPU_DUAL
      p.id[k][i]=read(i,0x75,b,1)?int(b[0]):-1;
      if(k)p.state[i]=p.id[k][i]<0||!read(i,0x6b,b,2)?-1:256*b[0]+b[1];
#else
      p.id[k][i]=read(i,0,b,4)?int(b[0]):-1;
      if(k)p.state[i]=p.id[k][i]<0?-1:256*b[2]+b[3];
#endif
    }
  }
  Wire.setClock(400000);Wire1.setClock(400000);
}
static int configure(unsigned i){
#ifdef MPU_DUAL
  return mdual::configureStatus(calIO,i);
#else
  uint8_t id,st[2];
  if(!read(i,0,&id,1))return 1;
  if(id!=0xd1)return 2;
  if(!set(i,0x7e,0x11))return 3;
  if(!set(i,0x47,0))return 4;
#if defined(BMI_CAL_AIR) || defined(BMI_STATIC4)
  if(!set(i,0x41,3))return 5;
  uint8_t range;
  if(!read(i,0x41,&range,1) || (range&15)!=3)return 5;
#else
  if(!set(i,0x41,8))return 5;
#endif
  if(!set(i,0x40,0x2c))return 6;
  if(!read(i,2,st,2))return 7;
  if(st[0])return 8;
  return (st[1]&48)==16?0:9;
#endif
}
#ifdef BMI_BUS_DIAG
static int diag[4][9];
static void probe(unsigned cycle){
  // Read only. Normal 400/100 kHz, reversed 100 kHz and reference bus.
  Wire.end();
  bool flip=cycle==2;
  auto& w=cycle==3?Wire1:Wire;
  if(cycle!=3)Wire.begin(flip?SCL1_PIN:SDA1_PIN,flip?SDA1_PIN:SCL1_PIN,cycle==0?400000:100000);
  w.setTimeOut(20);
  delay(10);
  int r[9]={1,digitalRead(cycle==3?SDA2_PIN:SDA1_PIN),digitalRead(cycle==3?SCL2_PIN:SCL1_PIN)};
  for(int j=0;j<2;j++){
    int a=0x68+j;
    w.beginTransmission(a);
    r[3+j*3]=w.endTransmission();
    r[4+j*3]=r[5+j*3]=-1;
    if(!r[3+j*3]){
      w.beginTransmission(a);w.write(0);
      if(!w.endTransmission(false)&&w.requestFrom((uint8_t)a,(size_t)4)==4){
        r[4+j*3]=w.read();w.read();r[5+j*3]=w.read()*256; r[5+j*3]+=w.read();
      }
    }
  }
  portENTER_CRITICAL(&mux);
  memcpy(diag[cycle],r,sizeof r);
  portEXIT_CRITICAL(&mux);
}
#endif
static void run(void*){
#ifdef BMI_BUS_DIAG
  for(unsigned k=0;;k++){probe(k%4);delay(500);}
#endif
  unsigned mask=0,err=0;
  for(;;){
    Probe cur{};
    for(unsigned i=0;i<4;i++)if(!(mask&(1u<<i))){
      cur.stage[i]=configure(i);
      if(!cur.stage[i])mask|=1u<<i;
    }
    if(mask!=15)diagnose(cur);
    portENTER_CRITICAL(&mux);
    latestProbe=cur;present=mask;head=count=0;
    portEXIT_CRITICAL(&mux);
    if(mask!=15){delay(1000);continue;}
    int64_t due=esp_timer_get_time();
#ifdef BMI_CAL_FAST
    unsigned sub=0;
    portENTER_CRITICAL(&mux);
    normHead=normCount=0;
    portEXIT_CRITICAL(&mux);
#endif
#ifndef MPU_DUAL
    int64_t nextTemp=due;
#endif
    while(mask==15){
#ifdef BMI_CAL_AIR
      if(bmi25::paused()){
        Frame idle[4]={};
        bmi25::measure(idle,0);
        portENTER_CRITICAL(&mux);
        count=normCount=0;
        portEXIT_CRITICAL(&mux);
        delay(200);
        due=esp_timer_get_time();
        continue;
      }
#endif
      Frame f[4]={};
      for(unsigned i=0;i<4;i++){
        int64_t t=esp_timer_get_time();
#ifdef MPU_DUAL
        bool ok=mdual::readXYZ(calIO,i,f[i].xyz);
#else
        bool ok=read(i,0x12,f[i].xyz,6);
#endif
        int64_t end=esp_timer_get_time();
#ifdef BMI_CAL_FAST
        // Preemption can stretch the wall-clock interval around a successful
        // transaction. Reacquire XYZ and timestamp only that fresh transfer.
        // An actual failed transaction still invalidates the acquisition.
        if(ok && end-t>1500){
          ++slowReads;
          t=esp_timer_get_time();
#ifdef MPU_DUAL
          ok=mdual::readXYZ(calIO,i,f[i].xyz);
#else
          ok=read(i,0x12,f[i].xyz,6);
#endif
          end=esp_timer_get_time();
        }
        if(!ok)++failedReads;
#endif
        f[i].us=(t+end)/2;
        if(!ok||end-t>1500){mask&=~(1u<<i);err++;}
      }
#ifdef BMI_CAL_FAST
      NormFrame row=norms(f);
#ifdef BMI_CAL_AIR
      bmi25::measure(f,mask);
#endif
#endif
      portENTER_CRITICAL(&mux);
      errors=err;present=mask;
      if(mask==15){
#ifdef BMI_CAL_FAST
        normRing[normHead]=row;
        normHead=(normHead+1)%160;
        if(normCount<160)normCount++;
        if(sub==0){
#endif
        memcpy(ring[head],f,sizeof f);
        head=(head+1)%N;
        if(count<N)count++;
#ifdef BMI_CAL_FAST
        }
#endif
      }else count=0;
      portEXIT_CRITICAL(&mux);
#ifndef MPU_DUAL
      // Bosch temperature only. MPU boards report null on this channel.
      int64_t now=esp_timer_get_time();
      if(mask==15 && now>=nextTemp && now-due<10000){
        int16_t tr[4];
        unsigned failed=0;
        for(unsigned i=0;i<4;i++){
          uint8_t b[2];
          tr[i]=-32768;
          if(esp_timer_get_time()-due<35000 && read(i,0x20,b,2))
            tr[i]=int16_t(uint16_t(b[0])|(uint16_t(b[1])<<8));
          if(tr[i]==-32768) failed++;
        }
        portENTER_CRITICAL(&mux);
        memcpy(tempRaw,tr,sizeof tr);
        tempErrors+=failed;
        portEXIT_CRITICAL(&mux);
        nextTemp=now+2000000;
      }
#endif
#ifdef BMI_CAL_FAST
      due+=7812+(sub&1);
      sub=(sub+1)%8;
#else
      due+=62500;
#endif
      int64_t wait=due-esp_timer_get_time();
      if(wait<0)due=esp_timer_get_time();
      delay(wait>1000?wait/1000:1);
    }
  }
}
static void begin(){
#ifdef BMI_CAL_AIR
  bmi25::initThresholdRadio();
#endif
  Wire.begin(SDA1_PIN,SCL1_PIN,400000);
  Wire1.begin(SDA2_PIN,SCL2_PIN,400000);
  Wire.setTimeOut(20);Wire1.setTimeOut(20);
  xTaskCreatePinnedToCore(run,"bmiCal",4096,nullptr,3,nullptr,1);
}
static void tel(Out& o){
#ifdef BMI_BUS_DIAG
  int snapshot[4][9];
  portENTER_CRITICAL(&mux);
  memcpy(snapshot,diag,sizeof diag);
  portEXIT_CRITICAL(&mux);
  add(o,",\"s\":[],\"bus\":[");
  for(int i=0;i<4;i++){
    auto r=snapshot[i];
    add(o,"%s[%d,%d,%d,%d,%d,%d,%d,%d,%d]",i?",":"",r[0],r[1],r[2],r[3],r[4],r[5],r[6],r[7],r[8]);
  }
  add(o,"]");
  return;
#endif
#ifdef BMI_CAL_AIR
  if(bmi25::paused()){add(o,",\"s\":[],\"cool\":1");return;}
#endif
  static Frame copy[N][4];
  portENTER_CRITICAL(&mux);
  int16_t tr[4];
  memcpy(tr,tempRaw,sizeof tr);
  auto diagNow=latestProbe;
  unsigned n=count,m=present,e=errors,te=tempErrors;
  for(unsigned k=0;k<n;k++)memcpy(copy[k],ring[(head+N-n+k)%N],sizeof copy[k]);
  portEXIT_CRITICAL(&mux);
  int64_t base=n?copy[0][0].us:0, offset=0;
  uint32_t group=vl::calClock(offset);
  add(o,",\"s\":[],\"bc\":[%u,%u,%lld,%u,%lld,\"",m,e,(long long)base,group,(long long)offset);
  static const char hex[]="0123456789abcdef";
  for(unsigned k=0;k<n;k++)for(auto& f:copy[k]){
#ifdef BMI_CAL_AIR
    // Only the legacy 16 Hz feedback copy uses 4096/g. Never rescale capture.
    for(unsigned j=0;j<6;j+=2){
      int x=int16_t(f.xyz[j]|uint16_t(f.xyz[j+1])<<8);
      uint16_t v=uint16_t((x+(x>=0?2:-2))/4);
      f.xyz[j]=v; f.xyz[j+1]=v>>8;
    }
#endif
    int64_t dt=(f.us-base+16)/32;
    if(dt<0||dt>65535||o.n+20>=int(sizeof o.b)){o.over=true;return;}
    for(unsigned j=0;j<8;j++){
      uint8_t v=j<2?uint8_t(dt>>(8*j)):f.xyz[j-2];
      o.b[o.n++]=hex[v>>4];o.b[o.n++]=hex[v&15];
    }
  }
  add(o,"\"],\"bt\":[");
  for(int i=0;i<4;i++){
    if(m!=15 || tr[i]==-32768)add(o,"%snull",i?",":"");
    else add(o,"%s%d",i?",":"",int(tr[i]));
  }
  add(o,"],\"bte\":%u",te);
#ifdef BMI_CAL_FAST
  add(o,",\"bqr\":[%u,%u]",slowReads,failedReads);
#endif
  if(m!=15){
    add(o,",\"buscheck\":[%d,%d",diagNow.line[0],diagNow.line[1]);
    for(int i=0;i<4;i++)
      add(o,",[%d,%d,%d,%d]",diagNow.stage[i],diagNow.id[0][i],diagNow.id[1][i],diagNow.state[i]);
    add(o,"]");
  }
}
}
