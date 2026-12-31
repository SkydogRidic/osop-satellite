"""Archive copied public runs and audit compact scores against the original lab.

python3 scripts/round11_archive.py [<paired_satellite output> ...]
The output directory name is the measurement ID, not a source path.
"""
import hashlib
import json
from pathlib import Path
import statistics
import sys

from round4_report import extract
from satellite_tail import analyse, ROOT
from lab import SEEDS
from lab.scoring import evaluate, summarize
from lab.submission import ALLOWED

ARCHIVE = ROOT / 'log/round11'


def digest(data):
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def sources(name):
    if name in ('base', 'v20'):
        snap = ROOT / 'submission' / ('satellite_v26' if name == 'base' else 'satellite_v20')
        paths = {k: snap / k if (snap / k).exists() else ROOT / 'baseline/v07' / k for k in ALLOWED}
    else:
        directory = ROOT / 'experiments' / ('r11_' + name)
        paths = {p.name: p for p in directory.iterdir()}
    assert paths.keys() == ALLOWED, name
    return {k: digest(paths[k].read_bytes()) for k in sorted(paths)}


def check(report):
    assert sources(report['source']) == report['sources_lf_sha256']
    rows = report['rounds']
    assert tuple(r['seed'] for r in rows) in (SEEDS[:1], SEEDS)
    assert report['scenario'] == 'satellite' and report['max_score'] == 100
    retries = [(seed, attempt) for seed, attempt, error in report['retries']
               if '链路入口记录缺失' in error]
    assert len(retries) == len(report['retries'])
    assert retries == [(r['seed'], i) for r in rows for i in range(r['attempt'])]
    for r in rows:
        m = r['metrics']
        if 'diagnosis' in r:
            totals = r['diagnosis']['totals']
            assert totals['lostA'] + totals['lostB'] == m['first_lost']
            assert totals['late'] == m['first_lost'] - m['recovered_1s']
            assert 0 <= totals['delivered_repair'] <= m['first_lost']
        assert m['duplicate_delivery_count'] == m['out_of_order_count'] == 0
        actual = evaluate('satellite', m)
        assert actual['valid'] and all(r[k] == v for k, v in actual.items()), r['seed']
    middle = summarize('satellite', rows) if len(rows) == 3 else rows[0]
    assert report['final_score'] == middle['final_score'] == statistics.median(r['final_score'] for r in rows)
    assert report['components'] == middle['components']


def archive(run):
    report = extract(run / 'report.json')
    report['source'] = run.name.split('_')[0]
    build = run / 'build/datagrump'
    report['sources_lf_sha256'] = {k: digest((build / k).read_bytes()) for k in sorted(ALLOWED)}
    assert report['files'] == {k: hashlib.sha256((build / k).read_bytes()).hexdigest() for k in ALLOWED}
    assert hashlib.sha256((run / 'candidate.zip').read_bytes()).hexdigest() == report['archive_sha256']
    check(report)
    for row in report['rounds']:
        seed = row['seed']
        t = analyse(run, seed)
        path = run / f"{seed}-{row['attempt']}" / 'debug.json'
        samples = json.loads(path.read_text())['samples']
        row['diagnosis'] = {k: t[k] for k in ('first_retry_median_ms', 'totals')}
        row['diagnosis']['sample_clock_regressions_ms'] = [
            a['ms'] - b['ms'] for a, b in zip(samples, samples[1:]) if b['ms'] < a['ms']]
    ARCHIVE.mkdir(exist_ok=True, parents=True)
    path = ARCHIVE / ('r11_' + run.name + '.json')
    with path.open('x', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write('\n')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable Python assertions')
    for path in sys.argv[1:]:
        archive(Path(path))
    for file in sorted(ARCHIVE.glob('r11_*.json')):
        report = json.loads(file.read_text(encoding='utf-8'))
        check(report)
        print(file.stem, [r['final_score'] for r in report['rounds']], report['final_score'], 'OK')
