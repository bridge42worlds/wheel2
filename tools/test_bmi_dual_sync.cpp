// Deterministic control-plane tests. test_bmi_dual.cpp exercises the real
// queue, moving windows and asymmetric network delays over two longer runs.
#include "../firmware/prime_lab/bmi_dual_sync.h"
#include <cassert>
#include <cstdio>

namespace {
enum Scenario {
  normal, missing, droppedAck, droppedCommit, droppedRelease, late, stale, overflow, silent,
  skipCollecting, noTable, wrongChecksum, wrongLength, droppedAirAck, droppedAirRelease,
  lateAir, lateQueue, missingCopy, changedOnAir
};

uint32_t local(unsigned i, uint32_t t) {
  // A leader clock that rolls over during the handshake, arbitrary peer phases.
  return (i == bd::leader ? 0xfffb0000u : i * 0x412eb157u) + t;
}

void run(Scenario test, unsigned n = 1) {
  bd::Sync node[12];
  unsigned ready[12]{}, counted[12]{}, groups[12]{}, origins[12]{};
  unsigned volleys[12]{}, claimed[12]{};
  const unsigned target = n + 1;
  for (unsigned i = 0; i < 12; ++i)
    node[i].reset(451, i, n, target, local(i, 0));
  bool blocked = false, running = true;
  bd::Beacon old{};
  for (uint32_t t = 0; t < 45000000 && running; t += 1000) {
    for (unsigned i = 0; i < 12; ++i) {
      bd::Sync& s = node[i];
      const uint32_t now = local(i, t);
      if (s.originConfirmed()) {
        if (!origins[i]) origins[i] = s.origin() - local(i, 0);
        assert(s.origin() - local(i, 0) == origins[i]);
      }
      if (s.capture(now)) {
        // Five peers carry an extra turn. Participant 5 sets wheel 1's lower
        // watermark. Both wheels must wait until participant 3 has caught up.
        const uint32_t elapsed = now - s.origin();
        if (elapsed >= 100000) {
          ready[i] = n + (i < 6) + (i < 5);
          if (elapsed >= 800000) ++ready[i];
          if (i == 3 && (elapsed < 200000 || test == missing)) ready[i] = n - 1;
        }
        if (test == overflow && i == 2 && elapsed >= 100000) s.fail(34);
      }
      if (test == late && i == 4 && s.phase == bd::Released &&
          int32_t(s.leaderNow(now) - s.planned) >= 0) {
        s.tick(now + 11000, ready[i]);
      }
      s.tick(now, ready[i]);
      if (s.due(now)) {
        assert(!s.due(now));
        assert(s.confirmedGroup+1 == s.group);
        assert(s.group == ++groups[i]);
        assert(s.first == counted[i]+1);
        assert(s.last == n + (i < 6) + (s.group == 2));
        assert(s.last <= ready[i]);
        assert(s.started == s.planned);
        assert(ready[3] >= n);
        if (s.group == 1) assert(s.capture(s.origin() + 0x80000001u));
        counted[i] = s.last;
        s.complete(now);
        assert(!s.due(now));
      }
      if (s.phase == bd::CollectTables && !(test == noTable && i == 2)) {
        for (unsigned j = 0; j < 12; ++j) assert(groups[j] == s.group);
        // Wheel 2 has a valid all-empty table, distinct from wheel 1.
        unsigned size = (i < 6 ? 42 : 0) + (test == wrongLength && i == 8);
        unsigned crc = (i < 6 ? 100 : 200) + (test == wrongChecksum && i == 3);
        s.tableReady(size,crc,now);
      }
      if (test == lateAir && i == 4 && s.phase == bd::AirReleased &&
          int32_t(s.leaderNow(now)-s.airPlanned)>=0)
        s.tick(now+11000,ready[i]);
      if (s.phase == bd::AirReleased && i == bd::leader) assert(s.mask == bd::everyone);
      if (s.airDue(now)) {
        assert(!s.airDue(now));
        assert(++volleys[i] == s.group && s.group == groups[i]);
        assert(s.leaderNow(now) == s.airPlanned && s.confirmedGroup+1 == s.group);
        claimed[i] = now;
      }
      if (s.phase == bd::AirRunning && now-claimed[i] >= 14000 && !(test == missingCopy && i == 2)) {
        unsigned lag = test == lateQueue && i == 2 ? 12000 : (i%4)*1000;
        s.airComplete(now,claimed[i]+lag);
        assert(!s.airDue(now));
        if (!s.fault) assert(s.airStarted == s.airPlanned+lag);
      }
      if (s.fault && i == bd::leader) running = false;
    }
    if (t % 15000 == 0) {
      bd::Beacon b[12];
      for (unsigned i = 0; i < 12; ++i)
        b[i] = node[i].beacon(local(i, t));
      for (unsigned i = 0; i < bd::leader; ++i) {
        if (test == silent && i == 8) continue;
        const bool blockAck = i == 2 && ((test == droppedAck && b[i].phase == bd::Prepared)
                             || (test == droppedCommit && b[i].phase == bd::Armed));
        blocked |= blockAck;
        // Still heard but not acknowledging this plan. Distinguish a missing
        // vote from a link timeout, including when the slot mask looks full.
        auto ack = b[i];
        if (blockAck) ack.end[0]--;
        if (test == droppedAirAck && i == 2 && ack.phase == bd::AirArmed) {
          ++ack.airPlanned;
          blocked = true;
        }
        if (test == changedOnAir && i == 2 && ack.phase == bd::AirDone)
          ++ack.checksum[0];
        node[bd::leader].receive(ack, local(bd::leader, t));
        const auto& plan = b[bd::leader];
        bool skip = i == 2 && ((test == droppedRelease && plan.phase == bd::Released) ||
                    (test == droppedAirRelease && plan.phase == bd::AirReleased) ||
                    (test == skipCollecting && plan.phase == bd::Collecting && plan.group == 1));
        if (!skip)
          node[i].receive(b[bd::leader], local(i, t));
        if (test == stale) {
          auto other = b[bd::leader];
          ++other.tick;
          ++other.session;
          other.fault = bd::OutOfOrder;
          node[i].receive(other, local(i,t));
          node[i].receive(old, local(i,t));
          node[i].receive(b[bd::leader], local(i,t));
        }
      }
      old = b[bd::leader];
    }
    if (node[bd::leader].finished) {
      bool done = true;
      for (const auto& s : node) done &= s.finished;
      if (done) running = false;
    }
  }
  assert(!running);
  const auto& chief = node[bd::leader];
  switch (test) {
    case normal:
    case stale:
    case skipCollecting:
      for (unsigned i = 0; i < 12; ++i) {
        assert(node[i].finished && node[i].mask == bd::everyone && !node[i].fault);
        assert(origins[i] == origins[bd::leader] && !node[i].accepting());
        assert(groups[i] == 2 && counted[i] == target + (i < 6));
        assert(volleys[i] == 2 && node[i].confirmedGroup == 2);
        assert(node[i].spread == 0 && node[i].airSpread == 3000);
      }
      return;
    case missing: assert(chief.fault == bd::CaptureTimeout); break;
    case droppedAck: assert(blocked && chief.fault == bd::AckTimeout); break;
    case droppedCommit: assert(blocked && chief.fault == bd::CommitTimeout); break;
    case droppedRelease:
      // A last-message partition cannot be made atomic. It must be marked
      // as a failed group; the isolated agent must never compute late.
      assert(chief.fault == bd::CommitTimeout && !groups[2] && !chief.finished);
      return;
    case late: assert(chief.fault == bd::LateStart && !groups[4]); return;
    case overflow: assert(chief.fault == 34); break;
    case silent: assert(chief.fault == bd::JoinTimeout); break;
    case noTable: assert(chief.fault == bd::TableTimeout); break;
    case wrongChecksum:
    case wrongLength: assert(chief.fault == bd::TableMismatch); break;
    case droppedAirAck: assert(blocked && chief.fault == bd::AirCommitTimeout); break;
    case droppedAirRelease:
      assert(chief.fault == bd::AirCommitTimeout && !volleys[2] && !chief.confirmedGroup);
      return;
    case lateAir: assert(chief.fault == bd::AirLate && !volleys[4]); return;
    case lateQueue: assert(chief.fault == bd::AirLate && !chief.confirmedGroup); return;
    case missingCopy: assert(chief.fault == bd::AirTimeout && !chief.confirmedGroup); return;
    case changedOnAir: assert(chief.fault == bd::TableMismatch && !chief.confirmedGroup); return;
  }
  if (test < noTable) for (auto count : counted) assert(!count);
  for (auto count : volleys) assert(!count);
}
} // namespace

int main() {
  bd::Sync bad;
  bad.reset(1, 12, 1, 1, 0);
  assert(bad.fault == bd::BadConfig);
  bad.reset(1, 2, 10, 9, 0);
  assert(bad.fault == bd::BadConfig);
  bad.reset(1, 2, 1, 1, 0);
  bad.tick(1, 2);
  bad.tick(2, 1);
  assert(bad.fault == bd::LostTurn);
  run(normal);
  run(normal, 10);
  run(stale, 10);
  run(missing);
  run(droppedAck);
  run(droppedCommit);
  run(droppedRelease);
  run(late);
  run(overflow);
  run(silent);
  run(skipCollecting,10);
  run(noTable);
  run(wrongChecksum);
  run(wrongLength);
  run(droppedAirAck);
  run(droppedAirRelease);
  run(lateAir);
  run(lateQueue);
  run(missingCopy);
  run(changedOnAir);
  std::puts("dual sync: 12 peers, two deadlines, per-wheel consensus, replay and faults OK");
}
