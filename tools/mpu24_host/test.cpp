#include "../../firmware/mpu24/mpu24.ino"
int main(int argc,char **argv) {
  if(argc<2)return 1;
  Serial.cmd=argv[1];
  if(argc>2) {
    if(!strcmp(argv[2],"missing")) missing=3;
    else stall=200;
  }
  setup();
  do {
    loop();
    if(active && stall && micros()-started>10000){delay(stall);stall=0;}
  } while(active || Serial.available());
}
