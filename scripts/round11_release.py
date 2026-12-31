"""Audit v2.7, or install the exact measured archive after three matched batches.

Without arguments this is read-only. Run from Linux with assertions enabled.
"""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
from statistics import mean, median

from round11_archive import ARCHIVE, ROOT, check, digest, sources
from lab import SEEDS
from lab.submission import ALLOWED, read_sources

SNAP = ROOT / 'submission/satellite_v27'
ZIP = ROOT / 'submission/OSOP_卫星优化_v27.zip'
DEFAULTS = [ROOT / 'modules', ROOT / 'osop-lab/datagrump']


def batches(name):
    result = []
    for suffix in ('full', 'repeat', 'zip'):
        report = json.loads((ARCHIVE / f'r11_{name}_{suffix}.json').read_text(encoding='utf-8'))
        check(report)
        assert report['source'] == name
        assert tuple(r['seed'] for r in report['rounds']) == SEEDS
        assert all(r['valid'] for r in report['rounds'])
        result.append(report)
    assert len({r['archive_sha256'] for r in result}) == 1
    assert all(r['files'] == result[0]['files'] for r in result)
    return result


def describe(reports):
    rows = [r for report in reports for r in report['rounds']]
    metrics = [r['metrics'] for r in rows]
    print(reports[0]['source'], 'batch medians:', [r['final_score'] for r in reports])
    print('per-run means:', {k: round(mean(r['components'][k] for r in rows), 4)
                              for k in reports[0]['components']})
    print({k: round(mean(m[k] for m in metrics), 4) for k in (
        'goodput_mbps', 'reorder_p95_ms', 'first_sent', 'delivered', 'first_lost',
        'recovered_1s', 'retransmissions', 'duplicate_arrivals', 'timeout_events')})
    print('delivered / sent %', round(100 * mean(m['delivered'] / m['first_sent'] for m in metrics), 4),
          'delivered repairs', round(mean(r['diagnosis']['totals']['delivered_repair'] for r in rows), 1),
          'B first-retry median ms (mean of runs)',
          round(mean(r['diagnosis']['first_retry_median_ms'][1] for r in rows), 3))


def verify(name, raw):
    data = read_sources(ZIP.name, raw)
    assert set(data) == ALLOWED
    reports, base = batches(name), batches('base')
    describe(base)
    describe(reports)
    first = reports[0]
    assert hashlib.sha256(raw).hexdigest() == first['archive_sha256']
    for fn in ALLOWED:
        assert hashlib.sha256(data[fn]).hexdigest() == first['files'][fn]
        assert digest(data[fn]) == first['sources_lf_sha256'][fn]
    scores = [r['final_score'] for r in reports]
    reference = [r['final_score'] for r in base]
    margin = mean(scores) - mean(reference)
    noise = max(0.3, max(reference) - min(reference), max(scores) - min(scores))
    assert sum(a > b for a, b in zip(scores, reference)) >= 2 and margin > noise
    rows = [row for report in reports for row in report['rounds']]
    base_rows = [row for report in base for row in report['rounds']]
    # Do not use the baseline's single very low run to relax these checks.
    for section, key in [('metrics', 'goodput_mbps'), ('components', 'loss_recovery')]:
        actual = median(r[section][key] for r in rows)
        reference_value = median(r[section][key] for r in base_rows)
        assert actual >= reference_value, (key, actual, reference_value)
    meta = dict(version='v27', candidate='r11_' + name, base='v26',
                scores=','.join(f"{r['final_score']:.4f}" for r in first['rounds']),
                components=json.dumps(first['components']), files=first['files'], zip=ZIP.name,
                archive_sha256=first['archive_sha256'], batch_medians=scores,
                mean_median=round(mean(scores), 4), baseline_medians=reference,
                min_score=min(r['final_score'] for r in rows),
                max_score=max(r['final_score'] for r in rows))
    print(name, scores, 'mean', meta['mean_median'], 'v26', reference,
          'margin', round(margin, 4), 'AA range threshold', round(noise, 4))
    return data, meta


def install(name, archive):
    raw = archive.read_bytes()
    data, meta = verify(name, raw)
    assert not SNAP.exists() and not ZIP.exists()
    for folder in DEFAULTS:
        assert {fn: digest((folder / fn).read_bytes()) for fn in ALLOWED} == sources('base'), folder
    SNAP.mkdir()
    with ZIP.open('xb') as stream:
        stream.write(raw)
    meta['created'] = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    (SNAP / 'version.json').write_text(json.dumps(meta, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    for folder in [SNAP, *DEFAULTS]:
        for fn in sorted(ALLOWED):
            (folder / fn).write_bytes(data[fn].replace(b'\r\n', b'\n'))


def audit():
    meta = json.loads((SNAP / 'version.json').read_text(encoding='utf-8'))
    dt.datetime.fromisoformat(meta.pop('created'))
    data, expected = verify(meta['candidate'][4:], ZIP.read_bytes())
    assert expected == meta
    assert {p.name for p in SNAP.iterdir()} == ALLOWED | {'version.json'}
    for folder in [SNAP, *DEFAULTS]:
        for fn in sorted(ALLOWED):
            assert digest((folder / fn).read_bytes()) == digest(data[fn]), folder / fn
    print('ZIP, eight sources, snapshots, defaults and scores match:', meta['archive_sha256'])


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable Python assertions')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--install', nargs=2, metavar=('SOURCE', 'ZIP'))
    args = cli.parse_args()
    if args.install:
        install(args.install[0], Path(args.install[1]))
    audit()
