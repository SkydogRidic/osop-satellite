#include <algorithm>
#include <utility>

#include "loss_recovery.hh"

using namespace std;

void LossRecovery::remember( const PacketInfo & info,
                             const string & wire_data,
                             const uint64_t rto_ms )
{
  InFlightPacket packet;
  packet.info = info;
  packet.wire_data = wire_data;
  packet.deadline_ms = info.send_timestamp + rto_ms;
  packet.retransmission_count = 0;
  packets_[ info.sequence_number ] = move( packet );
}

vector<InFlightPacket> LossRecovery::acknowledge_cumulative(
    const uint64_t cumulative_ack,
    const uint64_t selective_ack_bitmap,
    const uint64_t accepted_sequence )
{
  vector<InFlightPacket> acknowledged;

  if ( cumulative_ack != NO_SEQUENCE_NUMBER ) {
    auto it = packets_.begin();
    while ( it != packets_.end() and it->first <= cumulative_ack ) {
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
    const auto it = packets_.find( sequence );
    if ( it != packets_.end() ) {
      acknowledged.push_back( it->second );
      packets_.erase( it );
    }
  }

  // A long multipath gap can put the triggering packet beyond the 64-bit bitmap.
  // The receiver echoes a sequence only if it retained or delivered that packet.
  if ( accepted_sequence != NO_SEQUENCE_NUMBER ) {
    const auto it = packets_.find( accepted_sequence );
    if ( it != packets_.end() ) {
      acknowledged.push_back( it->second );
      packets_.erase( it );
    }
  }
  return acknowledged;
}

vector<InFlightPacket> LossRecovery::expired( const uint64_t now_ms )
{
  vector<InFlightPacket> result;
  for ( const auto & entry : packets_ ) {
    if ( entry.second.deadline_ms <= now_ms ) {
      result.push_back( entry.second );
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

  it->second.info = new_info;
  it->second.wire_data = wire_data;
  it->second.deadline_ms = new_info.send_timestamp + rto_ms;
  ++it->second.retransmission_count;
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
  for ( const auto & entry : packets_ ) {
    result = min( result, entry.second.deadline_ms );
  }
  return result;
}
