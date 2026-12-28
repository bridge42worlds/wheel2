#ifdef BMI_MOTOR_BRIDGE
#include "wheel_bridge.h"
#include "bmi_clock_witness.h"
#include <esp_random.h>
#include <esp_timer.h>
#include "wheel_bridge_wire.h"
#include "group.h"
#include <esp_heap_caps.h>
#include <freertos/queue.h>
#include <lwip/sockets.h>

// A passive receiver for motor controller 10. The task never issues a motor
// command, calls the group transmitter or waits on the motor control task.
namespace wheelBridge {
struct Received {
  uint32_t generation;
  unsigned lane;
  bwt::Key key;
  uint16_t len;
  uint8_t data[bwt::frameLimit];
};
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static bwt::Lease lanes[2];
static uint32_t forwarded, dropped;
static bool capable;
static QueueHandle_t inbox;
static bwt::Sent* sent;

static bd::Witness witness;
static bd::DieReading die;
static uint32_t boot;
static bool listening;
static int64_t lastRx;
static void beginRelay();

void clockBegin(bool motor) {
  boot = esp_random();
  listening = group::wheelReceiverBegin();
  if (motor && listening) beginRelay(); // only #10 allocates the table relay
}

void clockReceive(const uint8_t* src, const uint8_t* data, int len, uint32_t local) {
  if (len != int(sizeof(bd::Beacon)+4)) return;
  bd::Beacon b;
  memcpy(&b, data+4, sizeof b);
  if (b.slot != bd::leader) return;
  portENTER_CRITICAL(&mux);
  if (witness.receive(src, b, local, die)) lastRx = esp_timer_get_time();
  portEXIT_CRITICAL(&mux);
}

void clockTemperature(float temp, uint32_t at) {
  bool valid = isfinite(temp) && temp>=-60 && temp<=150;
  bd::DieReading t{at,valid?int(lroundf(temp*10)):0,valid};
  portENTER_CRITICAL(&mux);
  die = t;
  portEXIT_CRITICAL(&mux);
}

void clockTelemetry(Out& out) {
  if (out.over || sizeof out.b <= unsigned(out.n)+24) return;
  add(out,",\"rcap\":%u",unsigned(listening));
  bd::Witness copy;
  portENTER_CRITICAL(&mux);
  const int64_t at = lastRx;
  copy = witness;
  portEXIT_CRITICAL(&mux);
  if (!at || esp_timer_get_time()-at > 5000000) return;
  out.n += copy.format(out.b+out.n,sizeof out.b-out.n-1,boot);
}

bool command(const char* line, uint32_t server) {
  bwt::Session next;
  const bool second=!strncmp(line,"BWM2 ",5);
  char normalized[160];
  if(second){
    if(strlen(line)>=sizeof normalized)return false;
    strcpy(normalized,line); normalized[3]='1'; line=normalized;
  }
  auto& lease=lanes[second];
  if (!bwt::parse(line, next) || (next.rev && (!capable || !server))) return false;
  const uint32_t now = millis();
  portENTER_CRITICAL(&mux);
  const uint32_t old = lease.generation;
  const bool ok = lease.apply(next, server, now);
  if (next.rev && old != lease.generation) forwarded = dropped = 0;
  portEXIT_CRITICAL(&mux);
  return ok;
}

void receive(const uint8_t* src, const uint8_t* data, int len) {
  if (!capable) return;
  // Sole producer is the ESP-NOW callback. Ignore re-emissions and repairs
  // carrying only control information before copying the payload.
  const unsigned kind = bwt::word(data+16); // group::on_recv already checked the header
  if (kind != 1 && kind != 2) return;
  static Received msg;
  bwt::Session filter;
  const uint32_t now = millis();
  portENTER_CRITICAL(&mux);
  msg.lane = lanes[1].active(now) && lanes[1].session.rev==bwt::dword(data+4);
  auto& lease=lanes[msg.lane];
  const bool enabled = lease.active(now);
  if (enabled) {
    filter = lease.session;
    msg.generation = lease.generation;
  }
  portEXIT_CRITICAL(&mux);
  if (!enabled || !bwt::localFrame(filter, src, data, len, msg.key)) return;
  msg.len = uint16_t(len);
  memcpy(msg.data, data, len);
  if (xQueueSend(inbox, &msg, 0) != pdTRUE) {
    portENTER_CRITICAL(&mux);
    if (msg.generation == lease.generation) ++dropped;
    portEXIT_CRITICAL(&mux);
  }
}

static void forward(void*) {
  uint32_t previous[2] = {};
  int fd = -1;
  Received msg;
  for (;;) {
    bool have = xQueueReceive(inbox, &msg, pdMS_TO_TICKS(1000)) == pdTRUE;
    const uint32_t now = millis();
    portENTER_CRITICAL(&mux);
    auto& lease=lanes[have ? msg.lane : 0];
    bool enabled = lease.active(now);
    bool current = have && enabled && msg.generation == lease.generation;
    const uint32_t ip = lease.host;
    portEXIT_CRITICAL(&mux);
    if (!enabled && fd >= 0) { close(fd); fd = -1; }
    if (!current) continue;
    auto& record=sent[msg.lane];
    if (previous[msg.lane] != msg.generation) {
      previous[msg.lane] = msg.generation;
      memset(&record, 0, sizeof record);
    }
    if (record.seen(msg.key)) continue;
    // Arduino WiFiUDP splits at 1460 B. Preserve the entire 1470-byte datagram.
    if (fd < 0) fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    sockaddr_in dst{};
    dst.sin_family = AF_INET;
    dst.sin_port = htons(39724+msg.lane);
    dst.sin_addr.s_addr = ip;
    const bool ok = fd >= 0 && sendto(fd, msg.data, msg.len, MSG_DONTWAIT,
                                    (sockaddr*)&dst, sizeof dst) == msg.len;
    if (ok) record.mark(msg.key);  // failed send may recover on a repeated DATA packet
    portENTER_CRITICAL(&mux);
    if (msg.generation == lease.generation) {
      if (ok) ++forwarded;
      else ++dropped;
    }
    portEXIT_CRITICAL(&mux);
  }
}

static void beginRelay() {
  sent = (bwt::Sent*)heap_caps_calloc(2, sizeof(bwt::Sent), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!sent) return;
  inbox = xQueueCreate(16, sizeof(Received));
  if (inbox && xTaskCreatePinnedToCore(forward, "bwt-forward", 5120, nullptr, 1,
                                     nullptr, 0) == pdPASS) {
    capable = true;
    return;
  }
  if (inbox) vQueueDelete(inbox);
  heap_caps_free(sent);
  inbox = nullptr;
  sent = nullptr;
}

void telemetry(Out& out) {
  const uint32_t now = millis();
  portENTER_CRITICAL(&mux);
  uint32_t second = lanes[1].active(now) ? lanes[1].session.rev : 0;
  uint32_t rev = lanes[0].active(now) ? lanes[0].session.rev : 0, n = forwarded, errors = dropped;
  portEXIT_CRITICAL(&mux);
  add(out,",\"bwr2\":%u",unsigned(second));
  add(out, ",\"bwm\":%u,\"bwr\":%u,\"bwf\":%u,\"bwd\":%u",
      unsigned(capable), unsigned(rev), unsigned(n), unsigned(errors));
}
}  // namespace wheelBridge
#endif
