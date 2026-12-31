"""Seventh-round candidate: reset one path after a silent timeout episode.

Only controller.cc/.hh differ from the measured v2.6 snapshot. The candidate
does not alter retirement, routing, recovery table, or the scoring harness.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v26'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def make(name, factor):
    out = ROOT / 'experiments' / ('r7_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    hh = (BASE / 'controller.hh').read_text()
    hh = replace(hh, '  uint64_t guard_until_ = 0;', '''  uint64_t guard_until_ = 0;
  bool silent_reset_done_ = false;''')
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, '''  if ( ack.sequence_number_acked == NO_SEQUENCE_NUMBER or ack.newly_acked == 0 ) {
    return;
  }
''', '''  if ( ack.sequence_number_acked == NO_SEQUENCE_NUMBER or ack.newly_acked == 0 ) {
    return;
  }
  silent_reset_done_ = false;
''')
    cc = replace(cc, '''  const uint64_t normal_rtt = max<uint64_t>(
    80, static_cast<uint64_t>( srtt_ ) );
  const bool silent_path =''', '''  const uint64_t normal_rtt = max<uint64_t>(
    80, static_cast<uint64_t>( srtt_ ) );
  // A silent path could have lost its ACK stream during an outage. Do not
  // carry the pre-outage peak into the first ACK after recovery. Reset once
  // per silent episode, then let fresh delivery-rate samples grow the window.
  const bool ack_silent = last_ack_timestamp_ == 0
    or ( now > last_ack_timestamp_
         and now - last_ack_timestamp_ > 2 * normal_rtt );
  if ( ack_silent and not silent_reset_done_ ) {
    cwnd_ = max( 16.0, cwnd_ * ''' + factor + ''' );
    rate_samples_.clear();
    delivery_rate_pps_ = 0.0;
    have_rate_ = false;
    rate_start_ms_ = 0;
    rate_acked_ = 0;
    silent_reset_done_ = true;
  }
  const bool silent_path =''')
    (out / 'controller.hh').write_bytes(hh.encode())
    (out / 'controller.cc').write_bytes(cc.encode())


if __name__ == '__main__':
    make('reset75', '0.75')
    make('reset50', '0.50')
    make('reset85', '0.85')
    make('reset90', '0.90')
