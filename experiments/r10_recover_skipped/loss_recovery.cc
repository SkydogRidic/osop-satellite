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
  InFlightPacket packet;
  packet.info = info;
  packet.wire_data = wire_data;
  packet.deadline_ms = info.send_timestamp + rto_ms;
  packet.retransmission_count = 0;
  packet.early_retry_after_ms =
    info.send_timestamp + early_retry_delay( info.path_id, rto_ms );
  packets_[ info.sequence_number ] = move( packet );
}

vector<InFlightPacket> LossRecovery::acknowledge_cumulative(
    const uint64_t cumulative_ack,
    const uint64_t selective_ack_bitmap,
    const uint64_t accepted_sequence )
{
  vector<InFlightPacket> acknowledged;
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
  uint64_t highest_acknowledged = cumulative_ack;
  unsigned int new_evidence = 0;

  // The accepted sequence is the packet that triggered this ACK. Its age is
  // a usable per-path RTT sample, unlike packets buffered for a long gap.
  if ( accepted_sequence != NO_SEQUENCE_NUMBER ) {
    const auto triggering = packets_.find( accepted_sequence );
    if ( triggering != packets_.end()
         and not triggering->second.info.retransmission ) {
      const uint64_t now = timestamp_ms();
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
      acknowledged.push_back( it->second );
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
      acknowledged.push_back( it->second );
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
  return acknowledged;
}

vector<InFlightPacket> LossRecovery::expired( const uint64_t now_ms )
{
  vector<InFlightPacket> result;
  std::map<uint16_t, unsigned int> rto_served;
  for ( auto & entry : retired_ ) {
    if ( entry.second.retransmission_count == 0
         and entry.second.sack_retry
         and entry.second.early_retry_after_ms <= now_ms ) {
      result.push_back( entry.second );
    }
  }
  for ( auto & entry : packets_ ) {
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
  auto it = packets_.find( sequence_number );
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

  it->second.info = new_info;
  it->second.wire_data = wire_data;
  it->second.deadline_ms = new_info.send_timestamp + rto_ms;
  ++it->second.retransmission_count;
  it->second.sack_evidence = 0;
  it->second.sack_retry = false;
  it->second.sack_retry_used = true;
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
  uint64_t result = default_value;
  for ( const auto & entry : retired_ ) {
    result = min( result, entry.second.deadline_ms );
  }
  for ( const auto & entry : packets_ ) {
    result = min( result, entry.second.deadline_ms );
    if ( entry.second.sack_retry ) {
      result = min( result, entry.second.early_retry_after_ms );
    }
  }
  return result;
}

