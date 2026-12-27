#pragma once
// Control plane only. One owner drives both coordinated deadlines. The
// capture task publishes cumulative, contiguous counts of closed four-window
// turns. No reliance on identical boot times or on packet delivery order.
#include <stdint.h>
#include "bmi_clock_trace.h"

namespace bd {
constexpr unsigned mpuControlDepth = 128; // burst while the MPU leader computes ten 8 kHz turns
constexpr uint32_t magic = 0x31445342u;
constexpr uint8_t leader = 11;
constexpr uint16_t everyone = 0x0fff;
enum Phase : uint8_t {
  Joining, EpochAck, Collecting, Prepared, Armed, Released, Running, Completed,
  Closing, Ended, Faulted, CollectTables, TableReady, AirArmed, AirReleased,
  AirRunning, AirDone
};
enum Failure : uint8_t {
  BadConfig = 1, JoinTimeout, LinkTimeout, BadClock, EpochTimeout, CaptureTimeout,
  AckTimeout, CommitTimeout, LateStart, CompletionTimeout, OutOfOrder, LostTurn,
  CloseTimeout, StartSpread, TableTimeout, TableMismatch, AirCommitTimeout,
  AirLate, AirTimeout, AirStartSpread
};

// Little-endian ESP32 peers. The leader echoes both timestamps of the most
// recent HELLO from each follower. Only list lengths and checksums travel
// here. The table payload belongs to the separate, wheel-scoped protocol.
struct Beacon {
  uint32_t magic, session, tick, target, ready, epoch, group, end[2], planned;
  uint32_t started, duration, spread, errorUs;
  uint32_t airPlanned, airStarted, airSpread, total[2], checksum[2];
  uint32_t sent[leader], received[leader];
  uint16_t n, mask, heard;
  uint8_t slot, phase, fault, clocked;
  uint8_t reserved[2];
};
static_assert(sizeof(Beacon) == 184, "dual control wire format");

struct Sync {
  RawEcho rawEcho{}; // passive: most recent valid exchange before selecting offset_
  uint32_t first = 0, last = 0, group = 0, confirmedGroup = 0;
  uint32_t epoch = 0, planned = 0, started = 0, duration = 0, spread = 0, errorUs = 0;
  uint32_t airPlanned = 0, airStarted = 0, airSpread = 0;
  uint16_t mask = 0;
  uint8_t phase = Joining, fault = 0;
  bool finished = false;

