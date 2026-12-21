// Isolated two-board ESP-NOW benchmark. Never starts a run without a USB command.
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include "table3.h"
using namespace table3;
struct Packet { uint16_t size; int8_t signal; uint8_t bytes[maxFrame]; };
static QueueHandle_t incoming;
static volatile bool busy=false;
static volatile unsigned drops=0,sendErrors=0;
static const uint8_t broadcast[6]={255,255,255,255,255,255};
static Receiver table;
static Header plan;
static Mask confirmed;
static uint8_t output[maxFrame];
static unsigned sent, retries, duplicates, indexNext, maxRx;
static uint32_t started, nextAt, txAt;
static bool running=false, transmitter, waiting, skip, ready=false;
static uint8_t pattern(unsigned i){return (i*13u+i/256u+plan.session)%251;}
static void receive(const esp_now_recv_info_t* info,const uint8_t* raw,int len){
  if(len<int(sizeof(Header)) || len>int(maxFrame))return;
  uint32_t m;memcpy(&m,raw,4);if(m!=magic)return;
  static Packet p;
  p.size=len;p.signal=info->rx_ctrl ? info->rx_ctrl->rssi:0;
  memcpy(p.bytes,raw,len);
  if(xQueueSend(incoming,&p,0)!=pdTRUE)++drops;
}
static void sentCB(const esp_now_send_info_t*,esp_now_send_status_t status){
  if(status!=ESP_NOW_SEND_SUCCESS)++sendErrors;
  busy=false;
}
static void finish(const char* state){
  running=false;
  Serial.printf("%s session=%u parts=%u sent=%u repeated=%u duplicates=%u peak=%u drops=%u sendErrors=%u ms=%u\n",
    state,plan.session,parts(plan),sent,retries,duplicates,maxRx,drops,sendErrors,millis()-started);
}
static void sendFrame(Header h){
  unsigned len=sizeof h;
  memcpy(output,&h,len);
  if(h.kind==PART){
    len=length(h);
    for(unsigned i=sizeof h;i<len;++i)output[i]=pattern(chunk(h)*h.index+i-sizeof h);
    ++sent;if(h.round)++retries;
  } else if(h.kind==REPORT){
    memcpy(output+len,&table.received,sizeof(Mask));len+=sizeof(Mask);
  }
  busy=true;txAt=millis();
  if(esp_now_send(broadcast,output,len)!=ESP_OK){busy=false;++sendErrors;finish("FAIL write");}
}
static void command(){
  String text=Serial.readStringUntil('\n');text.trim();
  if(text=="S"){if(running)finish("STOP");return;}
  if(running||busy||!ready)return;
  char role;unsigned session,frame,mbps;
  if(sscanf(text.c_str(),"%c %u %u %u",&role,&session,&frame,&mbps)!=4 ||
     !session || (role!='R'&&role!='T'&&role!='D') || (frame!=250&&frame!=600&&frame!=1470) ||
     (mbps!=1&&mbps!=6&&mbps!=24)){Serial.println("R/T/D session frame Mbps");return;}
  esp_now_rate_config_t rc{};
  rc.phymode=mbps==1?WIFI_PHY_MODE_11B:WIFI_PHY_MODE_11G;
  rc.rate=mbps==1?WIFI_PHY_RATE_1M_L:mbps==6?WIFI_PHY_RATE_6M:WIFI_PHY_RATE_24M;
  if(esp_now_set_peer_rate_config(broadcast,&rc)!=ESP_OK){Serial.println("FAIL rate");return;}
  plan=Header{magic,session,1,capacity,uint16_t(frame),0,1,1,PART,0};
  table.reset(plan);confirmed=Mask{};
  sent=retries=duplicates=indexNext=maxRx=0;drops=0;sendErrors=0;
  skip=role=='D';transmitter=role!='R';waiting=false;running=true;
  started=nextAt=millis();
  Serial.printf("READY %c session=%u frame=%u Mbps=%u\n",role,session,frame,mbps);
}
static void acceptFrame(const Packet& p){
  Header h;memcpy(&h,p.bytes,sizeof h);
  if(!running||!same(plan,h))return;
  if(transmitter){
    if(h.kind!=REPORT||!waiting||h.round!=plan.round||p.size!=sizeof h+sizeof(Mask))return;
    memcpy(&confirmed,p.bytes+sizeof h,sizeof confirmed);
    unsigned lost=confirmed.missing(parts(plan));
    Serial.printf("round=%u missing=%u\n",plan.round,lost);
    if(!lost){finish("COMPLETE");return;}
    nextAt=millis();
  } else if(h.kind==PART){
    bool duplicate=table.received.has(h.index);
    if(!table.take(h,p.bytes+sizeof h,p.size)){finish("FAIL fragment");return;}
    if(duplicate)++duplicates;
    if(p.size>maxRx)maxRx=p.size;
  } else if(h.kind==ASK && p.size==sizeof h && !busy){
    if(table.ready()){
      for(unsigned i=0;i<capacity;i++)if(table.data[i]!=pattern(i)){finish("FAIL bytes");return;}
      Serial.printf("VERIFIED bytes=%u peak=%u duplicates=%u drops=%u RSSI=%d\n",capacity,maxRx,duplicates,drops,p.signal);
    }
    h.kind=REPORT;sendFrame(h);
  }
}
void setup(){
  Serial.begin(115200);Serial.setTimeout(100);
  incoming=xQueueCreate(6,sizeof(Packet));
  WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(false);WiFi.disconnect();WiFi.setSleep(false);
  esp_now_peer_info_t peer{};memcpy(peer.peer_addr,broadcast,6);peer.channel=6;
  ready=incoming && esp_wifi_set_channel(6,WIFI_SECOND_CHAN_NONE)==ESP_OK &&
    esp_now_init()==ESP_OK && esp_now_add_peer(&peer)==ESP_OK &&
    esp_now_register_recv_cb(receive)==ESP_OK && esp_now_register_send_cb(sentCB)==ESP_OK;
}
void loop(){
  if(Serial.available())command();
  static Packet p;
  if(xQueueReceive(incoming,&p,0)==pdTRUE)acceptFrame(p);
  if(!ready){Serial.println("FAIL radio");delay(1000);return;}
  if(!running){delay(2);return;}
  uint32_t now=millis();
  if(now-started>60000){finish("TIMEOUT");return;}
  if(busy && now-txAt>500){finish("FAIL callback");return;}
  if(!transmitter||busy||int32_t(now-nextAt)<0){delay(1);return;}
  if(waiting){
    if(++plan.round>=5){finish("FAIL unconfirmed");return;}
    indexNext=0;waiting=false;
  }
  while(indexNext<parts(plan)){
    unsigned i=indexNext++;
    if(confirmed.has(i)||(skip&&!plan.round&&i==1))continue;
    Header h=plan;h.index=i;sendFrame(h);nextAt=now+3;return;
  }
  Header h=plan;h.kind=ASK;waiting=true;nextAt=now+150;sendFrame(h);
}
