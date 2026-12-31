"""Attribute per-second tail and recovery using public retained logs only."""
from collections import defaultdict
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'osop-lab'))
from lab.metrics import SEC, p95


def analyse(run, seed=202601):
    report = json.loads((run / 'report.json').read_text())
    row = next(r for r in report['rounds'] if r['seed'] == seed)
    m = row['metrics']
    folder = run / f"{seed}-{row['attempt']}"
    first, retry, arrived, delivered = {}, {}, {}, {}
    with (folder / 'link.log').open() as f:
        start = int(next(f).split()[1])
        for line in f:
            if line.startswith('T '):
                t, s, tx, p, lost = map(int, line.split()[1:])
                if s in first:
                    retry.setdefault(s, (t, p, lost))
                else:
                    first[s] = (t, p, lost)
    with (folder / 'delivery.log').open() as f:
        for line in f:
            if line.startswith(('R ', 'D ')):
                tag, clock, s, _, _ = line.split()
                t = int(clock) - start
                if t < SEC * m['duration_s']:
                    (arrived if tag == 'R' else delivered).setdefault(int(s), t)
    assert len(delivered) == m['delivered'] and len(first) == m['first_sent']
    waits = [t - arrived[s] for s, t in delivered.items()]
    assert p95(waits) == m['reorder_p95_ms']
    # For loss, index by original send time; for waiting, index by delivery.
    per = [defaultdict(int, lostA=0, lostB=0, no_retry=0, retry_lost=0,
                       late=0, delivered_repair=0, retried_nonloss=0)
           for _ in range(m['duration_s'])]
    for s, t in delivered.items():
        w = t - arrived[s]
        bucket = per[t // SEC]
        for ms in (70, 80, 100, 150, 200):
            bucket[f'over{ms}'] += w > ms * 1_000_000
    timings = [[], []]
    for s, (t, p, lost) in first.items():
        if t >= SEC * (m['duration_s'] - 1):
            continue
        bucket = per[t // SEC]
        if lost:
            bucket['lost' + 'AB'[p]] += 1
            if s not in retry:
                bucket['no_retry'] += 1
            else:
                timings[p].append(retry[s][0] - t)
                bucket['retry_lost'] += retry[s][2]
            bucket['late'] += s not in arrived or arrived[s] > t + SEC
            bucket['delivered_repair'] += s in delivered
        elif s in retry:
            bucket['retried_nonloss'] += 1
    totals = {k: sum(sec[k] for sec in per) for k in sorted(set().union(*per))}
    assert totals['late'] == m['first_lost'] - m['recovered_1s']
    assert totals['lostA'] + totals['lostB'] == m['first_lost']
    return dict(score=row['final_score'], seed=seed, p95_ms=p95(waits),
                first_retry_median_ms=[round(statistics.median(t) / 1e6, 3) if t else None for t in timings],
                totals=totals, per_second=[dict(sec) for sec in per])


if __name__ == '__main__':
    for name in sys.argv[1:]:
        folder = Path(name)
        data = analyse(folder)
        print(folder.name, {k: v for k, v in data.items() if k != 'per_second'})
        keys = ['lostA', 'lostB', 'no_retry', 'retry_lost', 'late', 'delivered_repair',
                'retried_nonloss', 'over70', 'over100']
        print('sec', *keys)
        for i, sec in enumerate(data['per_second']):
            if sec['over100'] > 300 or sec['late'] > 3 or sec['lostA'] + sec['lostB'] > 150:
                print(i, *(sec[k] for k in keys))
