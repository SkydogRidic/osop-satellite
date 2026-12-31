"""Eighth-round screen: path-specific steady window targets on v2.6."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v26'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def make(name, gain_b):
    out = ROOT / 'experiments' / ('r8_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, '  const double gain = startup_ ? STARTUP_GAIN : STEADY_GAIN;',
                 '  const double gain = startup_ ? STARTUP_GAIN : ( path_id_ == 1 ? '
                 + gain_b + ' : STEADY_GAIN );')
    (out / 'controller.cc').write_bytes(cc.encode())


if __name__ == '__main__':
    for name, gain in (('bg100', '1.00'), ('bg090', '0.90'), ('bg080', '0.80')):
        make(name, gain)
