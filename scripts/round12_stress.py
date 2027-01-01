"""Synthetic satellite holdouts. Never use them as public or online scores.

Inputs are independently chosen within the published guide's ranges. Use the
lab's cfg parameter and absolute, private trace paths; never edit lab files.
"""
import argparse
from copy import deepcopy
import fcntl
import hashlib
import json
from pathlib import Path

from paired_satellite import TEMPLATE, compile_project, collect, diagnostics, evaluate, package, run_round
from lab import SCENARIOS


# (rate Mbps, delay ms, random loss, queue packets, dip interval, dip rate, outage)
CASES = {
    'thin': ((22, 35, .011, 57, (10, 18), 2, (36, 39)),
             (42, 96, .020, 63, (21, 29), 8, (48, 52))),
    'overlap': ((18, 34, .013, 62, (20, 26), 3, (47, 51)),
                (38, 97, .023, 54, (14, 24), 7, (33, 36))),
    'mild': ((19, 28, .007, 63, (16, 23), 3, (38, 41)),
             (41, 81, .016, 67, (11, 27), 9, (50, 53))),
}


def trace(spec, duration):
    rate, _, _, _, dip, low, outage = spec
    credit = 0
    for t in range(duration * 1000):
        sec = t // 1000
        if outage[0] <= sec < outage[1]:
            continue
        credit += low if dip[0] <= sec < dip[1] else rate
        # Mb/s times 1 ms gives kbit. A full 1500 B slot consumes 12 kbit.
        while credit >= 12:
            yield str(t) + '\n'
            credit -= 12


def config(name, root):
    cfg = deepcopy(SCENARIOS['satellite'])
    cfg['outages'] = [list(spec[-1]) for spec in CASES[name]]
    for key, spec in zip(('path_a', 'path_b'), CASES[name]):
        rate, delay, loss, slots, *_ = spec
        p = root / (key + '.trace')
        with p.open('x', encoding='ascii') as stream:
            stream.writelines(trace(spec, cfg['duration_s']))
        cfg[key].update(link_mbps=rate, delay_ms=delay, loss_rate=loss, buffer_bytes=slots * 1500,
                        uplink_file=str(p), downlink_file=str(p))
    return cfg


def measure(src, root, cases):
    root.mkdir(exist_ok=False, parents=True)
    archive, build = root / 'candidate.zip', root / 'build'
    digests = package(src, archive)
    build.mkdir()
    warnings = compile_project(build, submission=archive, template=TEMPLATE)
    if warnings:
        print(warnings, flush=True)
    for k, v in digests.items():
        assert hashlib.sha256((build / 'datagrump' / k).read_bytes()).hexdigest() == v
    for name in cases:
        d = root / name
        d.mkdir()
        cfg = config(name, d)
        seed = 310001 + list(CASES).index(name)
        errors = []
        for attempt in range(3):
            folder = d / f'{seed}-{attempt}'
            run_round(build, 'satellite', seed, folder, cfg=cfg)
            try:
                m = collect('satellite', folder, cfg=cfg)
            except ValueError as exc:
                if '链路入口记录缺失' not in str(exc) or attempt == 2:
                    raise
                errors.append(str(exc))
                continue
            break
        m['timeout_events'] = diagnostics(folder).get('timeouts')
        result = evaluate('satellite', m, cfg=cfg)
        result.update(seed=seed, attempt=attempt, metrics=m)
        report = dict(mode='synthetic-stress', case=name, cfg=cfg, spec=CASES[name], retries=errors,
                      files=digests, archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
                      rounds=[result])
        (d / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(root.name, name, result['valid'], result['final_score'], result['components'],
              'P95', m['reorder_p95_ms'], 'late', m['first_lost'] - m['recovered_1s'],
              'delivered%', round(100 * m['unique_delivery_ratio'], 3),
              'A dip wait', [round(t or 0) for t in m['reorder_p95_by_second'][slice(*CASES[name][0][4])]],
              flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('src', type=Path)
    cli.add_argument('out', type=Path)
    cli.add_argument('cases', choices=CASES, nargs='+')
    args = cli.parse_args()
    with Path('/tmp/osop-paired-satellite.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        measure(args.src.resolve(), args.out.resolve(), args.cases)
