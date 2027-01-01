"""Inspect losses from retained logs, grouped by original and first repair route.

One letter = never retried. Two letters = first two attempts only, including
packets later tried a third time. Report receiver arrivals and deliveries
separately. The receiver's first higher delivery is not a sender-side ACK.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from satellite_tail import SEC


def counts(run, row, result):
    folder = run / f"{row['seed']}-{row['attempt']}"
    end = row['metrics']['duration_s'] * SEC
    sends, retry, arrived, delivered = {}, {}, {}, set()
    with (folder / 'link.log').open() as stream:
        start = int(next(stream).split()[1])
        for line in stream:
            if not line.startswith('T '):
                continue
            t, seq, _, path, lost = map(int, line.split()[1:])
            if seq not in sends:
                sends[seq] = (t, path, lost)
            else:
                retry.setdefault(seq, (t, path))
    with (folder / 'delivery.log').open() as stream:
        for line in stream:
            if not line.startswith(('R ', 'D ')):
                continue
            kind, ts, seq, _, _ = line.split()
            t, seq = int(ts) - start, int(seq)
            if t >= end:
                continue
            if kind == 'R':
                arrived.setdefault(seq, t)
            else:
                delivered.add(seq)
    m = row['metrics']
    assert len(sends) == m['first_sent'] and len(delivered) == m['delivered']
    losses = late = 0
    for seq, (t, path, lost) in sends.items():
        if t >= end - SEC:
            continue
        route = 'AB'[path]
        if seq in retry:
            u, other = retry[seq]
            route += 'AB'[other]
            if u - t < SEC // 100:
                result['under10ms_lost' if lost else 'under10ms_not_lost'][route] += 1
                if lost and seq in delivered:
                    result['under10ms_lost_delivered'][route] += 1
        if not lost:
            continue
        losses += 1
        result['losses'][route] += 1
        if seq in delivered:
            result['delivered_repair'][route] += 1
        if seq not in arrived or arrived[seq] > t + SEC:
            late += 1
            result['late'][route] += 1
            if len(route) == 1:
                result['unretried_by_second'][f'{route}:{t // SEC}'] += 1
    assert losses == m['first_lost'] and losses - late == m['recovered_1s']


def aggregate(runs):
    result = {k: Counter() for k in ('losses', 'late', 'delivered_repair', 'unretried_by_second',
                                      'under10ms_lost', 'under10ms_lost_delivered', 'under10ms_not_lost')}
    for run in runs:
        for row in json.loads((run / 'report.json').read_text())['rounds']:
            counts(run, row, result)
    return dict(runs=[r.name for r in runs], **result)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable Python assertions')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('runs', type=Path, nargs='+')
    args = cli.parse_args()
    print(json.dumps(aggregate(args.runs), sort_keys=True, indent=2))
