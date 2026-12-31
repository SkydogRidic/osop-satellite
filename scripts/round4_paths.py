"""Generate fourth-round overlays from the immutable v2.0 submission."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'submission/satellite_v20'


def replace(text, key, value):
    assert text.count(key) == 1, key
    return text.replace(key, value)


def generate(name, reserve=0, guard=0, split=True, gain=None, probe=0, horizon=0,
             queue_ms=0, drain=False):
    out = ROOT / 'experiments' / ('r4_' + name)
    out.mkdir(exist_ok=True)
    files = {}
    if split:
        hh = (BASE / 'loss_recovery.hh').read_text()
        hh = replace(hh, '#include <map>', '#include <map>\n#include <deque>')
        files['loss_recovery.hh'] = replace(hh, '  std::map<uint16_t, double>', '''  // First transmissions only, ordered by send sequence within each path.
  std::map<uint16_t, std::deque<uint64_t>> path_order_{};
  std::map<uint16_t, double>''')
        cc = (BASE / 'loss_recovery.cc').read_text()
        cc = replace(cc, '  packets_[ info.sequence_number ] = move( packet );', '''  packets_[ info.sequence_number ] = move( packet );
  path_order_[ info.path_id ].push_back( info.sequence_number );''')
        cc = replace(cc, '  return acknowledged;', '''  // Only a direct, unambiguous echo advances a path's delivery frontier.
  // ACKs on the faster path say nothing about holes on the slower one.
  for ( auto & item : path_order_ ) {
    auto & order = item.second;
    while ( not order.empty() ) {
      const auto it = packets_.find( order.front() );
      if ( it != packets_.end() and not it->second.info.retransmission ) {
        break;
      }
      order.pop_front();
    }
  }
  return acknowledged;''')
        files['loss_recovery.cc'] = replace(cc, '      const uint64_t sent = triggering->second.info.send_timestamp;', '''      auto & order = path_order_[ triggering->second.info.path_id ];
      while ( not order.empty() and order.front() < accepted_sequence ) {
        const auto it = packets_.find( order.front() );
        order.pop_front();
        if ( it != packets_.end() and not it->second.info.retransmission
             and not it->second.sack_retry_used ) {
          it->second.sack_retry = true;
          it->second.early_retry_after_ms = now + GUARD;
        }
      }
      const uint64_t sent = triggering->second.info.send_timestamp;'''.replace('GUARD', str(guard)))
    if reserve:
        files['scheduler.cc'] = replace((BASE / 'scheduler.cc').read_text(), '    if ( reuse_slot ) {', '''    // Leave a bounded fast-path credit for repairs while both paths run.
    if ( not packet.retransmission and path.path_id == 0 and paths.size() == 2
         and paths[1].available and path.congestion_window >= 64
         and free_slots <= CREDIT ) {
      continue;
    }
    if ( reuse_slot ) {'''.replace('CREDIT', str(reserve)))
    if gain:
        files['controller.cc'] = replace((BASE / 'controller.cc').read_text(), 'startup_ ? STARTUP_GAIN : STEADY_GAIN', 'startup_ ? STARTUP_GAIN : ( path_id_ == 0 ? ' + str(gain) + ' : STEADY_GAIN )')
    if probe:
        cc = files.get('controller.cc', (BASE / 'controller.cc').read_text())
        cc = replace(cc, '    update_rtt( ack.timestamp_ack_received - ack.send_timestamp_acked );', '''    update_rtt( ack.timestamp_ack_received - ack.send_timestamp_acked );
    // Clock growth with direct ACKs, not a whole BDP step in one burst.
    // Re-open probing whenever the queue drains after a rate transition.
    if ( have_min_rtt_ and srtt_ < min_rtt_ms_ + 5.0 ) {
      const double step = srtt_ < min_rtt_ms_ + 2.0 ? PROBE_STEP : 0.125;
      cwnd_ = min( 4096.0, cwnd_ + step );
    }'''.replace('PROBE_STEP', str(probe)))
        files['controller.cc'] = replace(cc, '  cwnd_ = max( 16.0, min( 4096.0, target ) );', '''  const double ceiling = queued_ms < 5.0 ? 1.5 * target : target;
  cwnd_ = max( 16.0, min( 4096.0, max( target, min( cwnd_, ceiling ) ) ) );''')
    if queue_ms:
        cc = files['controller.cc']
        files['controller.cc'] = replace(cc, '    * gain;', '''    // Cap extra in-flight data by a queue-time budget, not a fixed BDP fraction.
    * min( gain, 1.0 + BUDGET / static_cast<double>( min_rtt_ms_ ) );'''.replace('BUDGET', str(float(queue_ms))))
    if drain:
        cc = files['controller.cc']
        files['controller.cc'] = replace(cc, '  const double ceiling =', '''  // A sharp rate drop plus a standing queue invalidates the recent peak.
  // Retain some probing room to avoid locking onto one short ACK drought.
  if ( queued_ms > 25.0 and sample_pps < 0.65 * delivery_rate_pps_ ) {
    rate_samples_.clear();
    rate_samples_.emplace_back( now_ms, sample_pps );
    cwnd_ = max( 16.0, 1.2 * sample_pps * min_rtt_ms_ / 1000.0 );
    last_control_ms_ = now_ms;
    return;
  }
  const double ceiling =''')
    if horizon:
        files['reorder.hh'] = replace((ROOT / 'baseline/v07/reorder.hh').read_text(), '  uint64_t next_expected_;', '''  uint64_t next_expected_;
  uint64_t progress_[2] = {};''')
        cc = replace((BASE / 'reorder.cc').read_text(), '#include "reorder.hh"', '#include "reorder.hh"\n#include <algorithm>')
        files['reorder.cc'] = replace(cc, '    if ( buffered_.size() < limit ) {', '''    // Both paths must have advanced beyond the head's send time. A stalled
    // path freezes the watermark, leaving the buffer limit as a fallback.
    if ( message.header.path_id < 2 ) {
      auto & latest = progress_[message.header.path_id];
      latest = max( latest, message.header.send_timestamp );
    }
    const uint64_t watermark = min( progress_[0], progress_[1] );
    const uint64_t head = buffered_.begin()->second.header.send_timestamp;
    const bool late = watermark > head and watermark - head >= HORIZON;
    if ( not late and buffered_.size() < limit ) {'''.replace('HORIZON', str(horizon)))
    assert not set(p.name for p in out.glob('*.[ch][ch]')) - files.keys()
    for fn, text in files.items():
        (out / fn).write_bytes(text.encode())


def opportunistic(name, slack):
    out = ROOT / 'experiments' / ('r4_' + name)
    out.mkdir(exist_ok=True)
    (out / 'controller.cc').write_bytes((ROOT / 'experiments/r4_drain/controller.cc').read_bytes())
    cc = replace((BASE / 'scheduler.cc').read_text(), '#include "scheduler.hh"',
                 '#include "scheduler.hh"\n#include "timestamp.hh"')
    cc = replace(cc, '  return selected;', '''  // It can be faster to wait one ACK for a fast slot than to immediately
  // reuse the slow slot. Do not reserve idle capacity or stall on silence.
  if ( packet.retransmission and paths.size() == 2 and selected == 1
       and packet.path_id == 1 and paths[0].available and paths[0].rtt_ms > 0
       and paths[1].rtt_ms > paths[0].rtt_ms + 30 ) {
    const uint64_t now = timestamp_ms();
    if ( now >= paths[0].last_ack_timestamp and now - paths[0].last_ack_timestamp <= 3
         and now >= packet.send_timestamp
         and now - packet.send_timestamp < paths[1].rtt_ms + SLACK ) {
      return NO_PATH;
    }
  }
  return selected;'''.replace('SLACK', str(slack)))
    (out / 'scheduler.cc').write_bytes(cc.encode())


def probation(name, slots, block_reuse):
    src = ROOT / 'experiments/r4_wait55'
    out = ROOT / 'experiments' / ('r4_' + name)
    out.mkdir(exist_ok=True)
    cc = replace((src / 'scheduler.cc').read_text(), '    uint64_t free_slots =', '''    // A path can reopen on a timer without evidence of actual service.
    // If its peer is still active, permit only a probe-sized flight until
    // this path starts acknowledging packets again.
    if ( paths.size() == 2 and path.path_id < 2 and path.rtt_ms > 0
         and path.last_ack_timestamp and path.in_flight_packets >= SLOTSREUSE_CONDITION ) {
      const auto & peer = paths[1 - path.path_id];
      const uint64_t now = timestamp_ms();
      if ( peer.available and now >= peer.last_ack_timestamp
           and now - peer.last_ack_timestamp <= 10
           and now > path.last_ack_timestamp + path.rtt_ms ) {
        continue;
      }
    }

    uint64_t free_slots ='''.replace('SLOTS', str(slots)).replace('REUSE_CONDITION',
                     '' if block_reuse else ' and not reuse_slot'))
    (out / 'controller.cc').write_bytes((src / 'controller.cc').read_bytes())
    (out / 'scheduler.cc').write_bytes(cc.encode())


def playout(name, horizon, parent='r4_wait55'):
    src = ROOT / 'experiments' / parent
    out = ROOT / 'experiments' / ('r4_' + name)
    out.mkdir(exist_ok=True)
    hh = replace((ROOT / 'baseline/v07/reorder.hh').read_text(), '#include <map>',
                 '#include <map>\n#include <chrono>\n#include <deque>\n#include <utility>')
    hh = replace(hh, '  uint64_t next_expected_;', '''  using Clock = std::chrono::steady_clock;
  std::deque<std::pair<uint64_t, Clock::time_point>> arrivals_{};
  Clock::time_point recent_[2]{};
  Clock::time_point last_skip_{};
  uint64_t next_expected_;''')
    cc = replace((BASE / 'reorder.cc').read_text(), '    if ( buffered_.size() < limit ) {', '''    // Only age packets actually waiting here. The sender timestamp changes on
    // retries, and the two paths can have very different propagation times.
    using std::chrono::milliseconds;
    const auto now = Clock::now();
    if ( message.header.path_id < 2 ) {
      recent_[message.header.path_id] = now;
    }
    while ( not arrivals_.empty() and arrivals_.front().first < next_expected_ ) {
      arrivals_.pop_front();
    }
    arrivals_.emplace_back( sequence, now );
    // Keep full recovery space during outages/burst losses. Only release an
    // isolated hole when both links are active and the oldest packet is late.
    const bool isolated = buffered_.begin()->first == next_expected_ + 1;
    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( HORIZON );
    if ( not late and buffered_.size() < limit ) {'''.replace('HORIZON', str(horizon)))
    cc = replace(cc, '    next_expected_ = buffered_.begin()->first;',
                 '    last_skip_ = now;\n    next_expected_ = buffered_.begin()->first;')
    (out / 'reorder.hh').write_bytes(hh.encode())
    (out / 'reorder.cc').write_bytes(cc.encode())
    for fn in ('controller.cc', 'scheduler.cc'):
        (out / fn).write_bytes((src / fn).read_bytes())


def live_peer(name, freshness, horizon=220, slots=4):
    playout(name, horizon, 'r4_probeflight')
    path = ROOT / 'experiments' / ('r4_' + name) / 'scheduler.cc'
    cc = replace(path.read_text(), 'now - peer.last_ack_timestamp <= 10',
                 'now - peer.last_ack_timestamp <= ' + freshness)
    cc = replace(cc, 'path.in_flight_packets >= 4', 'path.in_flight_packets >= ' + str(slots))
    path.write_bytes(cc.encode())


def paced_release(name, horizon, cooldown, split=False):
    live_peer(name, 'peer.rtt_ms', horizon=horizon, slots=12)
    out = ROOT / 'experiments' / ('r4_' + name)
    cc = (out / 'reorder.cc').read_text()
    cc = replace(cc, 'now - last_skip_ >= milliseconds( 12 )',
                 'now - last_skip_ >= milliseconds( ' + str(cooldown) + ' )')
    (out / 'reorder.cc').write_bytes(cc.encode())
    if split:
        for fn in ('loss_recovery.cc', 'loss_recovery.hh'):
            (out / fn).write_bytes((ROOT / 'experiments/r4_split' / fn).read_bytes())


def repair_guard(name, factor, horizon=220, fast_only=False, bound=False):
    playout(name, horizon, 'r4_probeflight')
    out = ROOT / 'experiments' / ('r4_' + name)
    hh = replace((BASE / 'controller.hh').read_text(), '  bool startup_ = true;', '''  bool startup_ = true;
  uint64_t crossing_epoch_ = 0;
  unsigned int crossings_ = 0;
  uint64_t guard_until_ = 0;''')
    cc = replace((out / 'controller.cc').read_text(), '  ++sent_attempts_;', '''  ++sent_attempts_;
  // A concentrated wave of migrated retries can temporarily occupy the
  // surviving queue. Isolated reinjections do not trigger this guard.
  if ( packet.retransmission and packet.crossed_paths and have_min_rtt_ ) {
    if ( packet.send_timestamp >= crossing_epoch_ + min_rtt_ms_ ) {
      crossing_epoch_ = packet.send_timestamp;
      crossings_ = 0;
    }
    if ( ++crossings_ >= 12 ) {
      guard_until_ = packet.send_timestamp + 4 * min_rtt_ms_;
    }
  }''')
    cc = replace(cc, '  return static_cast<unsigned int>( max<uint64_t>( MIN_RTO_MS, rto_ms_ ) );', '''  uint64_t floor = MIN_RTO_MS;
  if ( guard_until_ and timestamp_ms() < guard_until_ ) {
    floor = min<uint64_t>( MAX_RTO_MS, min_rtt_ms_ * FACTOR / 100 );
  }
  return static_cast<unsigned int>( max<uint64_t>( floor, rto_ms_ ) );'''.replace('FACTOR', str(factor)))
    if fast_only:
        cc = replace(cc, 'if ( packet.retransmission and packet.crossed_paths',
                     'if ( path_id_ == 0 and packet.retransmission and packet.crossed_paths')
    if bound:
        cc = replace(cc, '  const double ceiling = queued_ms < 5.0 ? 1.5 * target : target;', '''  // During reinjection, do not let a compressed ACK train inflate the
  // previously working window by more than a small burst in a single epoch.
  if ( now_ms < guard_until_ and target > cwnd_ ) {
    cwnd_ = min( cwnd_ + 6.0, target );
    last_control_ms_ = now_ms;
    return;
  }
  const double ceiling = queued_ms < 5.0 ? 1.5 * target : target;''')
    (out / 'controller.cc').write_bytes(cc.encode())
    (out / 'controller.hh').write_bytes(hh.encode())


def indexed(name, parent):
    src = ROOT / 'experiments' / parent
    out = ROOT / 'experiments' / ('r4_' + name)
    out.mkdir(exist_ok=True)
    for p in src.glob('*.[ch][ch]'):
        (out / p.name).write_bytes(p.read_bytes())
    hh = replace((BASE / 'loss_recovery.hh').read_text(), '#include <map>',
                 '#include <map>\n#include <set>\n#include <utility>')
    hh = replace(hh, '  std::map<uint16_t, double> path_rtt_ms_{};', '''  std::map<uint16_t, double> path_rtt_ms_{};
  // Exactly one timer for each outstanding sequence, including early SACKs.
  std::set<std::pair<uint64_t, uint64_t>> timers_{};''')
    cc = replace((BASE / 'loss_recovery.cc').read_text(), 'constexpr uint64_t RTO_DEFER_MS = 12;', '''constexpr uint64_t RTO_DEFER_MS = 12;

pair<uint64_t, uint64_t> timer_key( const InFlightPacket & packet )
{
  const auto due = packet.sack_retry
    ? min( packet.deadline_ms, packet.early_retry_after_ms ) : packet.deadline_ms;
  return { due, packet.info.sequence_number };
}''')
    cc = replace(cc, '  packets_[ info.sequence_number ] = move( packet );', '''  const auto old = packets_.find( info.sequence_number );
  if ( old != packets_.end() ) {
    timers_.erase( timer_key( old->second ) );
  }
  timers_.insert( timer_key( packet ) );
  packets_[ info.sequence_number ] = move( packet );''')
    assert cc.count('      acknowledged.push_back( it->second );') == 3
    cc = cc.replace('      acknowledged.push_back( it->second );', '''      timers_.erase( timer_key( it->second ) );
      acknowledged.push_back( it->second );''')
    cc = replace(cc, '''      if ( gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {
        gap->second.sack_retry = true;''', '''      if ( not gap->second.sack_retry and gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {
        timers_.erase( timer_key( gap->second ) );
        gap->second.sack_retry = true;
        timers_.insert( timer_key( gap->second ) );''')
    cc = replace(cc, '  vector<InFlightPacket> result;', '''  vector<InFlightPacket> result;
  if ( timers_.empty() or timers_.begin()->first > now_ms ) {
    return result;
  }
  // On actual expiry retain the original sequence order and path quotas.''')
    cc = replace(cc, '        entry.second.deadline_ms = now_ms + RTO_DEFER_MS;', '''        timers_.erase( timer_key( entry.second ) );
        entry.second.deadline_ms = now_ms + RTO_DEFER_MS;
        timers_.insert( timer_key( entry.second ) );''')
    cc = replace(cc, '        entry.second.sack_retry = false;', '''        timers_.erase( timer_key( entry.second ) );
        entry.second.sack_retry = false;
        timers_.insert( timer_key( entry.second ) );''')
    cc = replace(cc, '  it->second.info = new_info;', '''  timers_.erase( timer_key( it->second ) );
  it->second.info = new_info;''')
    cc = replace(cc, '  return true;', '  timers_.insert( timer_key( it->second ) );\n  return true;')
    cc = cc[:cc.index('  uint64_t result = default_value;')] + '''  return timers_.empty() ? default_value : min( default_value, timers_.begin()->first );
}
'''
    (out / 'loss_recovery.cc').write_bytes(cc.encode())
    (out / 'loss_recovery.hh').write_bytes(hh.encode())


def restart():
    src = ROOT / 'experiments/r4_rxclock'
    out = ROOT / 'experiments/r4_restart'
    out.mkdir(exist_ok=True)
    hh = replace((src / 'controller.hh').read_text(), '  double previous_queue_',
                 '  uint64_t last_direct_ = 0;\n  double previous_queue_')
    cc = replace((src / 'controller.cc').read_text(), '  if ( ack.recv_timestamp_valid ) {',
                 '  last_direct_ = ack.timestamp_ack_received;\n  if ( ack.recv_timestamp_valid ) {')
    cc = replace(cc, '  const double budget = congested ? 2.0 : 8.0;', '''  if ( congested and instant < 0.7 * rate_ ) {
    rate_ = instant;
    window_ = max( 16.0, min( window_, 1.2 * rate_ * base_ ) );
  }
  const double budget = congested ? 2.0 : 5.0;''')
    cc = replace(cc, 'void Controller::timeout_expired( uint64_t )\n{', '''void Controller::timeout_expired( const uint64_t now )
{
  // On prolonged silence discard the path model, but do not penalize an
  // isolated loss while other direct acknowledgments are still flowing.
  if ( last_direct_ and now > last_direct_ and now - last_direct_ > 0.5 * base_ ) {
    start_rx_ = NO_TIMESTAMP;
    rate_ = 0;
    window_ = target_ = min( 64.0, window_ );
  }''')
    (out / 'controller.cc').write_bytes(cc.encode())
    (out / 'controller.hh').write_bytes(hh.encode())


if __name__ == '__main__':
    restart()
    generate('split')
    generate('credit', reserve=8, split=False, gain=1.17)
    generate('split8', reserve=8, gain=1.17)
    generate('split16', reserve=16, gain=1.24, guard=2)
    generate('probe', split=False, probe=0.5)
    generate('spurt', reserve=8, gain=1.17, probe=0.5)
    generate('water120', reserve=8, gain=1.17, probe=0.5, horizon=120)
    generate('water90', reserve=8, gain=1.17, probe=0.5, horizon=90)
    generate('q8', split=False, probe=0.5, queue_ms=8)
    generate('q8slot', split=False, probe=0.5, queue_ms=8, reserve=2)
    generate('drain', split=False, probe=0.5, drain=True)
    generate('q8drain', split=False, probe=0.5, queue_ms=8, drain=True)
    opportunistic('wait32', 32)
    opportunistic('wait55', 55)
    probation('probeflight', 4, True)
    probation('warmflight', 24, False)
    playout('play185', 185)
    playout('play220', 220)
    playout('combo220', 220, 'r4_probeflight')
    live_peer('livehalf', 'peer.rtt_ms / 2')
    live_peer('liveone', 'peer.rtt_ms')
    live_peer('live12', 'peer.rtt_ms', slots=12)
    paced_release('pace175', 175, 4)
    paced_release('pace195', 195, 4)
    paced_release('pace155', 155, 2)
    paced_release('fast175', 175, 4, split=True)
    repair_guard('wave180', 180)
    repair_guard('wave155', 155)
    repair_guard('waveA', 180, fast_only=True)
    repair_guard('waveA205', 180, horizon=205, fast_only=True)
    repair_guard('waveBound', 180, bound=True)
    indexed('index25', 'r4_combo220')
    indexed('index26', 'r4_wave180')
