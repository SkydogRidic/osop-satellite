"""Serial public satellite measurements; keep the actual builds and packet logs.

Run under Linux. Each source is a directory of eight files or a final ZIP.
compile_project applies the ZIP to a private build, never to the live template.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'osop-lab'))
from lab import ROOT as TEMPLATE, SEEDS
from lab.metrics import collect
from lab.runner import compile_project, diagnostics, round_log, run_round
from lab.scoring import evaluate, summarize
from lab.submission import ALLOWED, read_sources


def package(src, dest):
    if src.is_dir():
        if {p.name for p in src.iterdir()} != ALLOWED:
            raise ValueError(f'expected exactly eight sources: {src}')
        with zipfile.ZipFile(dest, 'x') as z:
            for name in sorted(ALLOWED):
                z.writestr(zipfile.ZipInfo(name), (src / name).read_bytes(), zipfile.ZIP_DEFLATED)
    else:
        if src.suffix != '.zip':
            raise ValueError(src)
        dest.write_bytes(src.read_bytes())
    sources = read_sources(dest.name, dest.read_bytes())
    if sources.keys() != ALLOWED:
        raise ValueError('incomplete ZIP')
    return {name: hashlib.sha256(data).hexdigest() for name, data in sources.items()}


def measure(src, folder, seeds):
    folder.mkdir(parents=True, exist_ok=False)
    archive = folder / 'candidate.zip'
    files = package(src, archive)
    started = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    build = folder / 'build'
    build.mkdir()
    warnings = compile_project(build, submission=archive, template=TEMPLATE)
    if warnings:
        print(warnings, flush=True)
    for name, digest in files.items():
        if hashlib.sha256((build / 'datagrump' / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f'build mismatch: {name}')
    rows, errors = [], []
    for seed in seeds:
        for attempt in range(3):
            log = folder / f'{seed}-{attempt}'
            run_round(build, 'satellite', seed, log, window=1024)
            try:
                m = collect('satellite', log)
            except ValueError as exc:
                if '链路入口记录缺失' not in str(exc) or attempt == 2:
                    raise
                errors.append([seed, attempt, str(exc)])
                print(folder.name, errors[-1], flush=True)
                continue
            break
        m['timeout_events'] = diagnostics(log).get('timeouts')
        row = evaluate('satellite', m)
        row.update(seed=seed, attempt=attempt, metrics=m, round_log=round_log(log))
        (log / 'result.json').write_text(json.dumps(row, ensure_ascii=False, indent=1) + '\n')
        rows.append(row)
        print(folder.name, seed, row['valid'], row['final_score'], row['components'],
              {k: round(m[k], 3) for k in ('goodput_mbps', 'reorder_p95_ms', 'first_lost',
                'recovered_1s', 'delivered', 'retransmissions', 'duplicate_arrivals')}, flush=True)
    result = summarize('satellite', rows) if len(rows) == 3 else dict(
        scenario='satellite', final_score=rows[0]['final_score'], components=rows[0]['components'],
        rounds=rows, max_score=100)
    result.update(mode='public-retained', files=files, started=started, retries=errors,
                  archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    (folder / 'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=1) + '\n')
    print(folder.name, 'median', result['final_score'], flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('src', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--screen', action='store_true', help='only the first public seed')
    args = cli.parse_args()
    with (Path('/tmp') / 'osop-paired-satellite.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        measure(args.src.resolve(), args.output.resolve(), SEEDS[:1] if args.screen else SEEDS)
