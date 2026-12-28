#pragma once
struct TwoWire {
  void beginTransmission(int) {abort();}
  void write(int) {abort();}
  int endTransmission(bool) {abort();}
  int requestFrom(int,int) {abort();}
  int read() {abort();}
};
