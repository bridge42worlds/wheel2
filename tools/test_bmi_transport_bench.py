"""Offline checks of the stationary rim CLI. No sockets, monitor or clock delays."""
import io
import socket
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import bmi_transport_bench as bench


def bits(end, misses):
    value = 0
    for k in range(max(0, end-256), end):
        if k+1 not in misses:
            value |= 1 << (k % 256)
    return ''.join(f'{value >> shift & 0xffffffff:08x}' for shift in range(0, 256, 32))


class Transport(unittest.TestCase):
    def run_mock(self, mode, direction, ends, corrupt=False):
        turns = ends[-1]
        slots = bench.sim.slot_maps(direction)
        progress = iter([0, *ends])

        def targets():
            end = next(progress)
            rev = 1700000000 if end else 0
            boards = {}
            for k, (i, code) in enumerate(slots):
                # Two different boards lose the same bit position one ring apart.
                lost = {1} if k == 0 else {257} if k == 1 else set()
                missed = lost | ({513} if k == 2 else set())
                failed = sum(t <= end for t in lost)
                heard = end-sum(t <= end for t in missed) if mode.endswith('1') else 0
                air = dict(rev=rev, rounds=end, sent=end-failed, failed=failed,
                           heard_all=heard, errors=0, peak_ms=250)
                b = dict(rev=rev, radio=mode, radio_v=1, now_v=2, now_fail=3, now_drop=4,
                         fault=0, target=turns+1, armed=end+1, ok=[end+1]*4, map=int(code),
                         air=air, sent_bits=bits(end, lost),
                         heard_bits=bits(end, missed) if mode.endswith('1') else '0'*64)
                if corrupt and k == 0 and end == turns:
                    b['sent_bits'] = bits(end, {2})
                boards[i] = dict(fw='bmi-sim12', rbt=[1, 0, 0], ip=f'fake-{i}',
                                 p3=dict(t=1700000000, bw=b),
                                 values=dict(ms=1000+end, heap=58000, temp=51))
            return boards

        with patch('urllib.request.urlopen', side_effect=AssertionError('HTTP disabled')), \
             patch.object(socket, 'socket') as factory, patch.object(bench, 'time') as clock, \
             patch.object(bench.sim, 'check_targets', side_effect=targets), \
             redirect_stderr(io.StringIO()):
            self.tx = factory.return_value.__enter__.return_value
            clock.time.return_value = 1700000000
            clock.monotonic.return_value = 0
            result = bench.run(mode, direction, turns)
        self.assertFalse(self.tx.bind.called)
        self.assertEqual(self.tx.sendto.call_count, 18)
        for j, call in enumerate(self.tx.sendto.call_args_list):
            i, code = slots[j % 6]
            cmd = f'BWS2 {i} 1700000000 {j%6} 8000 {turns} 30 {code} {mode}'
            self.assertEqual(call.args, (cmd.encode(), (f'fake-{i}', 5007)))
        return result

    def test_long_run_all_modes(self):
        for mode in ('N1', 'N2', 'U1', 'U2'):
            for direction in bench.sim.DIRECTIONS:
                with self.subTest(mode=mode, direction=direction):
                    r = self.run_mock(mode, direction, [*range(37, 3000, 37), 3000])
                    self.assertEqual(r['windows'], 24*3001)
                    self.assertEqual(r['all_sent'], 2998)
                    self.assertEqual(r['all_heard'], 2997 if mode.endswith('1') else None)

    def test_last_sample_bridges_gap(self):
        # Sample 100 must survive even though the nominal checkpoint is 128.
        r = self.run_mock('N1', 'from_supply', [100, 356, 356, 520])
        self.assertEqual((r['all_sent'], r['all_heard']), (518, 517))

    def test_missing_coverage_aborts_instead_of_counting_success(self):
        with self.assertRaisesRegex(ValueError, 'incomplete rolling telemetry'):
            self.run_mock('N1', 'from_supply', [128, 385])
        self.assertEqual([call.args[0] for call in self.tx.sendto.call_args_list[-6:]],
                         [f'BW1 {i} 0'.encode() for i, _ in bench.sim.slot_maps('from_supply')])

    def test_overlap_flip_with_unchanged_totals(self):
        with self.assertRaisesRegex(ValueError, 'inconsistent overlap'):
            self.run_mock('U1', 'to_supply', [128, 230], corrupt=True)

    def test_invalid_count_cannot_start(self):
        with patch.object(bench.sim, 'check_targets') as check, patch.object(socket, 'socket') as factory:
            for n in (0, 3001):
                self.assertRaises(ValueError, bench.run, 'N2', 'from_supply', n)
            check.assert_not_called()
            factory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
