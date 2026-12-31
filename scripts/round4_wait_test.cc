// Link with the v2.4 scheduler, not the reserve-credit variant.
#include <cassert>
#include "scheduler.hh"
#include "timestamp.hh"

uint64_t timestamp_ms() { return 1000; }

int main()
{
  Scheduler scheduler;
  std::vector<PathState> paths( 2 );
  paths[0].path_id = 0;
  paths[0].rtt_ms = 60;
  paths[0].last_ack_timestamp = 997;
  paths[0].in_flight_packets = 1;
  paths[1].path_id = 1;
  paths[1].rtt_ms = 180;
  paths[1].in_flight_packets = 1;
  PacketInfo p;
  p.path_id = 1;
  p.retransmission = true;
  p.send_timestamp = 766;
  assert( scheduler.choose_path( p, paths ) == NO_PATH );
  paths[0].in_flight_packets = 0;
  assert( scheduler.choose_path( p, paths ) == 0 );
  paths[0].in_flight_packets = 1;
  p.send_timestamp = 765;
  assert( scheduler.choose_path( p, paths ) == 1 );
  p.send_timestamp = 766;
  paths[0].last_ack_timestamp = 996;
  assert( scheduler.choose_path( p, paths ) == 1 );
  paths[0].last_ack_timestamp = 1000;
  paths[0].available = false;
  assert( scheduler.choose_path( p, paths ) == 1 );
  paths[1].available = false;
  assert( scheduler.choose_path( p, paths ) == NO_PATH );

  // The peer's active ACK clock is required for the silence guard.
  paths[0].available = paths[1].available = true;
  paths[1].last_ack_timestamp = 819;
  paths[1].congestion_window = 600;
  paths[1].in_flight_packets = 4;
  p.retransmission = false;
  assert( scheduler.choose_path( p, paths ) == NO_PATH );
  paths[1].in_flight_packets = 3;
  assert( scheduler.choose_path( p, paths ) == 1 );
  paths[1].in_flight_packets = 4;
  paths[0].last_ack_timestamp = 989;
  assert( scheduler.choose_path( p, paths ) == 1 );
  paths[0].last_ack_timestamp = 1000;
  paths[1].last_ack_timestamp = 820;
  assert( scheduler.choose_path( p, paths ) == 1 );
}
