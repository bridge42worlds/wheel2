"""Generate a radio-free bench sketch using the same C++ routines. Does not flash."""
from pathlib import Path
from shutil import copyfile

root=Path(__file__).resolve().parents[1]
lab=root/'firmware/prime_lab'
out=root/'build/test_batch19'
out.mkdir(exist_ok=True)
for name in ('config.h','primes.cpp','primes.h'):
    copyfile(lab/name,out/name)

def part(path,a,b):
    s=(lab/path).read_text(encoding="utf8")
    i=s.index(a)
    return s[i:s.index(b,i)]

code="""#include <Arduino.h>
#include "primes.h"
#define WHEEL_BATCH_HZ 500
namespace p3 {
constexpr int MAXREC=384;
constexpr float W_MIN=3;
static bool s_center=true,s_on=true;
static int s_batch_cid=1;
static float s_cb[2][3]={};
struct Sens { float lsb=2048,mbuf[MAXREC]; };
"""
code+=part('p3_windows.h','struct Window {','struct Find {')
code+=part('p3_windows.cpp','bool fit_top(', '\n}\n')+'\n}\n'
code+=part('p3_windows.cpp','static bool crop(', '\n#endif')
code+='\n}\nnamespace vl {\nstatic portMUX_TYPE s_mux=portMUX_INITIALIZER_UNLOCKED;\n'
code+=part('volley.h','struct BatchSlot {','bool await_batch(')
code+=part('volley.cpp','static constexpr int MAX_BATCH','static E1 s_own')
code+=part('volley.cpp','static BatchSlot s_batch','\n#endif')
code+='\n}\n'
code+=part('../libraries/agent_sensors/src/icm42688.cpp','static bool decode_hires','bool Icm42688::fifo_batch')
code+="""
static p3::Window window;
static p3::Sens sensor;
static bool run_tests() {
  uint8_t bytes[20]={0x78};
  int32_t values[6];
  bytes[1]=0xff; bytes[2]=0xff; bytes[17]=0xc2;
  if(!decode_hires(bytes,values)||values[0]!=-4||values[3]!=2) return false;
  bytes[0]=0x80;
  if(decode_hires(bytes,values)) return false;
  bytes[0]=0x78; bytes[1]=0x80; bytes[2]=0; bytes[17]=0;
  if(decode_hires(bytes,values)) return false;
  volatile bool cancel=false;
  vl::BatchSlot slot{};
  if(vl::await_batch(1,window,cancel,slot)) return false;
  for(int i=1;i<=100;++i) {
    auto& w=window;
    w.seq=i; w.n=56; w.hr=1; w.batch_cid=1;
    w.w=2*PI/.82; w.t_enter_us=esp_timer_get_time()-120000;
    float peak=23.0f+(i%9)*.5f;
    for(int j=0;j<w.n;++j){
      w.h20[j][0]=4*lroundf((j-peak)*.002f*w.w*8192);
      w.h20[j][1]=4*int(i+j);
      w.h20[j][2]=4*int(i-j);
    }
    if(!p3::crop(sensor,w)||w.n<24||w.n>25||abs(w.top_pos-500)>30) return false;
    int64_t now=esp_timer_get_time();
    vl::s_batch={1,(uint32_t)i,now+4000,now,0,now-200000};
    if(!vl::await_batch(1,w,cancel,slot)) return false;
    int64_t t=esp_timer_get_time();
    PrimeStats st{};
    for(int j=0;j<w.n;++j)for(int k=0;k<3;++k)
      prime_small((w.h20[j][k]>>2)&262143,st);
    int64_t end=esp_timer_get_time();
    vl::commit_batch(slot,w,t,end,st.primes,st.cand);
    if(st.cand!=3*w.n||vl::s_ready_seq!=i||vl::await_batch(1,w,cancel,slot)) return false;
    Serial.printf("R %d %d %d %lld %lld %u\\n",i,w.n,w.top_pos,t-slot.start,end-t,(unsigned)st.primes);
  }
  int64_t now=esp_timer_get_time();
  vl::s_batch={1,101,now+5000,now-2000000,0,now-300000};
  if(vl::await_batch(1,window,cancel,slot))return false;
  cancel=true;
  vl::s_batch.marker=now;
  if(vl::await_batch(1,window,cancel,slot))return false;
  return true;
}
"""
(out/'tested.h').write_text(code,encoding='utf8')
(out/'test_batch19.ino').write_text("""#include "tested.h"
void setup(){Serial.begin(115200); primes_init();}
void loop(){
 if(Serial.read()=='B'){
   Serial.println(run_tests()?"PASS":"FAIL");
   Serial.println("END");
 }
 delay(5);
}
""",encoding='utf8')
