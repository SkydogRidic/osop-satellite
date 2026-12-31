"""Compact, audit-friendly extraction of local OSOP satellite results."""
import json
import statistics
import sys
from pathlib import Path


def extract(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    rows = data['rounds']
    if not all(r['valid'] for r in rows):
        raise ValueError(f'invalid run: {path}')
    assert [r['seed'] for r in rows] in ([202601], [202601, 202602, 202603])
    assert statistics.median(r['final_score'] for r in rows) == data['final_score']
    keys = ('first_sent', 'delivered', 'first_lost', 'recovered_1s', 'retransmissions',
            'duplicate_arrivals', 'reorder_p95_ms', 'goodput_mbps', 'queueing_delay_p95_ms',
            'duplicate_delivery_count', 'out_of_order_count', 'timeout_events',
            'compile_ok', 'run_ok', 'duration_s', 'capacity_mbps',
            'b_40_43_mbps', 'a_45_48_mbps')
    for r in rows:
        r.pop('round_log', None)
        r['metrics'] = {k: r['metrics'][k] for k in (*keys, 'invalid_delivery_count',
                        'b_during_a_outage_mbps', 'a_during_b_outage_mbps') if k in r['metrics']}
        assert not r['metrics']['duplicate_delivery_count'] and not r['metrics']['out_of_order_count']
    return data


if __name__ == '__main__':
    root = Path(sys.argv[1])
    out = Path(__file__).resolve().parents[1] / 'log' / 'round4'
    out.mkdir(parents=True, exist_ok=True)
    for path in sorted(root.glob('r4_*.json')):
        data = extract(path)
        (out / path.name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(path.stem, data['final_score'], [r['final_score'] for r in data['rounds']], data['components'])
        for r in data['rounds']:
            m = r['metrics']
            print(' ', r['seed'], 'Mbps/P95/retx/duplicate/missed', round(m['goodput_mbps'], 2), round(m['reorder_p95_ms'], 1), m['retransmissions'], m['duplicate_arrivals'], m['first_sent']-m['delivered'])
