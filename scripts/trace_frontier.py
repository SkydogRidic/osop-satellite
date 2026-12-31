"""Replay a dual-path progress gate against recorded public arrivals (no feedback).

Only the input event's time, sequence and path are visible to the replay.
Link loss flags are joined afterwards to audit the decision, never used to
choose it. Frozen arrivals cannot be used to report an OSOP score.
"""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'osop-lab'))
from lab.metrics import SEC, p95


def replay(folder):
    first = {}
    with (folder / 'link.log').open() as f:
        start = int(next(f).split()[1])
        for row in f:
            if row.startswith('T '):
                t, seq, tx, path, lost = map(int, row.split()[1:])
                first.setdefault(seq, (t, tx, path, lost))
    recv, delivered, skipped = {}, {}, {}
    front = [0, 0]
    latest = [-SEC, -SEC]
    base, count, guard, fast_reports = 0, 0, None, 0
    with (folder / 'delivery.log').open() as f:
        for row in f:
            if not row.startswith('R '):
                continue
            clk, seq, tx, path = map(int, row.split()[1:])
            now = clk - start
            if now >= 60 * SEC or seq in recv:
                continue
            recv[seq] = now
            if seq < base:
                continue
            front[path] = max(front[path], seq)
            latest[path] = now
            count += 1
            if seq != base:
                live = now - min(latest) <= 20_000_000
                if min(front) > base and live:
                    if guard is None:
                        guard = now
                    ready = fast_reports >= 3 and now - guard >= 4_000_000
                    if path == 0:
                        fast_reports += 1
                else:
                    ready = False
                if not ready and count < 1024:
                    continue
                while base not in recv:
                    skipped[base] = (now, ready)
                    base += 1
            while base in recv:
                delivered[base] = now
                base += 1
                count -= 1
            guard, fast_reports = None, 0
    eligible = [s for s, v in first.items() if v[0] < 59 * SEC and v[3]]
    late = [s for s in skipped if s in first and not first[s][3]]
    waits = [t - recv[s] for s, t in delivered.items()]
    skipped_lost = [s for s in eligible if s in skipped]
    # A skip occurs before its ACK could be seen at the sender. This lead
    # only measures room for a repair attempt; it is NOT a recovery estimate.
    return dict(delivered=len(delivered), frozen_p95_ms=p95(waits),
                over100=sum(t > 100_000_000 for t in waits), skips=len(skipped),
                nonloss_skips=len(late), gated_nonloss_skips=sum(skipped[s][1] for s in late),
                gated_skips=sum(x[1] for x in skipped.values()),
                first_lost=len(eligible), skipped_lost=len(skipped_lost),
                skip_before_arrival={str(p): sum(first[s][2] == p and s in recv and
                     recv[s] > skipped[s][0] for s in skipped_lost) for p in (0, 1)})


if __name__ == '__main__':
    for path in sys.argv[1:]:
        print(Path(path).name, json.dumps(replay(Path(path))), flush=True)
