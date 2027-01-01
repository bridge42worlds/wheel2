"""Per-pass ESP-NOW results. Slot order is the run's original six-agent order."""
import csv
from collections import Counter
from functools import reduce
from operator import and_, or_

FAILURES = ('queue', 'expired', 'rate', 'send', 'callback', 'unknown')
LABEL = ('очередь не приняла', 'кадр просрочен', 'настройка скорости радио',
         'отказ драйвера', 'ошибка передачи', 'нет достоверного ответа радио')
KINDS = ('', 'START', 'DATA', 'READY', 'AIR', 'NEED', 'NEED_DATA', 'CLOSED')
EXTRA = [*(f'slot_{i}_mask' for i in range(6)), 'tx_ok_mask', *FAILURES,
         'late_mask', 'closed_mask', 'data_mask', 'ready_mask', 'start_seen',
         'requests', 'retries', 'inbox_drops', 'filtered_mask']
WIDTH = 6 + len(EXTRA)


def valid(row):
    if not isinstance(row, list) or len(row) not in (6, WIDTH):
        return False
    if any(type(v) != int or not 0 <= v < 2**32 for v in row):
        return False
    if len(row) == 6:
        return True
    return (max(row[6:13] + [row[19]]) < 1 << 20 and max(row[13:19]) < 1 << 28
            and max(row[20:23] + [row[27]]) < 64 and row[23] <= 1
            and row[24] <= 3 and row[25] <= 183)


def issues(row, slot, agents, mask):
    flags = row[5]
    late, closed, data, ready, start, requests, retries, inbox, _filtered = row[19:]
    def names(bits):
        return ', '.join('№'+str(a) for j, a in enumerate(agents) if bits & (1 << j))
    if flags & 32:
        yield 'нет записи цикла в очереди сбора'
        return
    if flags & 1:
        yield 'переполнение таблицы'
    if flags & 2:
        yield 'серия длиннее доступного окна'
    if flags & 16:
        yield 'недостоверное окно датчиков'
    if flags & 4 and not flags & 19:
        if not start:
            yield ('нет CLOSED от '+names(63 ^ closed) if slot == 5 else 'нет START от ведущего')
        elif data != 63:
            yield 'нет полного DATA от '+names(63 ^ data)
        elif ready != 63:
            yield 'нет READY от '+names(63 ^ ready)
    # Once assembled, duplicate DATA carries the configuration ID, not
    # the table digest. Keep this filter mask in CSV, never infer a bad
    # table from it. READY and the peer masks give independent evidence.
    if late:
        yield f'опоздание в {late.bit_count()} повт.'
    if inbox:
        yield f'сброшено на входе {inbox}'
    for name, value in zip(LABEL, row[13:19]):
        # Unknown callbacks can span many turns after a single timeout.
        # Report them separately from definite packet failures.
        if value and name != LABEL[-1]:
            kinds = [KINDS[i] for i in range(1, 8) if value & (1 << (20+i))]
            if value & mask:
                kinds.append('AIR × '+str((value & mask).bit_count()))
            yield name+' ('+', '.join(kinds)+')'


def diagnostics(folder, agents, passes, cycles, trace):
    if len(agents) != 6 or not any(len(r) == WIDTH for r in trace.values()):
        return None
    mask = (1 << passes)-1
    counts = Counter()
    boards = [Counter() for _ in agents]
    received = [[0]*6 for _ in agents]
    events = []
    failures = Counter()
    with (folder/'pulse-radio.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['cycle', 'agent', 'slot', *EXTRA, 'full_mask', 'reason'])
        for cycle in range(1, cycles+1):
            rows = [trace.get((cycle, a)) for a in agents]
            if any(not r or len(r) != WIDTH or r[5] & 32 for r in rows):
                counts['incomplete'] += 1
                events.append([cycle, 'Нет подробного журнала ' + ', '.join(
                    '№'+str(a) for a, r in zip(agents, rows) if not r or len(r) != WIDTH or r[5] & 32)])
                continue
            if any((reduce(and_, r[6:12]).bit_count() != r[4] or
                    r[6+i].bit_count() != r[3] or r[12] & ~r[6+i] or
                    any(v & ~mask for v in r[6:13]+[r[19]])) for i, r in enumerate(rows)):
                counts['incomplete'] += 1
                events.append([cycle, 'Несогласованные маски и счётчики'])
                continue
            counts['cycles'] += 1
            full = []
            sent = []
            queued = []
            observed = []
            witnessed = []
            verified = []
            reasons = []
            for i, (a, r) in enumerate(zip(agents, rows)):
                rx = r[6:12]
                complete = reduce(and_, rx)
                full.append(complete)
                queued.append(rx[i])
                sent.append(r[12])
                neighbors = [other[6+i] for j, other in enumerate(rows) if j != i]
                observed.append(reduce(and_, neighbors))
                witnessed.append(reduce(or_, neighbors))
                verified.append(witnessed[-1] | sent[-1])
                b = boards[i]
                b['queued'] += r[3]
                b['ok'] += r[12].bit_count()
                b['full'] += complete.bit_count()
                b['unknown'] += (r[18] & mask).bit_count()
                b['unknown_received'] += (r[18] & witnessed[-1]).bit_count()
                b['witnessed'] += witnessed[-1].bit_count()
                b['to_all'] += observed[-1].bit_count()
                b['verified'] += verified[-1].bit_count()
                b['requests'] += r[24]
                b['retries'] += r[25]
                b['drops'] += r[26]
                for name, v in zip(FAILURES, r[13:19]):
                    failures[name] += (mask & v).bit_count()
                failures['late'] += r[19].bit_count()
                for j, value in enumerate(rx):
                    if i != j:
                        received[i][j] += value.bit_count()
                why = list(issues(r, i, agents, mask))
                if why:
                    reasons.append('№'+str(a)+' — '+', '.join(why))
                writer.writerow([cycle, a, i, *r[6:], complete, ' / '.join(why)])
            counts['started'] += int(all(queued))
            counts['skipped'] += int(not any(queued))
            counts['joint_queue'] += reduce(and_, queued).bit_count()
            counts['joint_tx'] += reduce(and_, sent).bit_count()
            counts['joint_full'] += reduce(and_, full).bit_count()
            counts['joint_rx'] += reduce(and_, observed).bit_count()
            counts['joint_witnessed'] += reduce(and_, witnessed).bit_count()
            counts['joint_verified'] += reduce(and_, verified).bit_count()
            if reasons:
                events.append([cycle, ' · '.join(reasons)])
    return dict(agents=agents, passes=passes, cycles=counts['cycles'], started=counts['started'],
                skipped=counts['skipped'], incomplete=counts['incomplete'], joint_queue=counts['joint_queue'],
                joint_tx=counts['joint_tx'], joint_full=counts['joint_full'], joint_rx=counts['joint_rx'],
                joint_witnessed=counts['joint_witnessed'], joint_verified=counts['joint_verified'],
                boards=boards, received=received, failures=failures, events=events)
