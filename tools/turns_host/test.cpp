#include "turns.h"
// Synthetic axis values 2, -3, 3. Check grouping independently of the prime library.
bool prime_small(uint32_t n,PrimeStats& s){ ++s.cand; return n==2||n==3; }
int main(){
 char line[1600],err[128];
 if(!turns::init())return 1;
 while(fgets(line,sizeof line,stdin)){
   GenConfig c,base;
   if(!parse_config(line,base,c,err,sizeof err)){printf("error: %s\n",err); continue;}
   PrimeStats stats{}; volatile bool cancel=false;
   turns::request(c);
   int32_t xyz[3]={8,-12,12};
   for(int i=0;i<=(int(c.rr)+2)*c.ohz;i++){
     int64_t t=1000000+int64_t(i)*1000000/c.ohz;
     turns::sample(c.cid,t,xyz);
     turns::consume(c,stats,cancel);
     if(i && i%c.ohz==0){
       turns::mark(c.cid,t-123);
       turns::consume(c,stats,cancel);
     }
   }
   Out out; turns::telemetry(out,c);puts(out.b);
 }
}
