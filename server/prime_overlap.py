"""Descriptive statistics for one run of one six-agent wheel.

Use one Tracker per fixed slot assignment and acquisition mode. Pass complete
turns only. A missing table is not an empty table. The caller decides which
values to include (for example, direct hits alone or hits with neighbours).
"""
from collections import Counter, deque
from itertools import combinations
from statistics import median


SLOTS = 6
HISTORY = 32
WARMUP = 16


def _overlap(pairs):
    """Pool the intersection and size counts before taking the percentage."""
    common = size = 0
    for a, b in pairs:
        common += len(a & b)
        size += len(a) + len(b)
    return 200 * common / size if size else None


class Tracker:
    def __init__(self):
        self._turn = None
        self._previous = None
        self._history = deque(maxlen=HISTORY)
        self._block = []

    def _changes(self, counts):
        """Compare each slot to its previous 16–32 complete turns.

        Flag strictly outside median ± max(6 MAD, 10% of median, 1 hit).
        MAD is the median absolute deviation from the median. The floors
        guard against tiny changes in nearly constant counts. These are
        descriptive flags, not significance tests.
        """
        if len(self._history) < WARMUP:
            return None, None
        low, high = [], []
        for i, sample in enumerate(zip(*self._history)):
            center = median(sample)
            mad = median(abs(x - center) for x in sample)
            limit = max(6 * mad, 0.1 * center, 1)
            if counts[i] < center - limit:
                low.append(i)
            elif counts[i] > center + limit:
                high.append(i)
        return low, high

    def take(self, turn, lists):
        """Process one increasing turn number and six local lists of integers.

        Output counts include repetitions. Shared-value counts and overlaps
        count each value once per slot. All slot indices are zero-based.
        lag_pct compares different slots on adjacent turns only. It is a
        reference for comparison, not an independent sample.
        """
        if type(turn) is not int or (self._turn is not None and turn <= self._turn):
            raise ValueError("turn numbers must be strictly increasing integers")
        if len(lists) != SLOTS or any(
            not isinstance(row, (list, tuple)) or any(type(v) is not int for v in row)
            for row in lists
        ):
            raise ValueError("expected six complete local tables of integers")

        counts = tuple(map(len, lists))
        current = tuple(map(set, lists))
        frequency = Counter(v for row in current for v in row)
        low, high = self._changes(counts)
        lag = None
        if self._turn is not None and turn == self._turn + 1:
            lag = _overlap((a, b) for i, a in enumerate(current)
                           for j, b in enumerate(self._previous) if i != j)
        else:
            self._block.clear()

        # Matched six-way control. Each original list is used exactly once
        # on both sides. Never cross a gap or reuse a turn in another block.
        self._block.append(current)
        six = None
        if len(self._block) == SLOTS:
            aligned = [len(set.intersection(*values)) for values in self._block]
            shifted = [len(set.intersection(*(self._block[(j+i) % SLOTS][i]
                                               for i in range(SLOTS)))) for j in range(SLOTS)]
            six = dict(aligned=aligned, shifted=shifted)
            self._block.clear()

        result = dict(
            total=sum(counts), unique=len(frequency),
            shared2=sum(n >= 2 for n in frequency.values()),
            shared3=sum(n >= 3 for n in frequency.values()),
            shared6=sum(n == SLOTS for n in frequency.values()),
            examples=sorted((v for v,n in frequency.items() if n >= 2),
                            key=lambda v: (-frequency[v], v))[:8],
            peak_agents=max(frequency.values(), default=0),
            overlap_pct=_overlap(combinations(current, 2)), lag_pct=lag,
            zero=[i for i, count in enumerate(counts) if not count], six=six,
            low=low, high=high,
        )
        self._turn, self._previous = turn, current
        self._history.append(counts)
        return result
