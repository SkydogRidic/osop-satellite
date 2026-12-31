"""Check that each fourth-round ZIP, candidate and measured median agree."""
import hashlib
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import statistics
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'osop-lab'))
from lab.scoring import evaluate


def rescore():
    reports = sorted((ROOT / 'log/round4').glob('r4_*.json'))
    rounds = 0
    triples = 0
    for path in reports:
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = data['rounds']
        assert [r['seed'] for r in rows] in ([202601], [202601, 202602, 202603]), path
        for r in rows:
            result = evaluate('satellite', r['metrics'])
            assert result['valid'] and r['valid'], (path, result)
            for key in ('components', 'raw_score', 'final_score', 'max_score'):
                assert result[key] == r[key], (path, key, r['seed'])
        median = sorted(rows, key=lambda r: r['final_score'])[len(rows) // 2]
        assert all(data[key] == median[key] for key in ('final_score', 'components')), path
        rounds += len(rows)
        triples += len(rows) == 3
    print(len(reports), 'reports,', triples, 'triples,', rounds, 'rounds rescored OK')


def check(version):
    folder = ROOT / 'submission' / ('satellite_' + version)
    meta = json.loads((folder / 'version.json').read_text(encoding='utf-8'))
    name = meta['candidate']
    report = json.loads((ROOT / 'log/round4' / (name + '_full.json')).read_text(encoding='utf-8'))
    rows = report['rounds']
    assert [r['seed'] for r in rows] == [202601, 202602, 202603]
    assert all(r['valid'] for r in rows)
    scores = [r['final_score'] for r in rows]
    assert list(map(float, meta['scores'].split(','))) == scores
    assert statistics.median(scores) == report['final_score']
    assert json.loads(meta['components']) == report['components']
    files = {p.name: p for p in (ROOT / 'submission/satellite_v20').glob('*.[ch][ch]')}
    files.update({p.name: p for p in (ROOT / 'experiments' / name).glob('*.[ch][ch]')})
    with zipfile.ZipFile(folder.parent / meta['zip']) as z:
        assert sorted(z.namelist()) == sorted(meta['files']) == sorted(files)
        for fn, path in files.items():
            raw = z.read(fn)
            assert hashlib.sha256(raw).hexdigest() == meta['files'][fn]
            # Git normalizes checked-out C++ sources, not the archived bytes.
            text = raw.decode('utf-8').replace('\r\n', '\n')
            assert text == (folder / fn).read_text(encoding='utf-8') == path.read_text(encoding='utf-8')
    batches = [report]
    for suffix in ('repeat', 'zip'):
        path = ROOT / 'log/round4' / (name + '_' + suffix + '.json')
        if path.is_file():
            batches.append(json.loads(path.read_text(encoding='utf-8')))
    assert all(len(b['rounds']) == 3 for b in batches)
    medians = [b['final_score'] for b in batches]
    peak = max(r['final_score'] for b in batches for r in b['rounds'])
    mean = statistics.mean(Decimal(str(m)) for m in medians)
    print(version, name, 'medians', medians, 'mean',
          mean.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP), 'peak', peak, 'OK')
    return folder


if __name__ == '__main__':
    rescore()
    releases = [check(f'v{number}') for number in range(21, 27)]
    # v2.7 uses complete, byte-verified archives, not the round-four overlays.
    if (ROOT / 'submission/satellite_v27').exists():
        from round11_release import audit
        audit()
    else:
        for p in releases[-1].glob('*.[ch][ch]'):
            for d in ('modules', 'osop-lab/datagrump'):
                assert p.read_text(encoding='utf-8') == (ROOT / d / p.name).read_text(encoding='utf-8')
