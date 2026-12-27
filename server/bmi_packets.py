"""Decode one wheel's BMI broadcasts without network or monitor dependencies."""
import struct

HEADER = struct.Struct('<4I6H')
MAGIC = 0x31545742
PORT = 39724
START, DATA, READY, AIR = range(1, 5)
CHUNK = 560
NOW_CHUNK = 721
MAX_LOCAL = 3 * CHUNK
MAX_TOTAL = 6 * MAX_LOCAL


class Turn:
    """One revision and radio turn. Only the first valid packet sets the identity."""

    def __init__(self, max_turn=240, chunk=CHUNK):
        if type(chunk) is not int or chunk not in (CHUNK, NOW_CHUNK):
            raise ValueError("Unsupported BWT1 chunk size")
        self.chunk = chunk
        self.max_turn = max_turn
        self.revision = self.turn = None
        self.start = self.last = self.last_new_air = None
        self.fragments = {}
        self.ready = {}
        self.sizes = {}
        self.bad = self.data_conflicts = False
        self.packets = self.bytes = 0

    def add(self, t, message):
        if isinstance(message, memoryview):
            if message.nbytes > HEADER.size + 2 * self.chunk:
                return False
            message = message.tobytes()
        if not isinstance(message, (bytes, bytearray)) or len(message) < HEADER.size:
            return False
        magic, rev, num, checksum, kind, src, part, total, stamp, n = HEADER.unpack_from(message)
        if (magic != MAGIC or not rev or not 1 <= num <= self.max_turn or src >= 6
                or n > self.chunk or len(message) != HEADER.size + 2*n
                or kind not in (START, DATA, READY, AIR)):
            return False
        if self.revision is not None and (rev != self.revision or num != self.turn):
            return False
        if kind == START:
            if src != 5 or part or total or n or stamp > 16:
                return False
            candidate = t - stamp/1000
            self.start = candidate if self.start is None else min(self.start, candidate)
        elif kind == READY:
            if part or n or total > 18*self.chunk:
                return False
            if self.ready.setdefault(src, (total, checksum)) != (total, checksum):
                self.bad = True
        else:
            # An empty table has exactly one explicit fragment, with no words.
            if total == 0:
                if part or n:
                    return False
            elif (total > (3 if kind == DATA else 18)*self.chunk
                  or not n or n != min(self.chunk, total - part*self.chunk)):
                return False
            # A DATA retry may carry a new checksum once the wheel is assembled.
            ident = (total, checksum if kind == AIR else None)
            fragment = (kind, src, part)
            block = bytes(message[HEADER.size:])
            if kind == AIR:
                if fragment not in self.fragments:
                    self.last_new_air = t
                self.last = t
            previous_size = self.sizes.setdefault((kind, src), ident)
            previous_block = self.fragments.setdefault(fragment, block)
            if previous_size != ident or previous_block != block:
                self.bad = True
                if kind == DATA:
                    self.data_conflicts = True
        self.revision, self.turn = rev, num
        self.packets += 1
        self.bytes += len(message)
        return True

    def table(self, kind, src):
        """Return ordered uint16 words as bytes, b'' for a reported zero, None if incomplete."""
        ident = self.sizes.get((kind, src))
        if ident is None:
            return None
        n = ident[0]
        count = max(1, (n + self.chunk - 1) // self.chunk)
        try:
            values = b''.join(self.fragments[kind, src, i] for i in range(count))
        except KeyError:
            return None
        return values if len(values) == 2*n else None

    def report(self, next_start=None):
        local = [self.table(DATA, i) for i in range(6)]
        copies = [self.table(AIR, i) for i in range(6)]
        data = sum(block is not None for block in local)
        air = sum(block is not None for block in copies)
        match = air == 6 and len(set(copies)) == 1
        checked = False
        if match and data == 6 and b''.join(local) == copies[0]:
            h = 2166136261
            for block in local:
                h = ((h ^ (len(block)//2)) * 16777619) & 0xffffffff
                for (v,) in struct.iter_unpack('<H', block):
                    h = ((h ^ v) * 16777619) & 0xffffffff
            ident = (len(copies[0])//2, h)
            checked = all(self.ready.get(i) == ident == self.sizes.get((AIR, i)) for i in range(6))
        # A duplicate can reach this observer after the next START, even if every
        # fragment of all six copies had arrived before it.
        complete = self.last_new_air if match and not self.bad and self.start is not None else None
        return dict(
            packets=self.packets, bytes=self.bytes, data=data, ready=len(self.ready), air=air,
            matching=match, conflicts=self.bad, data_conflicts=self.data_conflicts,
            verified=checked and not self.bad and self.start is not None,
            numbers=len(copies[0])//2 if match else None,
            air_complete_ms=round(1000*(complete-self.start), 2) if complete is not None else None,
            air_complete_before_next=complete < next_start
                if complete is not None and next_start is not None else None,
            last_ms=round(1000*(self.last-self.start), 2)
                if self.last is not None and self.start is not None else None,
            before_next=self.last < next_start if match and next_start is not None else None)
