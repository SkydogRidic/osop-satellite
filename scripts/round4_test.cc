// Compile against the r4_water120 overlay with the original framework headers.
#include <cassert>
#include "loss_recovery.hh"
#include "scheduler.hh"
#include "reorder.hh"
#include "timestamp.hh"

uint64_t timestamp_ms() { return 200; }

int main()
{
  LossRecovery loss;
  for ( uint64_t i = 0; i < 6; ++i ) {
    PacketInfo p;
    p.sequence_number = p.transmission_id = i;
    p.path_id = i % 2;
    p.send_timestamp = 100;
    loss.remember( p, "packet", 300 );
  }
  loss.acknowledge_cumulative( NO_SEQUENCE_NUMBER, 0, 5 );
  const auto early = loss.expired( 200 );
  assert( early.size() == 2 );
  assert( early[0].info.sequence_number == 1 and early[1].info.sequence_number == 3 );
  for ( auto p : early ) {
    assert( p.deadline_ms == 400 );
    p.info.retransmission = true;
    p.info.path_id = 0;
    p.info.send_timestamp = 200;
    assert( loss.mark_retransmitted( p.info.sequence_number, p.info, "retry", 300 ) );
  }
  loss.acknowledge_cumulative( NO_SEQUENCE_NUMBER, 0, 3 );
  assert( loss.expired( 201 ).empty() );
  loss.acknowledge_cumulative( 5, 0 );
  assert( loss.empty() );

  Scheduler scheduler;
  std::vector<PathState> paths( 2 );
  paths[0].congestion_window = 100;
  paths[0].in_flight_packets = 92;
  paths[0].rtt_ms = 60;
  paths[1].path_id = 1;
  paths[1].rtt_ms = 180;
  PacketInfo packet;
  assert( scheduler.choose_path( packet, paths ) == 1 );
  packet.retransmission = true;
  packet.path_id = 1;
  assert( scheduler.choose_path( packet, paths ) == 0 );
  paths[0].in_flight_packets = 100;
  assert( scheduler.choose_path( packet, paths ) == 1 );

  ReorderBuffer buffer;
  auto insert = [&]( uint64_t seq, uint16_t path, uint64_t sent ) {
    ContestMessage m( seq, seq, path, "ok" );
    m.header.send_timestamp = sent;
    return buffer.insert( m );
  };
  assert( insert( 1, 0, 10 ).buffered );
  assert( insert( 2, 0, 200 ).buffered );
  assert( insert( 3, 1, 129 ).buffered );
  const auto batch = insert( 4, 1, 130 );
  assert( batch.delivered.size() == 4 and batch.cumulative_ack == 4 );
  assert( insert( 0, 0, 1 ).duplicate );
  assert( insert( 4, 1, 130 ).duplicate );
}
