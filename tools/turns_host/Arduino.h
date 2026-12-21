#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#define portMUX_TYPE int
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(m)
#define portEXIT_CRITICAL(m)
#define pdTRUE 1
#define pdMS_TO_TICKS(t) t
#define vTaskDelay(t)
inline size_t strlcpy(char *d,const char *s,size_t n) { return snprintf(d,n,"%s",s); }
struct Queue { unsigned char bytes[256*32]; size_t width,head,n; };
using QueueHandle_t=Queue*;
inline Queue *xQueueCreate(int,size_t w) { static Queue q; q.width=w;return &q; }
inline bool xQueueSend(Queue* q,const void* x,int) {
 if(q->n>=256)return false;
 memcpy(q->bytes+((q->head+q->n++)%256)*q->width,x,q->width);return true;
}
inline bool xQueueReceive(Queue* q,void* x,int) {
 if(!q->n)return false;
 memcpy(x,q->bytes+(q->head++%256)*q->width,q->width);--q->n;return true;
}
