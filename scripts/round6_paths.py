"""Sixth-round candidates from the measured v2.6 snapshot.

Focus: burst-arriving ACKs are not instantaneous capacity. Keep one variable
per candidate and do not change retirement or routing in this screen.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v26'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def make(name):
    out = ROOT / 'experiments' / ('r6_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    return out


def ack_batch(name, per_timestamp_cap):
    """Commit delivery-rate accounting once per ACK timestamp, with a cap.

    Several logical packets in one cumulative jump are one compressed ACK
    event, not evidence that the bottleneck suddenly delivered hundreds of
    packets in an instant. RTT and congestion responses stay unchanged.
    """
    out = make(name)
    hh = (BASE / 'controller.hh').read_text()
    hh = replace(hh, '  uint64_t crossing_epoch_ = 0;', '''  uint64_t crossing_epoch_ = 0;
  uint64_t ack_epoch_timestamp_ = 0;
  unsigned int ack_epoch_count_ = 0;''')
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, '''  if ( ack.sequence_number_acked == NO_SEQUENCE_NUMBER or ack.newly_acked == 0 ) {
    return;
  }
''', '''  if ( ack.sequence_number_acked == NO_SEQUENCE_NUMBER or ack.newly_acked == 0 ) {
    return;
  }

  // Packets released by the same ACK share one receive timestamp. Commit
  // that epoch once, and cap what a compressed batch may contribute to the
  // delivery-rate estimate. Normal ACKs (a few packets per millisecond) are
  // unaffected; RTT samples and window responses still run per packet below.
  if ( ack.timestamp_ack_received != ack_epoch_timestamp_ ) {
    if ( ack_epoch_timestamp_ != 0 ) {
      rate_acked_ += min<unsigned int>( ack_epoch_count_, ''' + str(per_timestamp_cap) + ''' );
    }
    ack_epoch_timestamp_ = ack.timestamp_ack_received;
    ack_epoch_count_ = 0;
  }
  ++ack_epoch_count_;
''')
    cc = replace(cc, '  rate_acked_ += newly_acked;\n  if ( rate_start_ms_ == 0 ) {', '  if ( rate_start_ms_ == 0 ) {')
    (out / 'controller.hh').write_bytes(hh.encode())
    (out / 'controller.cc').write_bytes(cc.encode())


def range_release(name, horizon):
    """Retire every missing run before the oldest buffered packet on a deadline.

    v2.6 only retired an isolated hole, so burst losses held the whole suffix
    until recovery. Keep the same bounded buffer and active-path guard, but
    let the head move over a block once that oldest block packet has waited
    `horizon` ms behind the missing prefix.
    """
    out = make(name)
    cc = (BASE / 'reorder.cc').read_text()
    old = '''    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( 220 );'''
    new = '''    const bool any_active = now - recent_[0] <= milliseconds( 20 )
      or now - recent_[1] <= milliseconds( 20 );
    const bool late = any_active and buffered_.size() >= 128
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( ''' + str(horizon) + ''' );'''
    cc = replace(cc, old, new)
    (out / 'reorder.cc').write_bytes(cc.encode())


def b_tail_release(name, horizon):
    """Early release when the immediate successor of the gap arrived on B.

    B preserves transmission order. If h+1 was sent on B after missing h and
    already arrived, h cannot still be a normal in-flight B packet. The same
    path's earlier packet would have passed it. This uses only arrival order
    and the observed header path of the lowest buffered packet.
    """
    out = make(name)
    cc = (BASE / 'reorder.cc').read_text()
    old = '''    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( 220 );'''
    new = '''    const bool any_active = now - recent_[0] <= milliseconds( 20 )
      or now - recent_[1] <= milliseconds( 20 );
    const bool successor_on_slow = buffered_.begin()->second.header.path_id == 1;
    const bool late = isolated and buffered_.size() >= 128
      and any_active and successor_on_slow
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( ''' + str(horizon) + ''' );'''
    cc = replace(cc, old, new)
    (out / 'reorder.cc').write_bytes(cc.encode())


def steady_gain(name, gain):
    out = make(name)
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, 'constexpr double STEADY_GAIN = 1.10;',
                 'constexpr double STEADY_GAIN = ' + gain + ';')
    (out / 'controller.cc').write_bytes(cc.encode())


if __name__ == '__main__':
    for cap in (4, 16, 32):
        ack_batch('ackbatch' + str(cap), cap)
    for horizon in (100, 140, 180, 220):
        range_release('range' + str(horizon), horizon)
    for horizon in (40, 60, 80):
        b_tail_release('btail' + str(horizon), horizon)
    for gain in ('1.15', '1.20', '1.25'):
        steady_gain('gain' + gain.replace('.', ''), gain)
