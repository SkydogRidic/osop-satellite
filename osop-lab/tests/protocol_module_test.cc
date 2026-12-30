#include <cassert>
#include <cstdint>
#include <iostream>

#include "contest_message.hh"
#include "controller.hh"
#include "loss_recovery.hh"
#include "reorder.hh"

static ContestMessage make_packet( uint64_t sequence )
{
  ContestMessage packet( sequence, 1, 0, std::string( 16, 'x' ) );
  packet.header.send_timestamp = 100 + sequence;
  return packet;
}

int main()
{
  ContestMessage packet0 = make_packet( 0 );
  ContestMessage packet2 = make_packet( 2 );
  ContestMessage packet1 = make_packet( 1 );

  const ContestMessage parsed( packet0.to_string() );
  assert( parsed.is_data() );
  assert( parsed.header.sequence_number == 0 );
  assert( parsed.payload.size() == 16 );

  ReorderBuffer reorder;
  ReorderResult result = reorder.insert( packet0 );
  assert( result.delivered.size() == 1 );
  assert( result.cumulative_ack == 0 );

  result = reorder.insert( packet2 );
  assert( result.delivered.empty() );
  assert( result.buffered );
  assert( result.cumulative_ack == 0 );
  assert( ( result.selective_ack_bitmap & 2 ) != 0 );

  result = reorder.insert( packet1 );
  assert( result.delivered.size() == 2 );
  assert( result.delivered[ 0 ].header.sequence_number == 1 );
  assert( result.delivered[ 1 ].header.sequence_number == 2 );
  assert( result.cumulative_ack == 2 );

  result = reorder.insert( packet1 );
  assert( result.duplicate );
  assert( result.delivered.empty() );

  // Keep sequence zero missing while later packets arrive well past the limit.
  ReorderBuffer gap;
  for ( uint64_t n = 1; n <= 4 * MAX_REORDER_DISTANCE; ++n ) {
    const auto update = gap.insert( make_packet( n ) );
    assert( update.buffered == ( n <= MAX_REORDER_DISTANCE ) );
    assert( not update.duplicate and update.delivered.empty() );
    assert( update.cumulative_ack == NO_SEQUENCE_NUMBER );
    assert( gap.buffered_packets() <= MAX_REORDER_DISTANCE );
  }
  assert( gap.buffered_packets() == MAX_REORDER_DISTANCE );
  assert( gap.insert( make_packet( MAX_REORDER_DISTANCE ) ).duplicate );
  const auto refused = gap.insert( make_packet( UINT64_MAX - 1 ) );
  assert( not refused.buffered and not refused.duplicate );
  assert( refused.selective_ack_bitmap == UINT64_MAX - 1 );
  const auto drained = gap.insert( packet0 );
  assert( drained.delivered.size() == MAX_REORDER_DISTANCE + 1 );
  for ( size_t i = 0; i < drained.delivered.size(); ++i ) {
    assert( drained.delivered[i].header.sequence_number == i );
  }
  assert( gap.buffered_packets() == 0 and drained.selective_ack_bitmap == 0 );
  assert( gap.insert( make_packet( MAX_REORDER_DISTANCE + 1 ) ).delivered.size() == 1 );

  LossRecovery recovery;
  PacketInfo info0;
  info0.sequence_number = 0;
  info0.send_timestamp = 100;
  recovery.remember( info0, packet0.to_string(), 100 );
  PacketInfo info1 = info0;
  info1.sequence_number = 1;
  info1.send_timestamp = 110;
  recovery.remember( info1, packet1.to_string(), 100 );
  assert( recovery.outstanding() == 2 );
  // A missing initial packet must not hide sequence one from SACK.
  assert( recovery.acknowledge_cumulative( NO_SEQUENCE_NUMBER, 2 ).size() == 1 );
  assert( recovery.find( 0 ) and not recovery.find( 1 ) );
  recovery.remember( info1, packet1.to_string(), 100 );
  PacketInfo far = info1;
  far.sequence_number = 71;
  recovery.remember( far, "beyond bitmap", 100 );
  assert( recovery.acknowledge_cumulative( NO_SEQUENCE_NUMBER, 0, 71 ).size() == 1 );
  assert( recovery.acknowledge_cumulative( NO_SEQUENCE_NUMBER, 0, 71 ).empty() );
  ContestMessage echoed( 71, 103, 1, "payload" );
  echoed.transform_into_ack( NO_SEQUENCE_NUMBER, 0, 50, 2 );
  const ContestMessage ack_message( echoed.to_string() );
  assert( ack_message.is_ack() and ack_message.header.ack_bitmap == 2 );
  assert( ack_message.header.sequence_number == 71 and ack_message.header.transmission_id == 103 );
  assert( ack_message.header.ack_sequence_number == NO_SEQUENCE_NUMBER );
  assert( ack_message.payload.empty() );
  const auto acked = recovery.acknowledge_cumulative( 0, 0 );
  assert( acked.size() == 1 );
  assert( recovery.outstanding() == 1 );
  const auto expired = recovery.expired( 211 );
  assert( expired.size() == 1 );
  assert( expired[ 0 ].info.sequence_number == 1 );

  Controller controller;
  const unsigned int initial_window = controller.window_size();
  AckInfo ack;
  ack.sequence_number_acked = 0;
  ack.send_timestamp_acked = 100;
  ack.timestamp_ack_received = 200;
  controller.ack_received( ack );
  assert( controller.window_size() > initial_window );
  controller.timeout_expired( 400 );
  assert( controller.window_size() < initial_window + 2 );

  std::cout << "protocol module tests passed" << std::endl;
  return 0;
}
