// Public API regression tests for the split feedback clock and delivery gate.
#include <cassert>
#include <chrono>
#include <thread>
#include "loss_recovery.hh"
#include "reorder.hh"
#include "scheduler.hh"
#include "timestamp.hh"

static uint64_t now_ms = 100;
uint64_t timestamp_ms() { return now_ms; }

static PacketInfo packet( uint64_t seq, uint16_t path )
{
  PacketInfo p;
  p.sequence_number = seq;
  p.transmission_id = seq;
  p.path_id = path;
  p.send_timestamp = now_ms;
  return p;
}

static void recovery()
{
  LossRecovery r;
  for ( unsigned i = 0; i < 6; ++i ) {
    r.remember( packet( i, i % 2 ), "wire", 300 );
  }
  // A direct A echo says nothing about the intervening slower B originals.
  auto confirmed = r.acknowledge_cumulative( 0, 0, 2 );
  assert( confirmed.size() == 2 and r.expired( now_ms ).empty() );
  // SACK for B3 piggybacked on A4. Only B1 is a same-path hole.
  confirmed = r.acknowledge_cumulative( 0, 1u << 2, 4 );
  assert( confirmed.size() == 1 and confirmed.front().info.sequence_number == 4 );
  assert( not r.find( 3 ) and r.outstanding() == 3 );
  const auto proposed = r.expired( now_ms );
  assert( proposed.size() == 1 and proposed[0].info.sequence_number == 1 );
  assert( proposed[0].deadline_ms == 400 and r.expired( now_ms + 1 ).size() == 1 );
  auto repair = packet( 1, 0 );
  repair.transmission_id = 6;
  repair.retransmission = repair.crossed_paths = true;
  assert( r.mark_retransmitted( 1, repair, "retry", 300 ) );
  assert( r.expired( now_ms ).empty() );
  ++now_ms;
  // A duplicate SACK cannot mint credit. The original direct echo can.
  assert( r.acknowledge_cumulative( 0, 1u << 2, 4 ).empty() );
  confirmed = r.acknowledge_cumulative( 0, 1u << 2, 3 );
  assert( confirmed.size() == 1 and confirmed[0].info.sequence_number == 3 );
  assert( r.acknowledge_cumulative( 0, 0, 3 ).empty() );
  assert( r.acknowledge_cumulative( 5, 0 ).size() == 2 );
  assert( r.empty() and r.expired( 999 ).empty() );
  assert( not r.mark_retransmitted( 1, repair, "old", 300 ) );

  // Cumulative retirement alone is not positive gap evidence. Release the
  // slot once even if no direct echo ever arrives; never retry the old gap.
  r.remember( packet( 6, 1 ), "old", 80 );
  r.remember( packet( 7, 0 ), "new", 300 );
  r.acknowledge_cumulative( 6, 0 );
  now_ms += 150;
  assert( r.expired( now_ms ).empty() and not r.find( 6 ) );
  assert( r.acknowledge_cumulative( 6, 0 ).size() == 1 );
  assert( r.acknowledge_cumulative( 6, 0 ).empty() );
  assert( r.acknowledge_cumulative( 7, 0, 7 ).size() == 1 and r.empty() );
}

static void receiver()
{
  auto put = []( ReorderBuffer & b, uint64_t seq, uint16_t path ) {
    return b.insert( ContestMessage( seq, seq, path, "data" ) );
  };
  ReorderBuffer b;
  assert( not put( b, MAX_REORDER_DISTANCE + 1, 0 ).buffered );
  assert( put( b, 1, 0 ).selective_ack_bitmap == 2 );
  assert( put( b, 2, 0 ).buffered );
  assert( put( b, 2, 0 ).duplicate );
  assert( put( b, 3, 1 ).buffered );
  for ( unsigned i = 4; i <= 6; ++i ) {
    assert( put( b, i, 0 ).buffered );
  }
  std::this_thread::sleep_for( std::chrono::milliseconds( 6 ) );
  auto batch = put( b, 7, 1 );
  assert( batch.delivered.size() == 7 and batch.cumulative_ack == 7 );
  for ( unsigned i = 0; i < 7; ++i ) {
    assert( batch.delivered[i].header.sequence_number == i + 1 );
  }
  assert( put( b, 0, 1 ).duplicate and put( b, 7, 0 ).duplicate );
  assert( b.buffered_packets() == 0 and b.next_expected() == 8 );
  // A new gap has to earn its own evidence. An in-order repair wins.
  assert( put( b, 9, 0 ).buffered and put( b, 10, 1 ).buffered );
  batch = put( b, 8, 1 );
  assert( batch.delivered.size() == 3 and batch.cumulative_ack == 10 );
}

static void restart()
{
  Scheduler scheduler;
  std::vector<PathState> p( 2 );
  p[0].rtt_ms = 65;
  p[1].path_id = 1;
  p[1].rtt_ms = 185;
  p[0].congestion_window = 110;
  p[1].congestion_window = 640;
  now_ms = 1000;
  p[0].last_ack_timestamp = now_ms;
  p[1].last_ack_timestamp = 200;
  p[1].in_flight_packets = 3;
  const auto fresh = packet( 10, 0 );
  assert( scheduler.choose_path( fresh, p ) == 0 );
  p[0].in_flight_packets = p[0].congestion_window;
  assert( scheduler.choose_path( fresh, p ) == NO_PATH );
  p[1].last_ack_timestamp = now_ms;
  unsigned burst = 0;
  while ( burst < 100 and scheduler.choose_path( fresh, p ) == 1 ) {
    ++burst;
  }
  assert( burst > 0 and burst <= 10 );
  ++now_ms;
  assert( scheduler.choose_path( fresh, p ) == 1 );
  p[1].available = false;
  assert( scheduler.choose_path( fresh, p ) == NO_PATH );
}

int main()
{
  recovery();
  receiver();
  restart();
}
