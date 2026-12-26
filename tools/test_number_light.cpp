#include "../firmware/prime_lab/number_light.h"
#include <cassert>
#include <cstdio>
#include <string>
int main(){
  const char* code[]={"-----",".----","..---","...--","....-",".....","-....","--...","---..","----."};
  for(unsigned id=1;id<=99;id++){
    std::string pattern;
    for(char digit:std::to_string(id)){
      if(!pattern.empty())pattern+="    ";
      for(char symbol:std::string(code[digit-'0'])){
        if(pattern.size() && pattern.back()=='*')pattern+=' ';
        pattern+=symbol=='.'?"*":"***";
      }
    }
    assert(pattern.size()<=40);
    pattern.resize(40,' ');
    for(unsigned i=0;i<40000;i++)
      assert(number_light::on(id,i)==(pattern[(i/500)%40]=='*'));
    if(id>=22 && id<=28)printf("%u |%s|\n",id,pattern.c_str());
  }
}
