"""Read-only diagnosis of a public OSOP satellite round (requires link.log + delivery.log).

Run in WSL: python3 scripts/trace_hol.py /absolute/path/to/round
No changes to the sender, receiver, simulator or scoring code. Counterfactuals
freeze the arrival stream and cannot predict a new closed-loop score.
"""
from collections import Counter
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'osop-lab'))
from lab.metrics import SEC, collect, p95
from lab.scoring import evaluate

MS = SEC // 1000


def frozen(order, rx, limit):
    # Keep the original delivery set except packets that miss the first later
    # packet's deadline. This is ONE strict-deadline policy, not a lower bound
    # on drops at P95 and not an estimate of actual new delivery times.
    earliest = None
    kept = []
    for seq in reversed(order):
        t = rx[seq][0]
        if earliest is not None and t > earliest + limit * MS:
            continue
        earliest = min(earliest, t) if earliest is not None else t
        kept.append(seq)
    latest = 0
    waits = []
    for seq in reversed(kept):
        t = rx[seq][0]
        latest = max(latest, t)
        waits.append(latest - t)
    assert max(waits) <= limit * MS
    return {'extra_drops': len(order) - len(kept), 'ideal_p95_ms': p95(waits)}


def oracle(order, sent, rx, paths):
    # Diagnosis only. No endpoint can directly see ground-truth loss flags.
    # Ignore first-loss sequences on selected paths and keep every other
    # delivery. Quantify the latency/volume tradeoff without simulating ACKs.
    latest = 0
    waits = []
    for seq in order:
        _, _, path, lost = sent[seq]
        if lost and path in paths:
            continue
        t = rx[seq][0]
        latest = max(latest, t)
        waits.append(latest - t)
    return {'extra_drops': len(order) - len(waits), 'ideal_p95_ms': p95(waits) if waits else None}


def analyse(directory):
    m = collect('satellite', directory)
    result = evaluate('satellite', m)
    if not result['valid']:
        raise ValueError(result)
    end = m['duration_s'] * SEC
    sent, rx, delivered, retried = {}, {}, {}, {}
    with (directory / 'link.log').open() as stream:
        start = int(next(stream).split()[1])
        for line in stream:
            if line.startswith('T '):
                t, seq, tx, path, lost = map(int, line.split()[1:])
                if seq in sent:
                    retried[tx] = t
                sent.setdefault(seq, (t, tx, path, lost))
    with (directory / 'delivery.log').open() as stream:
        for line in stream:
            if not line.startswith(('R ', 'D ')):
                continue
            kind, clock, seq, v, w = line.split()
            t, seq = int(clock) - start, int(seq)
            if t >= end:
                continue
            if kind == 'R':
                rx.setdefault(seq, (t, int(v), int(w)))
            else:
                delivered[seq] = t
    assert len(sent) == m['first_sent'] and len(delivered) == m['delivered']
    order = list(delivered)
    assert order == sorted(order)
    eligible = {s for s, (t, _, _, lost) in sent.items() if lost and t < end - SEC}
    recovered = {s for s in eligible if s in rx and rx[s][0] - sent[s][0] <= SEC}
    assert len(eligible) == m['first_lost'] and len(recovered) == m['recovered_1s']
    actual, ideal, extra = [], [], []
    tail = Counter()
    blockers = Counter()
    by_phase = Counter()
    latest = -1
    for seq, dt in delivered.items():
        t = rx[seq][0]
        if t > latest:
            latest, cause = t, seq
        assert dt >= latest
        actual.append(dt - t)
        ideal.append(latest - t)
        extra.append(dt - latest)
        if dt - t <= 100 * MS:
            continue
        sec = dt // SEC
        # Public trace only; phase labels are not inputs to any algorithm.
        phase = ('normal' if sec < 15 or 30 <= sec < 40 or 43 <= sec < 45 or sec >= 48
                 else 'slow' if sec < 30 else 'outage')
        by_phase[phase] += 1
        if latest - t <= 100 * MS:
            tail['only_actual_over_100ms'] += 1
            continue
        _, tx, origin, lost = sent[cause]
        _, winner, dest = rx[cause]
        label = 'loss' if lost else ('retry_won' if tx != winner else 'original')
        tail[f'{label}_{"AB"[origin]}_to_{"AB"[dest]}'] += 1
        blockers[cause] += 1
    assert p95(actual) == m['reorder_p95_ms'] and sum(tail.values()) == sum(by_phase.values())
    ba = [s for s in blockers if sent[s][3] and sent[s][2] == 1 and rx[s][2] == 0]
    def timing(samples):
        return {'median_ms': statistics.median(samples) / MS, 'p95_ms': p95(samples)} if samples else None
    return {
        'score': result, 'sent': len(sent), 'delivered': len(order),
        'never_arrived_by_end': len(sent) - len(rx),
        'arrived_not_delivered': len(rx.keys() - delivered.keys()),
        'first_lost_eligible': len(eligible), 'recovered_in_1s': len(recovered),
        'recovered_in_1s_not_delivered': len(recovered - delivered.keys()),
        'actual_p95_ms': p95(actual), 'same_deliveries_ideal_p95_ms': p95(ideal),
        'post_prefix_p95_ms': p95(extra),
        'wait_over_ms': {x: sum(w > x * MS for w in actual) for x in (60, 70, 100, 150, 200, 220)},
        'over_100ms_by_delivery_phase': dict(by_phase),
        'over_100ms_by_latest_prefix_arrival': dict(tail),
        'unique_prefix_blockers_over_100ms': len(blockers),
        'B_loss_A_win_unique_blockers': len(ba),
        'B_loss_A_win_first_send_to_winning_send': timing([retried[rx[s][1]] - sent[s][0] for s in ba]),
        'B_loss_A_win_winning_send_to_arrival': timing([rx[s][0] - retried[rx[s][1]] for s in ba]),
        'frozen_arrivals_strict_deadline': {x: frozen(order, rx, x) for x in (60, 70, 100, 150, 200)},
        'oracle_excluding_first_losses': {
            'A': oracle(order, sent, rx, {0}), 'B': oracle(order, sent, rx, {1}),
            'both': oracle(order, sent, rx, {0, 1})
        }
    }


if __name__ == '__main__':
    print(json.dumps(analyse(Path(sys.argv[1])), indent=2, ensure_ascii=False))
