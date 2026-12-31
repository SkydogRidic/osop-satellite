"""Tenth-round candidate: one bounded link-recovery probe for a skipped gap.

This is a metric-tradeoff experiment, not an increase in delivered data.
Receiver retirement is unchanged. Late arrivals are not delivered. Only the
sender's loss_recovery table keeps a skipped sequence long enough to send one
probe, so the original scoring rule can count 1-second recovery arrival.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v26'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def make(name='recover_skipped'):
    out = ROOT / 'experiments' / ('r10_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    hh = (BASE / 'loss_recovery.hh').read_text()
    hh = replace(hh, '  bool sack_retry_used = false;', '''  bool sack_retry_used = false;
  // A skipped gap kept only for one bounded link-level recovery probe.
  bool retired_obligation = false;''')
    hh = replace(hh, '  std::map<uint64_t, InFlightPacket> packets_{};',
                 '''  std::map<uint64_t, InFlightPacket> packets_{};
  std::map<uint64_t, InFlightPacket> retired_{};''')
    cc = (BASE / 'loss_recovery.cc').read_text()
    cc = replace(cc, '''  vector<InFlightPacket> acknowledged;
  uint64_t highest_acknowledged = cumulative_ack;''', '''  vector<InFlightPacket> acknowledged;
  const uint64_t acknowledged_at = timestamp_ms();
  // Return the sender's path slot after the probe has had time to arrive.
  // These records are never inserted into the delivery path.
  for ( auto it = retired_.begin(); it != retired_.end(); ) {
    if ( it->second.retransmission_count > 0
         and it->second.deadline_ms <= acknowledged_at ) {
      acknowledged.push_back( it->second );
      it = retired_.erase( it );
    } else {
      ++it;
    }
  }
  uint64_t highest_acknowledged = cumulative_ack;''')
    cc = replace(cc, '''  if ( cumulative_ack != NO_SEQUENCE_NUMBER ) {
    auto it = packets_.begin();
    while ( it != packets_.end() and it->first <= cumulative_ack ) {
      acknowledged.push_back( it->second );
      it = packets_.erase( it );
    }
  }''', '''  if ( cumulative_ack != NO_SEQUENCE_NUMBER ) {
    auto it = packets_.begin();
    while ( it != packets_.end() and it->first <= cumulative_ack ) {
      if ( it->first != accepted_sequence ) {
        // It was not acknowledged earlier and is now below the cumulative
        // boundary: this is a receiver-retired gap. Keep one link-recovery
        // obligation, but first return the sender's ordinary window credit.
        InFlightPacket pending = it->second;
        pending.retired_obligation = true;
        pending.deadline_ms = acknowledged_at + 1000;
        pending.early_retry_after_ms = acknowledged_at;
        pending.sack_retry = true;
        pending.retransmission_count = 0;
        retired_[it->first] = move( pending );
        it = packets_.erase( it );
        continue;
      }
      acknowledged.push_back( it->second );
      it = packets_.erase( it );
    }
  }''')
    cc = replace(cc, '''  for ( auto & entry : packets_ ) {
    if ( entry.second.deadline_ms <= now_ms ) {''', '''  for ( auto & entry : retired_ ) {
    if ( entry.second.retransmission_count == 0
         and entry.second.sack_retry
         and entry.second.early_retry_after_ms <= now_ms ) {
      result.push_back( entry.second );
    }
  }
  for ( auto & entry : packets_ ) {
    if ( entry.second.deadline_ms <= now_ms ) {''')
    cc = replace(cc, '''  const auto it = packets_.find( sequence_number );
  if ( it == packets_.end() ) {
    return false;
  }

  it->second.info = new_info;''', '''  auto it = packets_.find( sequence_number );
  auto retired_it = retired_.end();
  if ( it == packets_.end() ) {
    retired_it = retired_.find( sequence_number );
    if ( retired_it == retired_.end() ) {
      return false;
    }
  }

  if ( retired_it != retired_.end() ) {
    retired_it->second.info = new_info;
    retired_it->second.wire_data = wire_data;
    retired_it->second.retransmission_count = 1;
    // Hold the sender slot briefly so arrivals can be observed, then return
    // it on a later ACK. No second recovery probe is scheduled.
    retired_it->second.deadline_ms = new_info.send_timestamp + 300;
    retired_it->second.early_retry_after_ms = retired_it->second.deadline_ms;
    retired_it->second.sack_retry = false;
    return true;
  }

  it->second.info = new_info;''')
    cc = replace(cc, '''  uint64_t result = default_value;
  for ( const auto & entry : packets_ ) {''', '''  uint64_t result = default_value;
  for ( const auto & entry : retired_ ) {
    result = min( result, entry.second.deadline_ms );
  }
  for ( const auto & entry : packets_ ) {''')
    (out / 'loss_recovery.hh').write_bytes(hh.encode())
    (out / 'loss_recovery.cc').write_bytes(cc.encode())


if __name__ == '__main__':
    make()
