"""Ninth-round screen: path-specific initial congestion window on v2.6."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v26'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def make(name, a, b):
    out = ROOT / 'experiments' / ('r9_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, '''    cwnd_ = 64.0;
    ssthresh_ = cwnd_;''', '''    cwnd_ = packet.path_id == 0 ? ''' + str(float(a)) + ''' : ''' + str(float(b)) + ''';
    ssthresh_ = cwnd_;''')
    (out / 'controller.cc').write_bytes(cc.encode())


def startup_gain(name, gain):
    out = ROOT / 'experiments' / ('r9_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, 'constexpr double STARTUP_GAIN = 1.20;',
                 'constexpr double STARTUP_GAIN = ' + gain + ';')
    (out / 'controller.cc').write_bytes(cc.encode())


if __name__ == '__main__':
    make('init96_192', 96, 192)
    make('init128_256', 128, 256)
    startup_gain('start135', '1.35')
    startup_gain('start150', '1.50')
