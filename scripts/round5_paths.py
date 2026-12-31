"""Generate fifth-round overlays from the measured v2.6 release snapshot.

Each candidate copies all eight editable files. The runner may then overlay it
on baseline/v20 without leaking a half-v2.6 control plane into the experiment.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v26'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def make(name):
    out = ROOT / 'experiments' / ('r5_' + name)
    out.mkdir(exist_ok=True)
    for p in BASE.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    return out


def same_path_evidence(name):
    """Use an arriving later first-transmission on the SAME path as the hole."""
    out = make(name)
    hh = replace((BASE / 'loss_recovery.hh').read_text(),
                 '  std::map<uint16_t, double> path_rtt_ms_{};', '''  std::map<uint16_t, double> path_rtt_ms_{};
  // Highest transmission id of a first-send that has been acknowledged for
  // each original path. A hole older than this has a same-path FIFO witness.
  std::map<uint16_t, uint64_t> path_acked_tx_{};''')
    cc = (BASE / 'loss_recovery.cc').read_text()
    cc = replace(cc, '''  // Accumulate SACK evidence for the earliest remaining hole. Only that hole
  // is repaired early, which bounds the extra traffic and targets the packet
  // that is currently blocking in-order delivery.
  if ( new_evidence > 0 and highest_acknowledged != NO_SEQUENCE_NUMBER
       and not packets_.empty() ) {''', '''  // Preserve progress by original send path, not only by logical sequence.
  // Only a first transmission proves that this path itself delivered later.
  for ( const auto & packet : acknowledged ) {
    if ( not packet.info.retransmission ) {
      auto & seen = path_acked_tx_[packet.info.path_id];
      seen = max( seen, packet.info.transmission_id );
    }
  }
  // Accumulate SACK evidence for the earliest remaining hole. Only that hole
  // is repaired early, which bounds the extra traffic and targets the packet
  // that is currently blocking in-order delivery.
  if ( new_evidence > 0 and highest_acknowledged != NO_SEQUENCE_NUMBER
       and not packets_.empty() ) {''')
    cc = replace(cc, '''      gap->second.sack_evidence += new_evidence;
      if ( gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {
        gap->second.sack_retry = true;
      }''', '''      gap->second.sack_evidence += new_evidence;
      if ( gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {
        gap->second.sack_retry = true;
      }
      // The slow path preserves order. A later first transmission on the
      // hole's own path that was already acknowledged means the hole is not
      // merely behind a faster-path packet. Repair it before its RTT deadline.
      const auto witness = path_acked_tx_.find( gap->second.info.path_id );
      if ( not gap->second.info.retransmission
           and witness != path_acked_tx_.end()
           and witness->second > gap->second.info.transmission_id ) {
        gap->second.sack_retry = true;
        gap->second.early_retry_after_ms = timestamp_ms();
      }''')
    (out / 'loss_recovery.hh').write_bytes(hh.encode())
    (out / 'loss_recovery.cc').write_bytes(cc.encode())


def persistent_early_retry(name):
    """Do not consume a SACK repair opportunity if routing declines to send."""
    out = make(name)
    cc = (BASE / 'loss_recovery.cc').read_text()
    cc = replace(cc, '''      // A SACK-accelerated retry is allowed once for a logical packet.
      // If that copy is lost, the ordinary deadline handles the next retry.
      if ( entry.second.deadline_ms > now_ms ) {
        entry.second.sack_retry = false;
        entry.second.sack_retry_used = true;
      }''', '''      // A SACK-accelerated retry is allowed once for a logical packet.
      // A scheduler refusal is not a transmission: retain the opportunity
      // until mark_retransmitted() consumes it. Back off briefly if no path
      // can currently carry the repair, then use the normal deadline fallback.
      if ( entry.second.deadline_ms > now_ms ) {
        if ( entry.second.early_retry_after_ms <= now_ms ) {
          entry.second.early_retry_after_ms = now_ms + 2;
        }
      }''')
    (out / 'loss_recovery.cc').write_bytes(cc.encode())


def both(name):
    same_path_evidence(name)
    out = ROOT / 'experiments' / ('r5_' + name)
    cc = (out / 'loss_recovery.cc').read_text()
    # The persist transformation is identical on the two bases except the
    # preceding evidence block, which is already present above.
    cc = replace(cc, '''      // A SACK-accelerated retry is allowed once for a logical packet.
      // If that copy is lost, the ordinary deadline handles the next retry.
      if ( entry.second.deadline_ms > now_ms ) {
        entry.second.sack_retry = false;
        entry.second.sack_retry_used = true;
      }''', '''      // A SACK-accelerated retry is allowed once for a logical packet.
      // A scheduler refusal is not a transmission: retain the opportunity
      // until mark_retransmitted() consumes it. Back off briefly if no path
      // can currently carry the repair, then use the normal deadline fallback.
      if ( entry.second.deadline_ms > now_ms ) {
        if ( entry.second.early_retry_after_ms <= now_ms ) {
          entry.second.early_retry_after_ms = now_ms + 2;
        }
      }''')
    (out / 'loss_recovery.cc').write_bytes(cc.encode())


def release(name, horizon):
    """Only change how long an isolated gap waits after the first later arrival."""
    out = make(name)
    cc = (BASE / 'reorder.cc').read_text()
    cc = replace(cc, 'and now - arrivals_.front().second >= milliseconds( 220 );',
                 'and now - arrivals_.front().second >= milliseconds( ' + str(horizon) + ' );')
    (out / 'reorder.cc').write_bytes(cc.encode())


def steady_gain(name, gain):
    """Keep peak-rate tracking, change only the steady window target."""
    out = make(name)
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, 'constexpr double STEADY_GAIN = 1.10;',
                 'constexpr double STEADY_GAIN = ' + gain + ';')
    (out / 'controller.cc').write_bytes(cc.encode())


def credit_pacing(name):
    """Return ACK credits smoothly instead of releasing a cumulative jump at once."""
    out = make(name)
    hh = (BASE / 'loss_recovery.hh').read_text()
    hh = replace(hh, '  std::map<uint16_t, double> path_rtt_ms_{};', '''  std::map<uint16_t, double> path_rtt_ms_{};
  // ACK credits are returned at the observed path capacity rather than all at
  // the ACK instant. This spreads the refill burst after a cumulative jump.
  std::map<uint16_t, uint64_t> path_flight_{};
  std::map<uint16_t, uint64_t> path_max_flight_{};
  std::map<uint16_t, double> next_release_ms_{};
  std::map<uint64_t, uint32_t> credit_release_{};
  uint64_t held_credits_ = 0;
  void hold_ack( const InFlightPacket & packet, uint64_t now_ms );''')
    hh = replace(hh, '  std::size_t outstanding() const { return packets_.size(); }',
                 '  std::size_t outstanding() const { return packets_.size() + held_credits_; }')
    cc = (BASE / 'loss_recovery.cc').read_text()
    cc = replace(cc, 'void LossRecovery::remember(', '''void LossRecovery::hold_ack( const InFlightPacket & packet,
                              const uint64_t now_ms )
{
  const uint16_t path = packet.info.path_id;
  auto flight = path_flight_.find( path );
  if ( flight != path_flight_.end() and flight->second > 0 ) {
    --flight->second;
  }
  const auto rtt = path_rtt_ms_.find( path );
  const auto peak = path_max_flight_.find( path );
  double rate = 2.0;
  if ( rtt != path_rtt_ms_.end() and peak != path_max_flight_.end()
       and rtt->second > 0.0 and peak->second > 0 ) {
    rate = static_cast<double>( peak->second ) * 1000.0 / rtt->second;
  }
  rate = max( 0.5, min( 12.0, rate ) );
  double & next = next_release_ms_[path];
  const double due = max( static_cast<double>( now_ms ) + 1.0, next );
  ++credit_release_[static_cast<uint64_t>( ceil( due ) )];
  ++held_credits_;
  next = due + 1.0 / rate;
}

void LossRecovery::remember(''')
    cc = replace(cc, '  packets_[ info.sequence_number ] = move( packet );', '''  packets_[ info.sequence_number ] = move( packet );
  auto & flight = path_flight_[info.path_id];
  ++flight;
  auto & peak = path_max_flight_[info.path_id];
  peak = max( peak, flight );''')
    cc = replace(cc, '  vector<InFlightPacket> acknowledged;\n  uint64_t highest_acknowledged = cumulative_ack;', '''  vector<InFlightPacket> acknowledged;
  const uint64_t acknowledged_at = timestamp_ms();
  uint64_t highest_acknowledged = cumulative_ack;''')
    cc = replace(cc, '''    while ( it != packets_.end() and it->first <= cumulative_ack ) {
      acknowledged.push_back( it->second );
      it = packets_.erase( it );
    }''', '''    while ( it != packets_.end() and it->first <= cumulative_ack ) {
      hold_ack( it->second, acknowledged_at );
      acknowledged.push_back( it->second );
      it = packets_.erase( it );
    }''')
    cc = replace(cc, '''      ++new_evidence;
      acknowledged.push_back( it->second );
      packets_.erase( it );
    }
  }

  // A long multipath gap''', '''      ++new_evidence;
      hold_ack( it->second, acknowledged_at );
      acknowledged.push_back( it->second );
      packets_.erase( it );
    }
  }

  // A long multipath gap''')
    cc = replace(cc, '''      ++new_evidence;
      acknowledged.push_back( it->second );
      packets_.erase( it );
    }
  }

  // Accumulate SACK evidence''', '''      ++new_evidence;
      hold_ack( it->second, acknowledged_at );
      acknowledged.push_back( it->second );
      packets_.erase( it );
    }
  }

  // Accumulate SACK evidence''')
    cc = replace(cc, '''vector<InFlightPacket> LossRecovery::expired( const uint64_t now_ms )
{
  vector<InFlightPacket> result;''', '''vector<InFlightPacket> LossRecovery::expired( const uint64_t now_ms )
{
  vector<InFlightPacket> result;
  // Return only credits scheduled by this time. outstanding() includes the
  // rest, so the sender cannot refill the whole ACK jump in one tight loop.
  auto credit = credit_release_.begin();
  while ( credit != credit_release_.end() and credit->first <= now_ms ) {
    held_credits_ -= min<uint64_t>( held_credits_, credit->second );
    credit = credit_release_.erase( credit );
  }''')
    cc = replace(cc, '''  it->second.info = new_info;
  it->second.wire_data = wire_data;''', '''  if ( it->second.info.path_id != new_info.path_id ) {
    auto old_flight = path_flight_.find( it->second.info.path_id );
    if ( old_flight != path_flight_.end() and old_flight->second > 0 ) {
      --old_flight->second;
    }
    auto & new_flight = path_flight_[new_info.path_id];
    ++new_flight;
    auto & new_peak = path_max_flight_[new_info.path_id];
    new_peak = max( new_peak, new_flight );
  }
  it->second.info = new_info;
  it->second.wire_data = wire_data;''')
    cc = replace(cc, '''  uint64_t result = default_value;
  for ( const auto & entry : packets_ ) {''', '''  uint64_t result = default_value;
  if ( held_credits_ > 0 and not credit_release_.empty() ) {
    result = min( result, credit_release_.begin()->first );
  }
  for ( const auto & entry : packets_ ) {''')
    (out / 'loss_recovery.hh').write_bytes(hh.encode())
    (out / 'loss_recovery.cc').write_bytes(cc.encode())


def credit_jump_pacing(name, threshold=24):
    """Pace only a large ACK batch; ordinary one-packet ACKs return instantly."""
    credit_pacing(name)
    out = ROOT / 'experiments' / ('r5_' + name)
    cc = (out / 'loss_recovery.cc').read_text()
    start = cc.index('void LossRecovery::hold_ack(')
    end = cc.index('void LossRecovery::remember(', start)
    helper = '''void LossRecovery::hold_ack( const InFlightPacket & packet,
                              const uint64_t )
{
  const uint16_t path = packet.info.path_id;
  auto flight = path_flight_.find( path );
  if ( flight != path_flight_.end() and flight->second > 0 ) {
    --flight->second;
  }
}

void LossRecovery::hold_credit( const InFlightPacket & packet,
                                const uint64_t now_ms )
{
  const uint16_t path = packet.info.path_id;
  const auto rtt = path_rtt_ms_.find( path );
  const auto peak = path_max_flight_.find( path );
  double rate = 2.0;
  if ( rtt != path_rtt_ms_.end() and peak != path_max_flight_.end()
       and rtt->second > 0.0 and peak->second > 0 ) {
    rate = static_cast<double>( peak->second ) * 1000.0 / rtt->second;
  }
  rate = max( 0.5, min( 12.0, rate ) );
  double & next = next_release_ms_[path];
  const double due = max( static_cast<double>( now_ms ) + 1.0, next );
  ++credit_release_[static_cast<uint64_t>( ceil( due ) )];
  ++held_credits_;
  next = due + 1.0 / rate;
}

'''
    cc = cc[:start] + helper + cc[end:]
    hh = (out / 'loss_recovery.hh').read_text()
    hh = replace(hh, '  void hold_ack( const InFlightPacket & packet, uint64_t now_ms );',
                 '''  void hold_ack( const InFlightPacket & packet, uint64_t now_ms );
  void hold_credit( const InFlightPacket & packet, uint64_t now_ms );''')
    # Only defer credits when multiple packets are released by the same ACK.
    cc = replace(cc, '  return acknowledged;\n}', '''  if ( acknowledged.size() >= ''' + str(threshold) + ''' ) {
    for ( const auto & packet : acknowledged ) {
      hold_credit( packet, acknowledged_at );
    }
  }
  return acknowledged;
}''')
    (out / 'loss_recovery.hh').write_bytes(hh.encode())
    (out / 'loss_recovery.cc').write_bytes(cc.encode())


def prefer_low_rtt(name):
    """Fill the low-RTT path first; use the slow path for remaining capacity."""
    out = make(name)
    cc = (BASE / 'scheduler.cc').read_text()
    cc = replace(cc, '''    const bool better_for_new =
      not packet.retransmission
      and ( selected == NO_PATH or free_slots > most_free_slots
            or ( free_slots == most_free_slots and rtt < selected_rtt ) );''', '''    const bool better_for_new =
      not packet.retransmission
      and ( selected == NO_PATH or rtt < selected_rtt
            or ( rtt == selected_rtt and free_slots > most_free_slots ) );''')
    (out / 'scheduler.cc').write_bytes(cc.encode())


def ramp_up(name, fraction, cap):
    """Ramp upward after recovery instead of jumping to a new peak target."""
    out = make(name)
    cc = (BASE / 'controller.cc').read_text()
    cc = replace(cc, '''  const double ceiling = queued_ms < 5.0 ? 1.5 * target : target;
  cwnd_ = max( 16.0, min( 4096.0, max( target, min( cwnd_, ceiling ) ) ) );''', '''  const double ceiling = queued_ms < 5.0 ? 1.5 * target : target;
  if ( not startup_ and target > cwnd_ ) {
    // A capacity recovery raises the delivery-rate estimate abruptly. Add a
    // bounded probe only while the path is not queueing; hold the window if
    // the queue budget is already used. Downward rate corrections stay fast.
    const double step = queued_ms < 5.0
      ? min( ''' + cap + ''', max( 16.0, ''' + fraction + ''' * cwnd_ ) ) : 0.0;
    cwnd_ = max( 16.0, min( 4096.0, min( target, cwnd_ + step ) ) );
  } else {
    cwnd_ = max( 16.0, min( 4096.0, max( target, min( cwnd_, ceiling ) ) ) );
  }''')
    (out / 'controller.cc').write_bytes(cc.encode())


def release_with_credit_pacing(name, horizon, pace):
    """Pair earlier gap retirement with paced return of the resulting ACK credits."""
    out = make(name)
    for fn in ('reorder.cc', 'loss_recovery.cc', 'loss_recovery.hh'):
        if fn == 'reorder.cc':
            source = ROOT / 'experiments' / ('r5_release' + str(horizon)) / fn
        else:
            source = ROOT / 'experiments' / ('r5_' + pace) / fn
        (out / fn).write_bytes(source.read_bytes())


def slow_path_release(name, horizon, lookahead=8):
    """Retire early only when the buffered continuation is on the slow path.

    The continuation's path is observed, not the missing packet's. On the
    public trace a long same-path continuation predicts the missing packet's
    original path with high accuracy; false positives only restore waiting.
    """
    out = make(name)
    cc = (BASE / 'reorder.cc').read_text()
    old = '''    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( 220 );'''
    new = ('''    bool slow_continuation = buffered_.size() >= LOOKAHEAD;
    unsigned int checked = 0;
    for ( auto it = buffered_.begin(); it != buffered_.end() and checked < LOOKAHEAD;
          ++it, ++checked ) {
      if ( it->second.header.path_id != 1 ) {
        slow_continuation = false;
        break;
      }
    }
    if ( checked < LOOKAHEAD ) {
      slow_continuation = false;
    }
    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( ''' + str(horizon) + ''' )
      and slow_continuation;''').replace('LOOKAHEAD', str(lookahead))
    cc = replace(cc, old, new)
    (out / 'reorder.cc').write_bytes(cc.encode())


if __name__ == '__main__':
    same_path_evidence('pathwitness')
    persistent_early_retry('persist')
    both('witnesspersist')
    for horizon in (60, 80, 100, 120):
        release('release' + str(horizon), horizon)
    for gain in ('1.00', '1.05', '0.95'):
        steady_gain('gain' + gain.replace('.', ''), gain)
    credit_pacing('creditpace')
    credit_jump_pacing('creditjump')
    prefer_low_rtt('rttnew')
    ramp_up('ramp15', '0.15', '96.0')
    ramp_up('ramp08', '0.08', '48.0')
    for horizon in (60, 80, 100):
        release_with_credit_pacing('r' + str(horizon) + 'pace', horizon, 'creditjump')
    for horizon in (60, 80):
        release_with_credit_pacing('r' + str(horizon) + 'paceall', horizon, 'creditpace')
    slow_path_release('slowrelease60', 60, 8)
