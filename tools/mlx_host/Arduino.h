#pragma once
#include <cstdint>
#include <cstdlib>
#include <initializer_list>
constexpr int D3=4, D10=9, HIGH=1, LOW=0, OUTPUT_OPEN_DRAIN=16, PULLUP=4, pdPASS=1;
using QueueHandle_t = void*;
inline QueueHandle_t xQueueCreate(int,int) {return nullptr;}
inline void vQueueDelete(QueueHandle_t) {}
inline int xTaskCreatePinnedToCore(void(*)(void*),const char*,int,void*,int,void*,int){return 1;}
void xQueueOverwrite(QueueHandle_t,void*);
inline void pinMode(int,int) {}
void digitalWrite(int,int);
int digitalRead(int);
uint32_t micros();
uint32_t millis();
void delay(unsigned);
void delayMicroseconds(unsigned);
