"""Verify a three-batch experiment and optionally retain its exact measured ZIP.

This never changes the default implementations. Synthetic scores do not
participate in the public comparison. Use Linux with assertions enabled.
"""
import argparse
import json
from pathlib import Path
import re
from statistics import mean, median

from round12_report import ARCHIVE, ROOT, check, digest, load, sha, sources
from lab import SEEDS
from lab.submission import ALLOWED, read_sources


def batches(name):
    reports = [load(ARCHIVE / f'r12_{name}_{suffix}.json') for suffix in ('full', 'repeat', 'zip')]
    for b in reports:
        check(b)
        assert b['source'] == name and b['mode'] == 'public-retained'
        assert tuple(r['seed'] for r in b['rounds']) == SEEDS
        assert b['archive_sha256'] == reports[0]['archive_sha256'] and b['files'] == reports[0]['files']
    return reports


def summary(reports):
    rows = [r for b in reports for r in b['rounds']]
    assert len(rows) == 9
    medians = [b['final_score'] for b in reports]
    metrics = [r['metrics'] for r in rows]
    means = {k: round(mean(m[k] for m in metrics), 4) for k in (
        'goodput_mbps', 'reorder_p95_ms', 'queueing_delay_p95_ms', 'first_sent', 'delivered',
        'first_lost', 'recovered_1s', 'retransmissions', 'duplicate_arrivals', 'timeout_events')}
    means['delivery_pct'] = round(100 * mean(m['delivered'] / m['first_sent'] for m in metrics), 4)
    for k in ('late', 'no_retry', 'delivered_repair', 'over100', 'retry_lost'):
        means[k] = round(mean(r['diagnosis']['totals'][k] for r in rows), 4)
    means['components'] = {k: round(mean(r['components'][k] for r in rows), 4)
                           for k in rows[0]['components']}
    return dict(batch_medians=medians, mean_median=round(mean(medians), 4),
                min_score=min(r['final_score'] for r in rows), max_score=max(r['final_score'] for r in rows),
                retries=sum(len(b['retries']) for b in reports), means=means,
                median_mbps=median(m['goodput_mbps'] for m in metrics),
                median_recovery=median(r['components']['loss_recovery'] for r in rows),
                median_delivery_pct=round(100 * median(m['delivered'] / m['first_sent'] for m in metrics), 4))


def comparison(base, trial):
    # The scorer emits four decimals. Compare integer totals so exactly
    # +0.3000 never passes the strict threshold due to floating point noise.
    ref, new = ([round(x * 10000) for x in batch['batch_medians']] for batch in (base, trial))
    assert len(ref) == len(new) == 3
    delta = sum(new) - sum(ref)
    noise = max(3000, max(ref) - min(ref), max(new) - min(new))
    wins = sum(a > b for a, b in zip(new, ref))
    gates = dict(two_wins=wins >= 2, above_noise=delta > len(ref) * noise,
                 goodput=trial['median_mbps'] >= base['median_mbps'],
                 recovery=trial['median_recovery'] >= base['median_recovery'])
    return dict(margin=round(delta / (10000 * len(ref)), 4), threshold=noise / 10000, wins=wins, gates=gates,
                passes_numeric_gates=all(gates.values()))


def candidate(name, version, save=None):
    assert re.fullmatch(r'v28rc[1-9][0-9]*', version) and re.fullmatch(r'[a-z]+', name)
    dest = ROOT / 'submission'
    folder = dest / ('satellite_' + version)
    path = dest / f'OSOP_卫星优化_{version}.zip'
    raw = (save or path).read_bytes()
    tested = batches(name)
    ref = batches('base')
    assert sha((dest / 'OSOP_卫星优化_v27.zip').read_bytes()) == ref[0]['archive_sha256']
    assert sha(raw) == tested[0]['archive_sha256']
    data = read_sources(path.name, raw)
    assert set(data) == ALLOWED and {k: sha(v) for k, v in data.items()} == tested[0]['files']
    assert {k: digest(v) for k, v in data.items()} == sources(name)
    base, trial = summary(ref), summary(tested)
    result = comparison(base, trial)
    meta = dict(version=version, candidate='r12_' + name, base='v27', status='experimental',
                zip=path.name, archive_sha256=sha(raw), files=tested[0]['files'],
                scores=','.join(f"{r['final_score']:.4f}" for r in tested[0]['rounds']),
                components=json.dumps(tested[0]['components']), baseline_medians=base['batch_medians'],
                comparison=result, **trial)
    print(json.dumps({'baseline': base, name: trial, 'comparison': result}, indent=2))
    if save:
        assert not path.exists() and not folder.exists()
        folder.mkdir()
        with path.open('xb') as f:
            f.write(raw)
        for k in sorted(data):
            (folder / k).write_bytes(data[k].replace(b'\r\n', b'\n'))
        (folder / 'version.json').write_text(json.dumps(meta, indent=2, ensure_ascii=False) + '\n',
                                             encoding='utf-8')
    assert load(folder / 'version.json') == meta and path.read_bytes() == raw
    assert {p.name for p in folder.iterdir()} == ALLOWED | {'version.json'}
    assert {k: digest((folder / k).read_bytes()) for k in ALLOWED} == sources(name)
    print(version, 'exact ZIP, sources and measured batches OK:', sha(raw))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable Python assertions')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('version')
    cli.add_argument('--save', type=Path, help='Retain this tested ZIP; no overwrites')
    args = cli.parse_args()
    candidate(args.name, args.version, args.save)
