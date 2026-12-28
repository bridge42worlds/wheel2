#pragma once
// Dedicated stationary receiver. Hardware order A68, B68, A69, B69.
// Acquisition never waits for Wi-Fi. Each frame carries its own validity mask.
namespace staticFour {
struct Frame {
  int64_t at[4],offset;
  uint32_t seq,group;
  uint8_t xyz[4][6],mask;
};
static QueueHandle_t queue;
static uint32_t boot,overruns;
static constexpr unsigned page=16;
static Frame flight[page];
static unsigned n;
static uint32_t sent;
static void run(void*){
  int64_t due=esp_timer_get_time(),probe[4]={};
  unsigned healthy=0;
  uint32_t seq=0;
  for(;;){
    Frame f{};
    f.seq=seq++;
    for(int i=0;i<4;i++){
      unsigned bit=1u<<i;
      if(!(healthy&bit) && esp_timer_get_time()>=probe[i]){
        if(!bcal::configure(i))healthy|=bit;
        probe[i]=esp_timer_get_time()+2000000;
      }
      int64_t t=esp_timer_get_time();
      if(healthy&bit){
        if(bcal::read(i,0x12,f.xyz[i],6))f.mask|=bit;
        else {healthy&=~bit;probe[i]=t+2000000;}
      }
      f.at[i]=(t+esp_timer_get_time())/2;
    }
    f.group=vl::calClock(f.offset);
    if(!f.group)f.offset=0;
    if(xQueueSend(queue,&f,0)!=pdTRUE)__atomic_add_fetch(&overruns,1,__ATOMIC_RELAXED);
    due+=7812+(seq&1);
    int64_t wait=due-esp_timer_get_time();
    if(wait<0)due=esp_timer_get_time();
    delay(wait>1000?wait/1000:1);
  }
}
static void begin(){
  boot=esp_random();
  Wire.begin(5,6,400000);
  Wire1.begin(7,8,400000);
  Wire.setTimeOut(10);Wire1.setTimeOut(10);
  queue=xQueueCreate(512,sizeof(Frame));
  if(queue)xTaskCreatePinnedToCore(run,"static4",4096,nullptr,3,nullptr,1);
}
}
bool staticAck(const char* line){
  if(strncmp(line,"S4ACK ",6))return false;
  uint32_t id,session,first;
  using namespace staticFour;
  if(n && sscanf(line+6,"%u %u %u",&id,&session,&first)==3 &&
     id==agent::device_id() && session==boot && first==flight[0].seq)n=0;
  return true;
}
bool staticPage(Out& o,uint32_t now){
  using namespace staticFour;
  if(!queue || (n && now-sent<250))return false;
  if(!n){
    if(uxQueueMessagesWaiting(queue)<page)return false;
    Frame next;
    while(n<page && xQueuePeek(queue,&next,0)==pdTRUE){
      if(n && (next.seq!=flight[n-1].seq+1 || next.group!=flight[0].group ||
               next.offset!=flight[0].offset || next.at[3]-flight[0].at[0]>524280))break;
      if(xQueueReceive(queue,&flight[n],0)!=pdTRUE)break;
      ++n;
    }
  }
  if(!n)return false;
  sent=now;
  auto& first=flight[0];
  add(o,",\"boot\":%u,\"i0\":%u,\"base\":%lld,\"tx\":%lld,\"group\":%u,\"off\":%lld,\"lost\":%u,\"data\":\"",
      boot,first.seq,(long long)first.at[0],(long long)esp_timer_get_time(),first.group,
      (long long)first.offset,__atomic_load_n(&overruns,__ATOMIC_RELAXED));
  static const char hex[]="0123456789abcdef";
  auto byte=[&](uint8_t v){o.b[o.n++]=hex[v>>4];o.b[o.n++]=hex[v&15];};
  if(o.over || o.n+66*n+4>=sizeof o.b)return false;
  for(unsigned k=0;k<n;k++){
    byte(flight[k].mask);
    for(unsigned j=0;j<4;j++){
      unsigned dt=(flight[k].at[j]-first.at[0]+4)/8;
      byte(dt);byte(dt>>8);
      for(uint8_t v:flight[k].xyz[j])byte(v);
    }
  }
  add(o,"\"");return !o.over;
}
