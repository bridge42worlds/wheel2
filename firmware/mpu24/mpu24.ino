#include <Wire.h>


// USB bench only. No wheel, radio, or actuator commands.
static bool streamRaw=false;
struct Sensor {
  uint8_t id;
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
    if (!readReg(0x75,&id,1) || (id & 0x7e)!=0x68 || !writeReg(0x6b,0x80)) return false;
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
  void sendXYZ(uint8_t* data,unsigned n) {
    static const char hex[]="0123456789abcdef";
    char line[224];
    int len=snprintf(line,sizeof line,"DATA,%u,%lu,",id,(unsigned long)frames);
    for(unsigned i=0;i<n*6;i++){
      line[len++]=hex[data[i]>>4]; line[len++]=hex[data[i]&15];
    }
    line[len++]='\n';
    Serial.write((const uint8_t*)line,len);
  }
  bool service() {
    uint32_t now=micros();
    gap=max(gap,now-last); last=now;
    uint8_t status,b[96];
    if (!readReg(0x3a,&status,1) || !readReg(0x72,b,2)) return false;
    uint32_t count=b[0]*256u+b[1];
    peak=max(peak,count);
    if ((status&16) || count>=1024) {++overflow; return false;}
    for (unsigned left=count/6; left;) {
      unsigned n=min(left,16u);
      if (!readReg(0x74,b,6*n)) return false;
      if(streamRaw) sendXYZ(b,n);
      for (unsigned j=0;j<6*n;j+=6) {
        for (int k=0;k<3;k++) xyz[k]=int16_t(b[j+2*k]*256+b[j+2*k+1]);
        ++frames;
      }
      left-=n;
    }
    return true;
  }
};
Sensor m[4];
int active=0;
uint32_t started, due, reported;
bool second=false;
void report(const char *state) {

  for(int i=0;i<active;i++) {
    auto &s=m[i]; uint32_t elapsed=s.elapsed();
    Serial.printf("%s,%d,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%d,%d,%d\n",
      state,i+1,(unsigned long)elapsed,(unsigned long)s.frames,(unsigned long)(3*s.frames),
      (unsigned long)s.peak,(unsigned long)s.gap,(unsigned long)s.errors,(unsigned long)s.overflow,
      s.xyz[0],s.xyz[1],s.xyz[2]);
  }
}
void finish(const char *state) {
  // Stop new FIFO writes on both buses first, then drain every complete XYZ frame.
  bool complete=!strcmp(state,"END");
  bool ok=true;
  for(int i=0;i<active;i++) if(!m[i].freeze()){ ++m[i].errors; ok=false; }
  for(int i=0;i<active;i++){
    auto &s=m[i];
    if(complete && (!s.service() || !s.drained() || !s.frames)){
      if(!s.overflow) ++s.errors;
      ok=false;
    }
    if(!s.writeReg(0x6a,0)){++s.errors;ok=false;}
  }
  if(!ok) state="FAIL";
  report(state); active=0; streamRaw=false;
}
void startRun(int n) {
  if(n==4 && !second) {
    second=Wire1.begin(7,8,400000);
    if(!second) {Serial.println("FAIL bus B");return;}
    Wire1.setTimeOut(15);
  }
  bool ok=true;
  for(int i=0;i<n;i++) {
    m[i]=Sensor{};
    m[i].id=i+1; m[i].bus=i<2?&Wire:&Wire1; m[i].addr=0x68+i%2;
    bool present=m[i].configure();
    Serial.printf("M%d %c 0x%02x %s\n",i+1,'A'+i/2,m[i].addr,present?"OK":"FAIL");
    ok &= present;
  }
  if(!ok) {Serial.println("FAIL setup");return;}
  Serial.println("state,id,us,frames,values,peak_bytes,max_poll_us,i2c_errors,overflow,x,y,z");
  started=due=reported=0;
  active=n;
  for(int i=0;i<n;i++) {

    if(!m[i].beginCapture()) {m[i].errors++;finish("FAIL");return;}
  }
}
void setup() {
  Serial.begin(115200);
  if(!Wire.begin(5,6,400000)) {while(true){Serial.println("FAIL bus A");delay(1000);}}
  Wire.setTimeOut(15);
}
void loop() {
  if(Serial.available()) {
    int cmd=Serial.read();
    if(cmd=='?') Serial.println("MPU24-v2");
    else if(!active && cmd=='r') streamRaw=true;
    else if(!active && cmd=='c') streamRaw=false;
    else if(active && cmd=='s') finish("STOP");
    else if(!active && (cmd=='2'||cmd=='4')) startRun(cmd-'0');
  }
  if(!active){delay(5);return;}
  if(!started) started=due=reported=micros();
  uint32_t now=micros();
  if(int32_t(now-due)<0){delay(1);return;}
  due=now+5000;
  for(int i=0;i<active;i++) {
    if(!m[i].service()){
      if(!m[i].overflow) ++m[i].errors;
      finish("FAIL");return;
    }
  }
  if(now-started>=60000000u) finish("END");
  else if(now-reported>=1000000u){reported=now;report("RUN");}
}
