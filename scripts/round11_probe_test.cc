// Compile with the train / knee family. No wall-clock sleeps or real sockets.
#include <cassert>
#include "controller.hh"
#include "loss_recovery.hh"
#include "scheduler.hh"
#include "timestamp.hh"

static uint64_t tick;
uint64_t timestamp_ms() { return tick; }

static void rebase()
{
  tick = 3000;
  LossRecovery r;
  PacketInfo p;
  p.sequence_number = 0;
  p.send_timestamp = tick;
  p.path_id = 1;
  r.remember( p, "B", 250 );
  p.sequence_number = 1;
  p.path_id = 0;
  r.remember( p, "A", 250 );
  tick += 50;
  assert( r.acknowledge_cumulative( 0, 0 ).empty() );
  assert( not r.find( 0 ) and r.outstanding() == 2 );
  tick = 600;
  assert( r.expired( tick ).empty() );
  assert( r.find( 1 )->deadline_ms == 800 );
  assert( r.find( 1 )->info.send_timestamp == 3000 );
  tick = 709;
  assert( r.acknowledge_cumulative( 0, 0 ).empty() );
  ++tick;
  assert( r.acknowledge_cumulative( 0, 0 ).size() == 1 );
  assert( r.expired( 799 ).empty() and r.expired( 800 ).size() == 1 );
}

static void paced_train( bool direct, bool compact )
{
  Controller c( false );
  PacketInfo p;
  p.path_id = 1;
  p.send_timestamp = tick = 100;
  c.datagram_was_sent( p );
  AckInfo a;
  a.path_id = 1;
  a.recv_timestamp_valid = true;
  for ( unsigned int n = 0; n < 48; ++n ) {
    a.sequence_number_acked = n;
    a.send_timestamp_acked = 100 + ( compact ? 0 : n / 4 );
    a.timestamp_ack_received = tick = 282 + n / 3;
    a.recv_timestamp_acked = 900 + n / 3;
    a.rtt_sample_valid = direct;
    c.ack_received( a );
  }
  const unsigned int first = c.window_size();
  assert( first < 100 );
  tick += 50;
  const unsigned int middle = c.window_size();
  tick += 130;
  if ( direct and compact ) {
    assert( middle > first + 100 and middle < first + 160 );
    assert( c.window_size() > 480 and c.window_size() < 600 );
  } else {
    assert( middle == first and c.window_size() == first );
  }
}

static void scheduler_clock()
{
  Scheduler s;
  PacketInfo packet;
  std::vector<PathState> paths( 2 );
  paths[0].available = false;
  auto & b = paths[1];
  b.path_id = 1;
  b.last_ack_timestamp = 300;
  b.rtt_ms = 180;
  b.congestion_window = 610;
  tick = 1000;
  for ( int i = 0; i < 10; ++i ) {
    assert( s.choose_path( packet, paths ) == 1 );
  }
  assert( s.choose_path( packet, paths ) == NO_PATH );
  b.last_ack_timestamp = tick = 100;
  assert( s.choose_path( packet, paths ) == NO_PATH );
  ++tick;
  assert( s.choose_path( packet, paths ) == 1 );
}

#ifdef CHECK_RESCUE
static void clustered_retries()
{
  Scheduler s;
  std::vector<PathState> paths( 2 );
  tick = 2000;
  for ( unsigned int i = 0; i < 2; ++i ) {
    paths[i].path_id = i;
    paths[i].rtt_ms = i ? 180 : 60;
    paths[i].congestion_window = paths[i].in_flight_packets = 100;
    paths[i].last_ack_timestamp = tick;
  }
  PacketInfo p;
  p.retransmission = true;
  p.send_timestamp = tick - 80;
  for ( unsigned int i = 0; i < 8; ++i ) {
    p.sequence_number = i;
    assert( s.choose_path( p, paths ) == 0 );
  }
  // Never overdraw either path. A declined attempt can use the next
  // actual opening. Do not wait on a dead peer or block an old retry.
  p.sequence_number = 8;
  assert( s.choose_path( p, paths ) == NO_PATH );
  --paths[1].in_flight_packets;
  assert( s.choose_path( p, paths ) == 1 );
  paths[1].available = false;
  assert( s.choose_path( p, paths ) == 0 );
  paths[1].available = true;
  p.send_timestamp = tick - 500;
  assert( s.choose_path( p, paths ) == 0 );
  tick += 61;
  paths[0].last_ack_timestamp = paths[1].last_ack_timestamp = tick;
  p.send_timestamp = tick - 80;
  assert( s.choose_path( p, paths ) == 0 );
}
#endif

int main()
{
  rebase();
  paced_train( true, true );
  paced_train( false, true );
  paced_train( true, false );
  scheduler_clock();
#ifdef CHECK_RESCUE
  clustered_retries();
#endif
}
