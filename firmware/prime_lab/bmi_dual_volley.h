#pragma once
#include "bmi_defer.h"
#include "bmi_dual_sync.h"
#include "bmi_dual_table.h"

namespace bd {
// The firmware and the host replay execute the same transitions. A queued
// packet alone never advances the distributed barrier.
struct Volley {
  Table table;
  uint32_t group = 0;

  void prepare(Sync& sync, uint32_t session, uint8_t slot, const Result& data, uint32_t now) {
    if (sync.fault) return;
    if (sync.phase != Completed || data.first != sync.first || data.last != sync.last) {
      sync.fail(37);
      return;
    }
    group = sync.group;
    table.begin(session, group, slot, data.first, data.last, data.values, data.n, now);
    if (table.fault) sync.fail(table.fault);
  }

  void receive(Sync& sync, const TableFrame& frame, unsigned len, uint32_t at) {
    if (!group || group != sync.group || sync.fault || sync.finished) return;
    // A faster peer may have seen the phase transition one beacon earlier.
    table.receive(frame, len, at);
    if (table.fault) sync.fail(table.fault);
  }

  void poll(Sync& sync, uint32_t now) {
    if (!group || group != sync.group || sync.fault || sync.finished) return;
    if (table.fault) return sync.fail(table.fault);
    if (sync.phase == CollectTables && table.assembled())
      sync.tableReady(table.total, table.checksum, now);
    if (sync.airDue(now)) table.startAir(now);
    if (sync.phase == AirRunning && table.aired())
      sync.airComplete(now, table.firstAir);
  }

  unsigned next(Sync& sync, TableFrame& frame, uint32_t now) {
    if (sync.fault || sync.finished || !group || group != sync.group) return 0;
    // Continue to serve missing fragments until the slowest receiver finishes.
    switch (sync.phase) {
      case CollectTables: case TableReady:
      case AirArmed: case AirReleased:
      case AirRunning: case AirDone:
        return table.next(frame, now);
      default: return 0;
    }
  }
  void sent(bool ok, uint32_t now) { table.sent(ok, now); }
};
} // namespace bd