  void reset(uint32_t session, uint8_t slot, uint16_t n, uint32_t target, uint32_t now) {
    *this = Sync{};
    session_ = session;
    slot_ = slot;
    n_ = n;
    target_ = target;
    since_ = now;
    clocked_ = slot == leader;
    if (!session || slot > leader || (n != 1 && n != 10) || target < n)
      fail(BadConfig);
  }
  void fail(uint8_t code) {
    if (fault) return;
    fault = code ? code : uint8_t(OutOfOrder);
    phase = Faulted;
    finished = false;
  }
  uint32_t leaderNow(uint32_t now) const { return now + offset_; }
  uint32_t origin() const { return localEpoch_; }
  bool originConfirmed() const { return confirmed_; }
  bool accepting() const { return confirmed_ && !fault && !finalCut(); }
  bool capture(uint32_t now) const {
    // Longer runs can outlive the signed half-range of micros(). A snapshot
    // is only possible after acquisition has started, so never re-test the
    // original time boundary once group 1 is known.
    return accepting() && (group != 0 || int32_t(now - localEpoch_) >= 0);
  }
  Beacon beacon(uint32_t now) const {
    Beacon b{};
    b.magic = bd::magic;
    b.session = session_;
    b.slot = slot_;
    b.tick = now;
    b.n = n_;
    b.target = target_;
    b.ready = ready_;
    b.phase = phase;
    b.fault = fault;
    b.clocked = clocked_;
    b.epoch = epoch;
    b.group = group;
    b.end[0] = end_[0];
    b.end[1] = end_[1];
    b.planned = planned;
    b.started = started;
    b.duration = duration;
    b.spread = spread;
    b.errorUs = errorUs;
    b.airPlanned = airPlanned;
    b.airStarted = airStarted;
    b.airSpread = airSpread;
    for (unsigned w = 0; w < 2; ++w) {
      b.total[w] = total_[w];
      b.checksum[w] = checksum_[w];
    }
    b.mask = mask;
    if (slot_ == leader) {
      for (unsigned i = 0; i < leader; ++i) {
        if (peer_[i].seen) b.heard |= 1u << i;
        b.sent[i] = peer_[i].tx;
        b.received[i] = peer_[i].rx;
      }
    }
    return b;
  }
  void receive(const Beacon& b, uint32_t now) {
    if (fault || b.magic != bd::magic || b.session != session_ || b.slot > leader ||
        b.slot == slot_ || (slot_ != leader && b.slot != leader)) return;
    Peer& p = peer_[b.slot];
    if (p.seen && int32_t(b.tick - p.tx) <= 0) return;
    if (b.n != n_ || b.target != target_) return fail(BadConfig);
    if (b.fault) return fail(b.fault);
    if (finished) return;
    if (b.phase > AirDone || b.phase == Faulted || (p.seen && b.ready < p.ready))
      return fail(OutOfOrder);
    p = {b.tick, now, b.ready, b.epoch, b.group, {b.end[0], b.end[1]}, b.planned,
         b.started, b.airPlanned, b.airStarted, b.total[b.slot/6], b.checksum[b.slot/6],
         b.phase, bool(b.clocked), true};
    if (slot_ != leader) {
      updateClock(b, now);
      follow(b, now);
    }
  }
  void tick(uint32_t now, uint32_t ready) {
    if (fault || finished) return;
    if (ready < ready_) return fail(LostTurn);
    ready_ = ready;
    if (phase != Joining) {
      if (slot_ == leader) {
        for (unsigned i = 0; i < leader; ++i)
          if (now - peer_[i].rx > 2000000) return fail(LinkTimeout);
      } else {
        if (now - peer_[leader].rx > 2000000) return fail(LinkTimeout);
        if (!clocked_ || now - sampleAt_ > 1000000) return fail(BadClock);
      }
    }
    if (slot_ == leader) coordinate(now);
    const uint32_t elapsed = now - since_;
    switch (phase) {
      case Joining: if (elapsed > 30000000) fail(JoinTimeout); break;
      case EpochAck:
        if (int32_t(epoch - leaderNow(now)) <= (slot_ == leader ? 300000 : 100000))
          fail(EpochTimeout);
        break;
      case Collecting: if (elapsed > 40000000) fail(CaptureTimeout); break;
      case Prepared: if (elapsed > 2000000) fail(AckTimeout); break;
      case Armed:
        if (int32_t(localStart_ - now) <= (slot_ == leader ? guard : 0))
          fail(CommitTimeout);
        break;
      case Released: if (int32_t(now - localStart_) > maxLate) fail(LateStart); break;
      case Running:
      case Completed: if (elapsed > 3000000) fail(CompletionTimeout); break;
      case CollectTables:
      case TableReady: if (elapsed > transferTimeout) fail(TableTimeout); break;
      case AirArmed:
        if (int32_t(localAir_ - now) <= (slot_ == leader ? guard : 0))
          fail(AirCommitTimeout);
        break;
      case AirReleased: if (int32_t(now - localAir_) > maxLate) fail(AirLate); break;
      case AirRunning:
      case AirDone: if (elapsed > transferTimeout) fail(AirTimeout); break;
      case Closing: if (elapsed > 2000000) fail(CloseTimeout); break;
    }
  }
  // Both the snapshot and its future deadline have been acknowledged 12/12.
  // Claim once, immediately before invoking the actual prime predicate.
  bool due(uint32_t now) {
    const int32_t late = int32_t(now - localStart_);
    if (phase != Released || late < 0) return false;
    if (late > maxLate) { fail(LateStart); return false; }
    started = planned + uint32_t(late);
    advance(Running, now);
    return true;
  }
  void complete(uint32_t now) {
    if (phase != Running) return fail(OutOfOrder);
    duration = now - since_;
    if (duration > 3000000) return fail(CompletionTimeout);
    advance(Completed, now);
  }
  void tableReady(uint32_t total, uint32_t checksum, uint32_t now) {
    if (phase != CollectTables) return fail(OutOfOrder);
    if (now - since_ > transferTimeout) return fail(TableTimeout);
    total_[slot_/6] = total;
    checksum_[slot_/6] = checksum;
    advance(TableReady, now);
  }
  // This claims the common release once. Record the first accepted frame
  // separately because local transport backpressure can delay its enqueue.
  bool airDue(uint32_t now) {
    const int32_t late = int32_t(now - localAir_);
    if (phase != AirReleased || late < 0) return false;
    if (late > maxLate) { fail(AirLate); return false; }
    advance(AirRunning, now);
    return true;
  }
  void airComplete(uint32_t now, uint32_t localFirstAir) {
    if (phase != AirRunning) return fail(OutOfOrder);
    if (now - since_ > transferTimeout) return fail(AirTimeout);
    int32_t delay = int32_t(localFirstAir - localAir_);
    if (delay < 0 || delay > maxLate || localFirstAir - since_ > now - since_)
      return fail(AirLate);
    airStarted = airPlanned + uint32_t(delay);
    advance(AirDone, now);
  }

private:
  struct Peer {
    uint32_t tx, rx, ready, epoch, group, end[2], planned, started;
    uint32_t airPlanned, airStarted, total, checksum;
    uint8_t phase;
    bool clocked, seen;
  } peer_[12]{};
  struct Sample { uint32_t at, offset, rtt; };
  Sample samples_[24]{};
  uint32_t sampleAt_ = 0, lastEcho_ = 0, offset_ = 0;
  unsigned sampleCount_ = 0;
  uint32_t session_ = 0, target_ = 0, since_ = 0, ready_ = 0, end_[2]{};
  uint32_t localEpoch_ = 0, localStart_ = 0, localAir_ = 0;
  uint32_t total_[2]{}, checksum_[2]{};
  uint16_t n_ = 0;
  uint8_t slot_ = 0;
  bool clocked_ = false, confirmed_ = false;
  static constexpr int32_t maxLate = 10000;
  static constexpr int32_t guard = 40000;
  uint32_t lead() const {
#ifdef MPU_DUAL
    // Only the coordinator (slot 11) chooses deadlines. For a single turn
    // reserve 80 ms for the vote and retain the 40 ms final release guard.
    if(n_==1)return 120000u;
#endif
    return 155000u;
  }
  static constexpr uint32_t transferTimeout = 25000000;

