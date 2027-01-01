#include <algorithm>
#include <cmath>
#include <utility>

#include "loss_recovery.hh"
#include "timestamp.hh"

using namespace std;

namespace {
constexpr unsigned int SACK_EVIDENCE_THRESHOLD = 2;
constexpr unsigned int RTO_BATCH_LIMIT = 28;
constexpr uint64_t RTO_DEFER_MS = 12;
}

void LossRecovery::sync_clock( const uint64_t now )
{
  // timestamp_ms() can step backwards. Preserve time remaining, not the
  // old wall-clock deadline. Never change the wire or echoed timestamps.
  if ( now < last_tick_ ) {
    const auto shift = last_tick_ - now;
    const auto rebase = [shift]( uint64_t t ) { return t > shift ? t - shift : 0; };
    for ( auto & entry : packets_ ) {
      auto & p = entry.second;
      p.deadline_ms = rebase( p.deadline_ms );
      p.early_retry_after_ms = rebase( p.early_retry_after_ms );
    }
    for ( auto & release : releases_ ) {
      release.first = rebase( release.first );
    }
    for ( auto & t : direct_ ) { t = rebase( t ); }
    for ( auto & t : next_cover_ ) { t = rebase( t ); }
  }
  last_tick_ = now;
}

uint64_t LossRecovery::early_retry_delay( const uint16_t path_id,
                                          const uint64_t rto_ms ) const
{
  const auto estimate = path_rtt_ms_.find( path_id );
  if ( estimate == path_rtt_ms_.end() ) {
    return rto_ms;
  }

  // Allow a small margin for queueing and scheduling above the measured
  // round trip. Keep the ordinary deadline in charge when that margin would
  // make the early probe later than the RTO.
  uint64_t delay = static_cast<uint64_t>(
    ceil( 1.25 * estimate->second + 10.0 ) );
  delay = max<uint64_t>( 1, delay );
  if ( rto_ms > 0 ) {
    delay = min<uint64_t>( delay, rto_ms - 1 );
  }
  return delay;
}

void LossRecovery::remember( const PacketInfo & info,
                             const string & wire_data,
                             const uint64_t rto_ms )
{
  sync_clock( info.send_timestamp );
  InFlightPacket packet;
  packet.info = info;
  packet.wire_data = wire_data;
  packet.deadline_ms = info.send_timestamp + rto_ms;
  packet.retransmission_count = 0;
  packet.early_retry_after_ms =
    info.send_timestamp + early_retry_delay( info.path_id, rto_ms );
  // A liveness probe is also real application data. If this path has not
  // returned a direct original in an RTO, protect one fresh probe before
  // the working path advances past it. Never resurrect a retired sequence.
  const auto p = info.path_id;
  const auto now = info.send_timestamp;
  if ( p < 2 and direct_[p] and now >= direct_[p] + max<uint64_t>( 100, rto_ms )
       and direct_[1 - p] and now - direct_[1 - p] <= 10 and now >= next_cover_[p] ) {
    packet.protect_probe = true;
    next_cover_[p] = now + 50;
  }
  packets_[ info.sequence_number ] = move( packet );
}

