"""Check that each fourth-round ZIP, candidate and measured median agree."""
import hashlib
import json
from pathlib import Path
import statistics
import zipfile

ROOT = Path(__file__).resolve().parents[1]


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
    print(version, name, report['final_score'], 'OK')
    return folder


if __name__ == '__main__':
    releases = sorted((ROOT / 'submission').glob('satellite_v2[1-9]'))
    for release in releases:
        check(release.name.split('_')[-1])
    for p in releases[-1].glob('*.[ch][ch]'):
        for d in ('modules', 'osop-lab/datagrump'):
            assert p.read_text(encoding='utf-8') == (ROOT / d / p.name).read_text(encoding='utf-8')
