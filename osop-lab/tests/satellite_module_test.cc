#include <cassert>
#include <iostream>
#include <vector>

#include "loss_recovery.hh"
#include "scheduler.hh"

int main()
{
  Scheduler scheduler;
  PacketInfo packet;
  std::vector<PathState> paths( 2 );
  paths[ 0 ].path_id = 0;
  paths[ 0 ].in_flight_packets = 10;
  paths[ 0 ].rtt_ms = 30;
  paths[ 1 ].path_id = 1;
  paths[ 1 ].in_flight_packets = 1;
  paths[ 1 ].rtt_ms = 90;
  paths[ 0 ].congestion_window = paths[ 1 ].congestion_window = 20;
  assert( scheduler.choose_path( packet, paths ) == 1 );
  paths[ 1 ].congestion_window = 1;
  assert( scheduler.choose_path( packet, paths ) == 0 );
  paths[ 1 ].congestion_window = 20;

  paths[ 1 ].available = false;
  assert( scheduler.choose_path( packet, paths ) == 0 );
  paths[ 0 ].available = false;
  assert( scheduler.choose_path( packet, paths ) == NO_PATH );
  packet.retransmission = true;
  assert( scheduler.choose_path( packet, paths ) == NO_PATH );
  paths[ 1 ].available = true;
  assert( scheduler.choose_path( packet, paths ) == 1 );
  paths[ 1 ].congestion_window = paths[ 1 ].in_flight_packets;
  assert( scheduler.choose_path( packet, paths ) == NO_PATH );
  packet.path_id = 1; // a same-path retransmission already owns a slot
  assert( scheduler.choose_path( packet, paths ) == 1 );

  LossRecovery recovery;
  PacketInfo original;
  original.sequence_number = 7;
  original.transmission_id = 1;
  original.path_id = 0;
  original.send_timestamp = 100;
  recovery.remember( original, "old", 50 );

  PacketInfo retransmission = original;
  retransmission.transmission_id = 2;
  retransmission.path_id = 1;
  retransmission.send_timestamp = 200;
  retransmission.retransmission = true;
  assert( recovery.mark_retransmitted( 7, retransmission, "new", 100 ) );
  const auto expired = recovery.expired( 299 );
  assert( expired.empty() );
  const auto expired_later = recovery.expired( 300 );
  assert( expired_later.size() == 1 );
  assert( expired_later[ 0 ].info.path_id == 1 );
  assert( expired_later[ 0 ].info.transmission_id == 2 );

  std::cout << "satellite module tests passed" << std::endl;
  return 0;
}
