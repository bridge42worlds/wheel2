"""Offline replay of BMI packets including explicit zero-result tables."""
import struct
import unittest

from bmi_air_watch import AIR, CHUNK, DATA, HEADER, MAGIC, READY, START, Turn


def packet(kind, src=0, values=(), *, part=0, total=None, checksum=0, rev=91, turn=6, stamp=0):
    n = len(values)
    header = HEADER.pack(MAGIC, rev, turn, checksum, kind, src, part,
                         n if total is None else total, stamp, n)
    return header + struct.pack(f'<{n}H', *values)


class Packets(unittest.TestCase):
    def test_esp_now_v2_limits(self):
        turn = Turn(chunk=721)
        for part in (2, 0, 1):
            raw = packet(DATA, values=(part+2,)*721, total=2163, part=part)
            self.assertEqual(len(raw), 1470)
            self.assertFalse(Turn().add(1, raw))
            self.assertTrue(turn.add(1, raw))
            if part != 1:
                self.assertIsNone(turn.table(DATA, 0))
        self.assertEqual(turn.table(DATA, 0), b''.join(struct.pack('<H', k)*721 for k in (2, 3, 4)))
        self.assertFalse(turn.add(1, packet(DATA, values=(7,), total=2164, part=3)))
        self.assertFalse(turn.add(1, packet(AIR, values=(7,)*722)))
        self.assertTrue(turn.add(1, packet(READY, total=12978)))
        self.assertFalse(turn.add(1, packet(READY, total=12979)))
        for i in range(18):
            self.assertTrue(turn.add(1, packet(AIR, values=(7,)*721, total=12978, part=i)))
        self.assertEqual(len(turn.table(AIR, 0)), 25956)
        with self.assertRaises(ValueError):
            Turn(chunk=722)

    def wheel(self, lists, checksum):
        t = Turn()
        self.assertTrue(t.add(1, packet(START, 5)))
        joined = sum(lists, ())
        for src, values in enumerate(lists):
            self.assertTrue(t.add(1.1, packet(DATA, src, values)))
            self.assertTrue(t.add(1.2, packet(READY, src, total=len(joined), checksum=checksum)))
            self.assertTrue(t.add(1.3, packet(AIR, src, joined, checksum=checksum)))
        return t

    def test_empty_wheel(self):
        # Firmware checksum of six zero lengths, including every cell.
        t = self.wheel([()] * 6, 0x7f77879d)
        r = t.report(1.8)
        self.assertTrue(r['verified'])
        self.assertEqual((r['data'], r['air'], r['numbers']), (6, 6, 0))
        self.assertEqual(t.table(DATA, 0), b'')
        self.assertEqual(t.table(AIR, 5), b'')
        self.assertTrue(t.add(2, packet(AIR, 2, checksum=0x7f77879d)))
        late = t.report(1.8)
        self.assertTrue(late['air_complete_before_next'])
        self.assertFalse(late['before_next'])
        self.assertFalse(self.wheel([()] * 6, 2166136261).report()['verified'])

    def test_mixed_zero_and_repeats(self):
        t = self.wheel([(2, 3, 3), (), (), (5,), (7,), ()], 0xb5a4284c)
        self.assertTrue(t.report()['verified'])
        self.assertEqual(t.report()['numbers'], 5)
        self.assertEqual(t.table(DATA, 0), struct.pack('<3H', 2, 3, 3))
        self.assertTrue(t.add(2, packet(DATA, 0, (2, 3, 3), checksum=0xb5a4284c)))
        self.assertTrue(t.report()['verified'])

    def test_missing_is_not_empty(self):
        t = Turn()
        self.assertTrue(t.add(0, packet(DATA, 0)))
        self.assertTrue(t.add(1, packet(DATA, 1, (7,), part=1, total=CHUNK+1)))
        self.assertEqual(t.table(DATA, 0), b'')
        self.assertIsNone(t.table(DATA, 1))
        self.assertIsNone(t.table(DATA, 2))
        self.assertIsNone(t.report()['numbers'])
        self.assertEqual(t.report()['data'], 1)
        first = packet(DATA, 1, (3,) * CHUNK, total=CHUNK+1)
        self.assertTrue(t.add(2, first))
        self.assertTrue(t.add(3, first))
        self.assertEqual(t.table(DATA, 1), b'\x03\x00' * CHUNK + b'\x07\x00')
        self.assertFalse(t.report()['conflicts'])

    def test_conflicts(self):
        for kind in (READY, AIR, DATA):
            with self.subTest(kind=kind):
                t = self.wheel([()] * 6, 0x7f77879d)
                other = packet(DATA, values=(2,)) if kind == DATA else packet(kind, checksum=1)
                self.assertTrue(t.add(2, other))
                r = t.report()
                self.assertTrue(r['conflicts'])
                self.assertEqual(r['data_conflicts'], kind == DATA)
                self.assertFalse(r['verified'])
        t = Turn()
        self.assertTrue(t.add(0, packet(DATA, values=(5,))))
        self.assertTrue(t.add(1, packet(DATA, values=(7,))))
        self.assertTrue(t.report()['data_conflicts'])

    def test_bad_payloads_cannot_claim_a_turn(self):
        t = Turn()
        invalid = [b'', packet(START, 0), packet(START, 5, stamp=17), packet(START, 5, total=1),
                   packet(READY, values=(7,)),
                   packet(READY, total=10081), packet(6), packet(DATA, src=6), packet(DATA, rev=0),
                   packet(DATA, turn=0), packet(DATA, turn=241), packet(DATA, values=(2,))[:-1],
                   packet(DATA) + b'\x00', packet(AIR, values=(3,) * (CHUNK+1)),
                   packet(DATA, values=(3,) * CHUNK, total=1681),
                   packet(AIR, values=(3,) * CHUNK, total=10081)]
        for kind in (DATA, AIR):
            invalid.extend([packet(kind, part=1), packet(kind, values=(3,), total=0),
                            packet(kind, total=4), packet(kind, total=CHUNK, part=1),
                            packet(kind, values=(3,), total=CHUNK+1)])
        for message in invalid:
            self.assertFalse(t.add(0, message))
        self.assertEqual((t.packets, t.revision, t.turn), (0, None, None))
        self.assertTrue(t.add(1, packet(DATA, rev=12, turn=42)))
        self.assertFalse(t.add(2, packet(DATA, rev=13, turn=42)))
        self.assertFalse(t.add(2, packet(DATA, rev=12, turn=43)))
        self.assertEqual((t.packets, t.revision, t.turn), (1, 12, 42))


if __name__ == '__main__':
    unittest.main()