vector<InFlightPacket> LossRecovery::acknowledge_cumulative(
    const uint64_t cumulative_ack,
    const uint64_t selective_ack_bitmap,
    const uint64_t accepted_sequence )
{
  vector<InFlightPacket> acknowledged;
  uint64_t highest_acknowledged = cumulative_ack;
  unsigned int new_evidence = 0;
  const uint64_t now = timestamp_ms();
  sync_clock( now );
  const auto echo = echo_wait_.find( accepted_sequence );
  if ( echo != echo_wait_.end() ) {
    direct_[1] = now; // Only original B packets enter echo_wait_.
    acknowledged.push_back( move( echo->second ) );
    echo_wait_.erase( echo );
  }
  // Bound waiting for a direct echo. No packet in this queue is eligible
  // for retry. A skipped sequence may never generate its own direct ACK.
  while ( not releases_.empty() and releases_.front().first <= now ) {
    const auto it = echo_wait_.find( releases_.front().second );
    if ( it != echo_wait_.end() ) {
      acknowledged.push_back( move( it->second ) );
      echo_wait_.erase( it );
    }
    releases_.pop_front();
  }
  const auto finish = [&]( InFlightPacket & packet, const bool positive ) {
    const auto & info = packet.info;
    const auto seq = info.sequence_number;
    // A direct echo or a set SACK bit identifies an actual received
    // packet. A cumulative boundary alone may include abandoned data.
    if ( positive and not info.retransmission and info.path_id < 2 ) {
      confirmed_[info.path_id] = max( confirmed_[info.path_id], seq );
      if ( seq == accepted_sequence ) { direct_[info.path_id] = now; }
    }
    if ( info.path_id == 1 and not info.retransmission
         and seq != accepted_sequence and echo_wait_.size() < 512 ) {
      releases_.emplace_back( now + 110, seq );
      echo_wait_.emplace( seq, move( packet ) );
    } else {
      acknowledged.push_back( move( packet ) );
    }
  };

  // The accepted sequence is the packet that triggered this ACK. Its age is
  // a usable per-path RTT sample, unlike packets buffered for a long gap.
  if ( accepted_sequence != NO_SEQUENCE_NUMBER ) {
    const auto triggering = packets_.find( accepted_sequence );
    if ( triggering != packets_.end()
         and not triggering->second.info.retransmission ) {
      const uint64_t sent = triggering->second.info.send_timestamp;
      if ( now >= sent ) {
        const double sample = static_cast<double>( now - sent );
        const auto estimate =
          path_rtt_ms_.find( triggering->second.info.path_id );
        if ( estimate == path_rtt_ms_.end() ) {
          path_rtt_ms_[ triggering->second.info.path_id ] = sample;
        } else {
          estimate->second = 0.75 * estimate->second + 0.25 * sample;
        }
      }
    }
  }

  if ( cumulative_ack != NO_SEQUENCE_NUMBER ) {
    auto it = packets_.begin();
    while ( it != packets_.end() and it->first <= cumulative_ack ) {
      finish( it->second, it->first == accepted_sequence );
      it = packets_.erase( it );
    }
  }

  for ( unsigned int bit = 0; bit < 64; ++bit ) {
    if ( ( selective_ack_bitmap & ( uint64_t( 1 ) << bit ) ) == 0 ) {
      continue;
    }

    // No cumulative ACK yet means the bitmap starts at sequence zero.
    const uint64_t base = cumulative_ack == NO_SEQUENCE_NUMBER ? 0 : cumulative_ack + 1;
    const uint64_t sequence = base + bit;
    if ( highest_acknowledged == NO_SEQUENCE_NUMBER
         or sequence > highest_acknowledged ) {
      highest_acknowledged = sequence;
    }
    const auto it = packets_.find( sequence );
    if ( it != packets_.end() ) {
      // Count distinct newly SACKed data packets, not every set bit in each
      // repeated bitmap (RFC 6675 style SACK scoreboard progress).
      ++new_evidence;
      finish( it->second, true );
      packets_.erase( it );
    }
  }

  // A long multipath gap can put the triggering packet beyond the 64-bit bitmap.
  // The receiver echoes a sequence only if it retained or delivered that packet.
  if ( accepted_sequence != NO_SEQUENCE_NUMBER ) {
    if ( highest_acknowledged == NO_SEQUENCE_NUMBER
         or accepted_sequence > highest_acknowledged ) {
      highest_acknowledged = accepted_sequence;
    }
    const auto it = packets_.find( accepted_sequence );
    if ( it != packets_.end() ) {
      ++new_evidence;
      finish( it->second, true );
      packets_.erase( it );
    }
  }

  // Accumulate SACK evidence for the earliest remaining hole. Only that hole
  // is repaired early, which bounds the extra traffic and targets the packet
  // that is currently blocking in-order delivery.
  if ( new_evidence > 0 and highest_acknowledged != NO_SEQUENCE_NUMBER
       and not packets_.empty() ) {
    auto gap = packets_.begin();
    if ( gap->first < highest_acknowledged
         and not gap->second.sack_retry_used ) {
      gap->second.sack_evidence += new_evidence;
      if ( gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {
        gap->second.sack_retry = true;
      }
    }
  }
  // Keep the ACK clock live even if every outstanding packet was covered.
  if ( packets_.empty() and not echo_wait_.empty() ) {
    for ( auto & item : echo_wait_ ) {
      acknowledged.push_back( move( item.second ) );
    }
    echo_wait_.clear();
    releases_.clear();
  }
  return acknowledged;
}

vector<InFlightPacket> LossRecovery::expired( const uint64_t now_ms )
{
  sync_clock( now_ms );
  vector<InFlightPacket> result;
  std::map<uint16_t, unsigned int> rto_served;
  unsigned int repairs = 0;
  for ( auto & entry : packets_ ) {
    const auto & info = entry.second.info;
    if ( entry.second.protect_probe and now_ms >= info.send_timestamp
         and now_ms - info.send_timestamp <= 8 and now_ms > info.send_timestamp
         and now_ms - direct_[1 - info.path_id] <= 10 ) {
      result.push_back( entry.second );
      continue;
    }
    // On a FIFO path a later original already seen by the receiver is
    // evidence for every earlier unsatisfied original on the same path.
    // A rejected repair stays eligible until actually sent or acknowledged.
    if ( not info.retransmission and info.path_id < 2
         and entry.first < confirmed_[info.path_id] and entry.second.deadline_ms > now_ms
         and repairs < 6 ) {
      result.push_back( entry.second );
      ++repairs;
      continue;
    }
    if ( entry.second.deadline_ms <= now_ms ) {
      const uint16_t path = entry.second.info.path_id;
      unsigned int & count = rto_served[path];
      if ( count >= RTO_BATCH_LIMIT ) {
        entry.second.deadline_ms = now_ms + RTO_DEFER_MS;
        continue;
      }
      ++count;
    }
    if ( entry.second.deadline_ms <= now_ms
         or ( entry.second.sack_retry
              and entry.second.early_retry_after_ms <= now_ms ) ) {
      result.push_back( entry.second );
      // A SACK-accelerated retry is allowed once for a logical packet.
      // If that copy is lost, the ordinary deadline handles the next retry.
      if ( entry.second.deadline_ms > now_ms ) {
        entry.second.sack_retry = false;
        entry.second.sack_retry_used = true;
      }
    }
  }
  return result;
}

bool LossRecovery::mark_retransmitted( const uint64_t sequence_number,
                                       const PacketInfo & new_info,
                                       const string & wire_data,
                                       const uint64_t rto_ms )
{
  const auto it = packets_.find( sequence_number );
  if ( it == packets_.end() ) {
    return false;
  }

  sync_clock( new_info.send_timestamp );
  it->second.info = new_info;
  it->second.wire_data = wire_data;
  it->second.deadline_ms = new_info.send_timestamp + rto_ms;
  ++it->second.retransmission_count;
  it->second.sack_evidence = 0;
  it->second.sack_retry = false;
  it->second.sack_retry_used = true;
  it->second.protect_probe = false;
  // A retry must be allowed at least one full RTO to be acknowledged.
  // Half an RTO can be shorter than the path RTT and causes retry storms.
  it->second.early_retry_after_ms =
    new_info.send_timestamp + early_retry_delay( new_info.path_id, rto_ms );
  return true;
}

const InFlightPacket * LossRecovery::find( const uint64_t sequence_number ) const
{
  const auto it = packets_.find( sequence_number );
  return it == packets_.end() ? nullptr : &it->second;
}

uint64_t LossRecovery::next_deadline( const uint64_t default_value ) const
{
  // Revisit the scheduler's millisecond pacing budget even on an ACK gap.
  uint64_t result = min( default_value, timestamp_ms() + 1 );
  for ( const auto & entry : packets_ ) {
    result = min( result, entry.second.deadline_ms );
    if ( entry.second.sack_retry ) {
      result = min( result, entry.second.early_retry_after_ms );
    }
  }
  return result;
}