  void advance(uint8_t next, uint32_t now) {
    phase = next;
    since_ = now;
    if (slot_ == leader) mask = 1u << leader;
  }
  // Four timestamps remove time waiting for the next beacon at the leader.
  // Pick the smallest recent round trip. Half the RTT accounts for path
  // asymmetry, plus a drift allowance (250 ppm) and timer quantisation.
  void updateClock(const Beacon& b, uint32_t now) {
    const uint32_t sent = b.sent[slot_], received = b.received[slot_];
    if ((b.heard & (1u << slot_)) && (!sampleCount_ || sent != lastEcho_)) {
      const uint32_t rtt = (now - sent) - (b.tick - received);
      if (now - sent <= 500000 && rtt <= 16000) {
        rawEcho = {sent,received,b.tick,now,true};
        lastEcho_ = sent;
        samples_[sampleCount_++ % 24] = {now, received - sent - rtt / 2, rtt};
      }
    }
    unsigned recent = 0;
    uint32_t best = UINT32_MAX;
    for (unsigned i = 0; i < 24 && i < sampleCount_; ++i) {
      const Sample& s = samples_[i];
      const uint32_t age = now - s.at;
      if (age > 1000000) continue;
      ++recent;
      const uint32_t error = (s.rtt + 1) / 2 + age / 4000 + 100;
      if (error < best) {
        best = error;
        offset_ = s.offset;
        sampleAt_ = s.at;
      }
    }
    clocked_ = recent >= 3;
    errorUs = best;
  }
  bool finalCut() const { return end_[0] >= target_ && end_[1] >= target_; }
  bool eligible(uint32_t a, uint32_t b) const {
    if (a <= end_[0] || b <= end_[1]) return false;
    return (a - end_[0] >= n_ && b - end_[1] >= n_) || (a >= target_ && b >= target_);
  }
  void prepare(uint32_t a, uint32_t b, uint32_t now) {
    const unsigned w = slot_ / 6;
    first = end_[w] + 1;
    end_[0] = a;
    end_[1] = b;
    last = end_[w];
    ++group;
    planned = airPlanned = airStarted = 0;
    total_[0] = total_[1] = checksum_[0] = checksum_[1] = 0;
    advance(Prepared, now);
  }
  bool votes(uint8_t expected, uint32_t now) {
    mask = 1u << leader;
    for (unsigned i = 0; i < leader; ++i) {
      const Peer& p = peer_[i];
      if (p.seen && now - p.rx <= 500000 && p.clocked && p.phase == expected &&
          p.epoch == epoch && p.group == group && p.end[0] == end_[0] &&
          p.end[1] == end_[1] && p.planned == planned && p.airPlanned == airPlanned)
        mask |= 1u << i;
    }
    return mask == everyone;
  }
  // The leader belongs to wheel 2. Wheel 1 uses slot 0 as its reference.
  // Zero primes is a legal complete table, so readiness is always a phase.
  bool matchingTables() const {
    for (unsigned i = 0; i < leader; ++i) {
      if (peer_[i].total != total_[i/6] || peer_[i].checksum != checksum_[i/6])
        return false;
    }
    return true;
  }
  bool measureSpread(bool air) {
    uint32_t target = air ? airPlanned : planned;
    int32_t lo = int32_t((air ? airStarted : started) - target), hi = lo;
    for (unsigned i = 0; i < leader; ++i) {
      int32_t delay = int32_t((air ? peer_[i].airStarted : peer_[i].started) - target);
      if (delay < lo) lo = delay;
      if (delay > hi) hi = delay;
    }
    if (lo < 0 || hi > maxLate) return false;
    (air ? airSpread : spread) = uint32_t(hi - lo);
    return true;
  }
  void coordinate(uint32_t now) {
    switch (phase) {
      case Joining:
        if (votes(Joining, now)) {
          epoch = localEpoch_ = now + 650000;
          advance(EpochAck, now);
        }
        break;
      case EpochAck:
        if (votes(EpochAck, now)) {
          if (int32_t(epoch - now) <= 300000) return fail(EpochTimeout);
          confirmed_ = true;
          advance(Collecting, now);
        }
        break;
      case Collecting: {
        if (!capture(now)) break;
        uint32_t common[2] = {UINT32_MAX, ready_};
        for (unsigned i = 0; i < leader; ++i) {
          const Peer& p = peer_[i];
          if (!p.clocked || now - p.rx > 500000) return;
          if (p.ready < common[i/6]) common[i/6] = p.ready;
        }
        if (eligible(common[0], common[1])) prepare(common[0], common[1], now);
        break;
      }
      case Prepared:
        if (votes(Prepared, now)) {
          planned = localStart_ = now + lead();
          advance(Armed, now);
        }
        break;
      case Armed:
        if (votes(Armed, now)) {
          if (int32_t(planned - now) <= guard) return fail(CommitTimeout);
          advance(Released, now);
          mask = everyone;
        }
        break;
      case Completed:
        if (votes(Completed, now)) {
          if (!measureSpread(false)) return fail(StartSpread);
          advance(CollectTables, now);
        }
        break;
      case TableReady:
        if (votes(TableReady, now)) {
          total_[0] = peer_[0].total;
          checksum_[0] = peer_[0].checksum;
          if (!matchingTables()) return fail(TableMismatch);
          airPlanned = localAir_ = now + lead();
          advance(AirArmed, now);
        }
        break;
      case AirArmed:
        if (votes(AirArmed, now)) {
          if (!matchingTables()) return fail(TableMismatch);
          if (int32_t(airPlanned - now) <= guard) return fail(AirCommitTimeout);
          advance(AirReleased, now);
          mask = everyone;
        }
        break;
      case AirDone:
        if (votes(AirDone, now)) {
          if (!matchingTables()) return fail(TableMismatch);
          if (!measureSpread(true)) return fail(AirStartSpread);
          confirmedGroup = group;
          advance(finalCut() ? Closing : Collecting, now);
        }
        break;
      case Closing:
        if (votes(Closing, now)) {
          advance(Ended, now);
          mask = everyone;
          finished = true;
        }
        break;
    }
  }
  void follow(const Beacon& b, uint32_t now) {
    mask = b.mask;
    spread = b.spread;
    airSpread = b.airSpread;
    if (b.phase == Joining) return;
    if (phase == Joining && b.phase == EpochAck && clocked_) {
      epoch = b.epoch;
      advance(EpochAck, now);
    }
    if (b.phase == EpochAck) return;
    if (b.epoch != epoch) return fail(OutOfOrder);
    if (phase == EpochAck && b.phase == Collecting && !b.group) {
      if (int32_t(epoch - leaderNow(now)) <= 100000) return fail(EpochTimeout);
      localEpoch_ = epoch - offset_;
      confirmed_ = true;
      advance(Collecting, now);
    }
    if ((phase == Collecting || phase == AirDone) && b.phase == Prepared &&
        b.group == group + 1 && !finalCut()) {
      if (!eligible(b.end[0], b.end[1]) || b.end[slot_/6] > ready_)
        return fail(LostTurn);
      if (phase == AirDone) confirmedGroup = group;
      prepare(b.end[0], b.end[1], now);
    }
    if (group != b.group || end_[0] != b.end[0] || end_[1] != b.end[1])
      return fail(OutOfOrder);
    if (phase == Prepared && b.phase == Armed) {
      planned = b.planned;
      localStart_ = planned - offset_;
      advance(Armed, now);
    }
    if (planned != b.planned) return fail(OutOfOrder);
    if (phase == Armed && b.phase == Released && b.mask == everyone) {
      if (int32_t(localStart_ - now) <= 0) return fail(CommitTimeout);
      advance(Released, now);
    }
    if (phase == Completed && (b.phase == CollectTables || b.phase == TableReady))
      advance(CollectTables, now);
    if (phase == TableReady && b.phase == AirArmed) {
      airPlanned = b.airPlanned;
      localAir_ = airPlanned - offset_;
      advance(AirArmed, now);
    }
    if (airPlanned != b.airPlanned) return fail(OutOfOrder);
    if (b.phase == AirArmed || b.phase == AirReleased) {
      unsigned w = slot_/6;
      if (b.total[w] != total_[w] || b.checksum[w] != checksum_[w]) return fail(TableMismatch);
    }
    if (phase == AirArmed && b.phase == AirReleased && b.mask == everyone) {
      if (int32_t(localAir_ - now) <= 0) return fail(AirCommitTimeout);
      advance(AirReleased, now);
    }
    if (phase == AirDone && b.phase == (finalCut() ? Closing : Collecting)) {
      confirmedGroup = group;
      advance(b.phase, now);
    }
    if (phase == Closing && b.phase == Ended && b.mask == everyone) {
      advance(Ended, now);
      finished = true;
    }
  }
};
} // namespace bd
