"""Re-collect retained round 12 logs before writing compact, auditable records.

Linux: pass paired_satellite output directories or individual stress case
directories. With --verify, compare the raw re-collection with saved records.
With no arguments, audit all compact records without needing the raw logs.
"""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from round4_report import extract
from round11_archive import ROOT, check_scores, digest
from round12_stress import CASES, config
from satellite_tail import analyse
from lab.metrics import BITS, collect
from lab.runner import diagnostics
from lab.scoring import evaluate
from lab.submission import ALLOWED, read_sources

ARCHIVE = ROOT / 'log/round12'


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources(name):
    src = ROOT / 'experiments' / ('r11_rescue' if name == 'base' else 'r12_' + name)
    assert {f.name for f in src.iterdir()} == ALLOWED
    return {k: digest((src / k).read_bytes()) for k in sorted(ALLOWED)}


def stress_cfg(case, folder=None):
    # Generate traces only in a fresh temporary directory. No machine paths
    # in Git, and do not trust an old report's trace name or trace contents.
    with TemporaryDirectory() as d:
        cfg = config(case, Path(d))
        for key in ('path_a', 'path_b'):
            p = Path(cfg[key]['uplink_file'])
            if folder:
                assert p.read_bytes() == (folder / p.name).read_bytes()
            for direction in ('uplink_file', 'downlink_file'):
                cfg[key][direction] = str(folder / p.name) if folder else p.name
    return cfg


def check(data):
    assert sources(data['source']) == data['sources_lf_sha256']
    if data['source'] == 'base':
        # The historical v2.7 ZIP has CRLF in two files; compare its actual
        # archive bytes rather than the normalized Git checkout for those.
        raw = (ROOT / 'submission/OSOP_卫星优化_v27.zip').read_bytes()
        assert data['archive_sha256'] == sha(raw)
        assert data['files'] == {k: sha(v) for k, v in read_sources('v27.zip', raw).items()}
    else:
        assert data['files'] == data['sources_lf_sha256']
    if data['mode'] == 'public-retained':
        check_scores(data)
        errors = [e for _, _, e in data['retries']]
        assert [(s, a) for s, a, _ in data['retries']] == [
            (r['seed'], a) for r in data['rounds'] for a in range(r['attempt'])]
    else:
        assert data['mode'] == 'synthetic-stress' and len(data['rounds']) == 1
        case, row = data['case'], data['rounds'][0]
        assert data['cfg'] == stress_cfg(case)
        assert data['spec'] == json.loads(json.dumps(CASES[case]))
        assert row['seed'] == 310001 + list(CASES).index(case)
        errors = data['retries']
        assert len(errors) == row['attempt']
        actual = evaluate('satellite', row['metrics'], cfg=data['cfg'])
        assert actual['valid'] and all(row[k] == v for k, v in actual.items())
    assert all('链路入口记录缺失' in error for error in errors)
    for row in data['rounds']:
        m, t = row['metrics'], row['diagnosis']['totals']
        assert m['duplicate_delivery_count'] == m['out_of_order_count'] == 0
        assert t['lostA'] + t['lostB'] == m['first_lost']
        assert t['late'] == m['first_lost'] - m['recovered_1s']
        assert sum(row['diagnosis']['late_by_second'].values()) == t['late']
        assert 0 <= t['no_retry'] <= t['late']
        assert 0 <= t['delivered_repair'] <= m['first_lost']
        assert m['goodput_mbps'] == m['delivered'] * BITS / m['duration_s']


def record(run):
    path = run / 'report.json'
    raw = load(path)
    stress = raw['mode'] == 'synthetic-stress'
    root = run.parent if stress else run
    out = ARCHIVE / ('r12_' + ('stress_' + root.name + '_' if stress else '') + run.name + '.json')
    data = load(path) if stress else extract(path)
    data['source'] = root.name.split('_')[0]
    cfg = None
    if stress:
        assert run.name == raw['case']
        cfg = stress_cfg(run.name, run)
        assert cfg == data['cfg']
        data['cfg'] = stress_cfg(run.name)
    archive = (root / 'candidate.zip').read_bytes()
    assert sha(archive) == data['archive_sha256']
    src = read_sources('candidate.zip', archive)
    assert set(src) == ALLOWED
    assert {k: sha(v) for k, v in src.items()} == data['files']
    for k in ALLOWED:
        assert (root / 'build/datagrump' / k).read_bytes() == src[k]
    data['sources_lf_sha256'] = {k: digest(src[k]) for k in sorted(src)}
    for orig, row in zip(raw['rounds'], data['rounds']):
        folder = run / f"{row['seed']}-{row['attempt']}"
        m = collect('satellite', folder, cfg=cfg)
        m['timeout_events'] = diagnostics(folder).get('timeouts')
        assert m == orig['metrics'], folder
        if stress:
            row['metrics'] = {k: v for k, v in m.items() if '_by_second' not in k and '_by_path' not in k}
        t = analyse(run, row['seed'])
        samples = load(folder / 'debug.json')['samples']
        diag = row['diagnosis'] = {k: t[k] for k in ('first_retry_median_ms', 'totals')}
        diag['sample_clock_regressions_ms'] = [
            a['ms'] - b['ms'] for a, b in zip(samples, samples[1:]) if a['ms'] > b['ms']]
        dips = [spec[4] for spec in CASES[run.name]] if stress else [(20, 25), (15, 30)]
        diag['a_dip_wait_p95_ms'] = m['reorder_p95_by_second'][slice(*dips[0])]
        diag['after_dip_first_arrival_mbps'] = [
            m['first_arrival_mbps_by_path'][i][end] for i, (_, end) in enumerate(dips)]
        diag['late_by_second'] = {str(i): b['late'] for i, b in enumerate(t['per_second']) if b['late']}
    check(data)
    return out, data


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable Python assertions')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--verify', action='store_true')
    cli.add_argument('runs', type=Path, nargs='*')
    args = cli.parse_args()
    if args.verify and not args.runs:
        cli.error('Supply retained runs for --verify')
    for run in args.runs:
        file, report = record(run.resolve())
        if args.verify:
            assert load(file) == report, file
        else:
            ARCHIVE.mkdir(exist_ok=True, parents=True)
            with file.open('x', encoding='utf-8') as f:
                json.dump(report, f, indent=2, ensure_ascii=False)
                f.write('\n')
        print(file.stem, [r['final_score'] for r in report['rounds']], 'raw OK', flush=True)
    if not args.runs:
        files = sorted(ARCHIVE.glob('r12_*.json'))
        assert files
        hashes = {}
        for file in files:
            report = load(file)
            check(report)
            key = report['source']
            pair = report['archive_sha256'], report['files']
            assert hashes.setdefault(key, pair) == pair
            print(file.stem, [r['final_score'] for r in report['rounds']], 'compact OK')
