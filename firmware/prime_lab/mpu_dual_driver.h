#pragma once
// Included in p3::bmi25 for mpu-dual2. The partner owns Wire1 only between
// receiving the job and posting the completion. Tracking/configuration always
// happen outside that interval. The radio and computation never touch I2C.
static_assert(bd::kFrames==mdual::capacity,"FIFO staging and turn storage must agree");

struct MpuIO {
  uint32_t now(){return micros();}
  void waitUntil(uint32_t due){waitFor(due);}
  bool read(unsigned ch,uint8_t reg,uint8_t* data,unsigned len){
    return bmi25::read(ch,reg,data,len);
  }
  bool write(unsigned ch,uint8_t reg,uint8_t value){
    auto& w=bus(ch);
    w.beginTransmission(address(ch));
    w.write(reg);w.write(value);
    return w.endTransmission()==0;
  }
};
struct MpuJob { unsigned first, second; uint32_t a,b,width; };
struct MpuBuffers { mdual::Window windows[4]; };
static MpuBuffers* mpuBuffers;
static QueueHandle_t mpuRequest,mpuDone;
static unsigned onlineMpu;

static bool runPair(const MpuJob& job){
  MpuIO io;
  auto* w=mpuBuffers->windows;
  return mdual::pair(io,job.first,job.second,job.a,job.b,job.width,w[job.first],w[job.second]);
}
static void mpuPartner(void*){
  MpuJob job;
  for(;;){
    if(xQueueReceive(mpuRequest,&job,portMAX_DELAY)!=pdTRUE)continue;
    bool ok=runPair(job);
    xQueueSend(mpuDone,&ok,portMAX_DELAY);
  }
}
static bool beginMpu(){
  void* storage=heap_caps_calloc(1,sizeof(MpuBuffers),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  mpuRequest=xQueueCreate(1,sizeof(MpuJob));
  mpuDone=xQueueCreate(1,sizeof(bool));
  if(!storage||!mpuRequest||!mpuDone)return false;
  mpuBuffers=new(storage) MpuBuffers;
  return xTaskCreatePinnedToCore(mpuPartner,"mpuWire1",4096,nullptr,4,nullptr,0)==pdPASS;
}
static unsigned configureMpu(){
  MpuIO io;
  onlineMpu=0;
  for(unsigned i=0;i<4;i++)
    if(mdual::configure(io,i))onlineMpu|=1u<<i;
  return 15u^onlineMpu;
}
static void stopMpu(){
  MpuIO io;
  for(unsigned i=0;i<4;i++)if(onlineMpu&(1u<<i))io.write(i,0x23,0);
  onlineMpu=0;
}
static bool readMpuGates(const bw::Plan& plan,const bw::Profile& p){
  MpuJob jobs[2]{};
  for(auto& w:mpuBuffers->windows)w.clear();
  if((p.hw[0]&1)==(p.hw[1]&1))return false;
  for(unsigned i=0;i<2;i++){
    unsigned ch=p.hw[i];
    if(ch>=4||p.hw[i+2]!=(ch^2u))return false;
    jobs[ch&1]={ch,p.hw[i+2],plan.entry[i],plan.entry[i+2],plan.width};
  }
  __atomic_store_n(&quietUntil18,plan.entry[3]+plan.width+16000,__ATOMIC_RELEASE);
  if(xQueueSend(mpuRequest,&jobs[1],0)!=pdTRUE)return false;
  bool primary=runPair(jobs[0]),partner=false;
  // Join even on primary failure. Never race a partner still draining Wire1.
  return xQueueReceive(mpuDone,&partner,portMAX_DELAY)==pdTRUE && primary && partner;
}
