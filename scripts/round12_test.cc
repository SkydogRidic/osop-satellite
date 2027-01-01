// Use the public callbacks, a controllable sender clock and actual SACKs.
#include <cassert>
#include <chrono>
#include <thread>
#include "controller.hh"
#include "loss_recovery.hh"
#include "reorder.hh"
#include "scheduler.hh"
#include "timestamp.hh"

static uint64_t tick;
uint64_t timestamp_ms() { return tick; }

static PacketInfo original( uint64_t seq, uint16_t path )
{
  PacketInfo p;
  p.sequence_number = p.transmission_id = seq;
  p.send_timestamp = tick;
  p.path_id = path;
  return p;
}

static void protect()
{
  for ( int retired = 0; retired < 2; ++retired ) {
    tick = 10;
    LossRecovery r;
    r.remember( original( 0, 1 ), "B", 230 );
    tick = 200;
    r.acknowledge_cumulative( 0, 0, 0 );
    tick = 650;
    r.remember( original( 1, 0 ), "A", 95 );
    tick = 720;
    r.acknowledge_cumulative( 1, 0, 1 );
    r.remember( original( 2, 1 ), "probe", 300 );
    r.remember( original( 3, 0 ), "live", 95 );
    assert( r.expired( tick ).empty() );
    ++tick;
    const auto offered = r.expired( tick );
    assert( offered.size() == 1 and offered.front().info.sequence_number == 2 );
    assert( offered.front().deadline_ms == 1020 );
    ++tick;
    assert( r.expired( tick ).size() == 1 ); // Decline did not spend a retry.
    auto copy = original( 2, 0 );
    copy.retransmission = copy.crossed_paths = true;
    copy.transmission_id = 4;
    if ( retired ) { r.acknowledge_cumulative( 2, 0 ); }
    assert( r.mark_retransmitted( 2, copy, "data", 95 ) == ( not retired ) );
    assert( r.expired( ++tick ).empty() );
    r.acknowledge_cumulative( 3, 0, 3 );
    assert( r.empty() and r.expired( tick + 400 ).empty() );
  }
}

static void cadence()
{
  Scheduler s;
  std::vector<PathState> paths( 2 );
  tick = 800;
  paths[0].last_ack_timestamp = tick;
  paths[0].rtt_ms = 70;
  paths[0].congestion_window = paths[0].in_flight_packets = 110;
  auto & b = paths[1];
  b.path_id = 1;
  b.last_ack_timestamp = 150;
  b.rtt_ms = 185;
  b.congestion_window = 620;
  auto p = original( 1, 1 );
  assert( s.choose_path( p, paths ) == 1 );
  // Even if the logical slot is immediately free, it isn't a new ACK.
  assert( s.choose_path( p, paths ) == NO_PATH );
  p.retransmission = true;
  assert( s.choose_path( p, paths ) == NO_PATH );
  --paths[0].in_flight_packets;
  assert( s.choose_path( p, paths ) == 0 );
  ++paths[0].in_flight_packets;
  p.retransmission = false;
  tick += 184;
  paths[0].last_ack_timestamp = tick;
  assert( s.choose_path( p, paths ) == NO_PATH );
  ++tick;
  assert( s.choose_path( p, paths ) == 1 );
  b.last_ack_timestamp = ++tick;
  assert( s.choose_path( p, paths ) == 1 );
}

static void clamped_epoch()
{
  Controller c;
  tick = 0;
  c.datagram_was_sent( original( 0, 1 ) );
  AckInfo a;
  a.sequence_number_acked = 0;
  a.path_id = 1;
  a.timestamp_ack_received = tick = 182;
  c.ack_received( a );
  assert( c.rtt_ms() == 182 ); // Initial send at zero remains admissible.
  for ( int i = 0; i < 6000; ++i ) {
    ++a.sequence_number_acked;
    a.timestamp_ack_received = tick = 0;
    c.ack_received( a );
  }
  for ( unsigned i = 1; i < 182; ++i ) {
    ++a.sequence_number_acked;
    a.timestamp_ack_received = tick = i;
    c.ack_received( a );
  }
  assert( c.rtt_ms() == 182 and c.window_size() < 300 );
  // New valid measurements must still control the window after the reset.
  for ( unsigned i = 1; i < 1700; ++i ) {
    ++a.sequence_number_acked;
    a.send_timestamp_acked = i;
    // Eight ms of genuine queueing closes the low-delay probing loop.
    a.timestamp_ack_received = tick = 190 + i;
    c.ack_received( a );
  }
  assert( c.rtt_ms() >= 189 and c.rtt_ms() <= 190 );
  assert( c.window_size() > 150 and c.window_size() < 250 );
}

#ifdef CHECK_REFILL
static void refill( const bool receiver_clock )
{
  tick = 1000;
  Controller c;
  c.datagram_was_sent( original( 1, 1 ) );
  AckInfo a;
  a.path_id = 1;
  a.sequence_number_acked = 0;
  auto echo = [&]( uint64_t rtt, uint64_t dt ) {
    tick += dt;
    a.timestamp_ack_received = tick;
    a.send_timestamp_acked = tick - rtt;
    a.recv_timestamp_acked = tick + 100;
    ++a.sequence_number_acked;
    c.ack_received( a );
  };
  echo( 180, 0 );
  // More than ten ms of queuing exits the controller's startup phase.
  for ( unsigned int i = 0; i < 2600; ++i ) { echo( 192, i % 2 ); }
  const auto sustained = c.window_size();
  assert( sustained > 340 and sustained < 400 );
  for ( unsigned int i = 0; i < 200; ++i ) { echo( 235, 6 ); }
  a.recv_timestamp_valid = receiver_clock;
  for ( unsigned int i = 0; i < 200; ++i ) { echo( 190, 6 ); }
  assert( c.window_size() < 60 );
#ifdef CHECK_CRUISE
  // The queue briefly drains but the receiver still sees a sparse stream.
  // A low RTT on its own is not evidence for adding half a window in one RTT.
  const auto slow = c.window_size();
  for ( unsigned int i = 0; i < 26; ++i ) { echo( 181, 6 ); }
  assert( c.window_size() <= slow + 3 );
#endif
  for ( unsigned int i = 0; i < 6; ++i ) { echo( 181, i % 2 ); }
  const auto low = c.window_size();
  tick += 90;
  const auto half = c.window_size();
  tick += 100;
  const auto high = c.window_size();
  assert( low < 60 );
  if ( receiver_clock ) {
    assert( half > low + 80 and half < high - 80 );
    assert( high > 0.8 * sustained and high < sustained );
  } else {
    assert( half == low and high == low );
  }
}
#endif

#ifdef CHECK_BURST
static void compression()
{
  Scheduler s;
  std::vector<PathState> paths( 2 );
  tick = 800;
  paths[0].available = false;
  auto & b = paths[1];
  b.path_id = 1;
  b.last_ack_timestamp = tick;
  b.congestion_window = 600;
  b.rtt_ms = 180;
  const auto p = original( 1, 1 );
  for ( int i = 0; i < 64; ++i ) { assert( s.choose_path( p, paths ) == 1 ); }
  tick += 800;
  b.last_ack_timestamp = tick;
  for ( int i = 0; i < 12; ++i ) { assert( s.choose_path( p, paths ) == 1 ); }
  assert( s.choose_path( p, paths ) == NO_PATH );
  for ( int ms = 0; ms < 40; ++ms ) {
    b.last_ack_timestamp = ++tick;
    for ( int i = 0; i < 4; ++i ) { assert( s.choose_path( p, paths ) == 1 ); }
  }
}
#endif

#ifdef CHECK_AGE
static void stale_after_step()
{
  Scheduler s;
  std::vector<PathState> paths( 2 );
  tick = 6000;
  paths[0].last_ack_timestamp = tick;
  paths[0].rtt_ms = 80;
  paths[0].in_flight_packets = paths[0].congestion_window = 120;
  auto & b = paths[1];
  b.path_id = 1;
  b.last_ack_timestamp = 3500;
  b.rtt_ms = 190;
  b.congestion_window = 640;
  const auto p = original( 2, 1 );
  assert( s.choose_path( p, paths ) == 1 );
  // No new ACK, but the clock lands within a few ms of the old B echo.
  tick = 3502;
  assert( s.choose_path( p, paths ) == NO_PATH );
  for ( int i = 0; i < 189; ++i ) {
    paths[0].last_ack_timestamp = ++tick;
    assert( s.choose_path( p, paths ) == NO_PATH );
  }
  paths[0].last_ack_timestamp = ++tick;
  assert( s.choose_path( p, paths ) == 1 );
  assert( s.choose_path( p, paths ) == NO_PATH );
  b.last_ack_timestamp = ++tick;
  assert( s.choose_path( p, paths ) == 1 );
}
#endif

#ifdef CHECK_SLOT
static void backoff()
{
  Scheduler s;
  std::vector<PathState> paths( 2 );
  tick = 2000;
  for ( uint16_t i = 0; i < 2; ++i ) {
    paths[i].path_id = i;
    paths[i].rtt_ms = i ? 190 : 85;
    paths[i].rto_ms = 210;
    paths[i].in_flight_packets = paths[i].congestion_window = 110;
    paths[i].last_ack_timestamp = tick;
  }
  auto p = original( 50, 0 );
  p.retransmission = true;
  p.send_timestamp -= 140;
  assert( s.choose_path( p, paths ) == 0 );
  ++p.sequence_number;
  assert( s.choose_path( p, paths ) == NO_PATH );
  paths[1].last_ack_timestamp = ++tick;
  assert( s.choose_path( p, paths ) == NO_PATH );
  --paths[1].in_flight_packets;
  assert( s.choose_path( p, paths ) == 1 );
  ++paths[1].in_flight_packets;
  ++p.sequence_number;
  paths[0].last_ack_timestamp = ++tick;
  assert( s.choose_path( p, paths ) == 0 );
  assert( s.choose_path( p, paths ) == NO_PATH );
  paths[1].available = false;
  assert( s.choose_path( p, paths ) == 0 );
  paths[1].available = true;
  p.send_timestamp = tick - 600;
  assert( s.choose_path( p, paths ) == 0 );
}
#endif

#ifdef CHECK_STEADY
static void migration()
{
  Scheduler s;
  std::vector<PathState> paths( 2 );
  auto & a = paths[0];
  paths[1].path_id = 1;
  paths[1].available = false;
  a.rtt_ms = a.congestion_window = 100;
  a.last_ack_timestamp = tick = 1000;
  auto p = original( 1, 1 );
  p.retransmission = true;
  for ( unsigned i = 0; i < 12; ++i ) { assert( s.choose_path( p, paths ) == 0 ); }
  tick += 400;
  a.last_ack_timestamp = tick;
  for ( unsigned i = 0; i < 8; ++i ) { assert( s.choose_path( p, paths ) == 0 ); }
  assert( s.choose_path( p, paths ) == NO_PATH );
  ++tick;
  assert( s.choose_path( p, paths ) == 0 );
  assert( s.choose_path( p, paths ) == NO_PATH );
}
#endif

#ifdef CHECK_COVERED_SACK
static void feedback()
{
  auto put = []( ReorderBuffer & b, uint64_t seq, uint16_t path ) {
    return b.insert( ContestMessage( seq, seq, path, "body" ) );
  };
  ReorderBuffer b;
  assert( put( b, 1, 1 ).selective_ack_bitmap == 2 );
  assert( put( b, 2, 0 ).selective_ack_bitmap == 6 );
  assert( put( b, 3, 1 ).delivered.empty() );
  std::this_thread::sleep_for( std::chrono::milliseconds( 6 ) );
  assert( put( b, 4, 1 ).delivered.size() == 4 );
  assert( put( b, 0, 0 ).duplicate );
  // A B packet outside the bitmap must not earn permission to skip.
  ReorderBuffer far;
  assert( put( far, 64, 1 ).selective_ack_bitmap == 0 );
  assert( put( far, 1, 0 ).selective_ack_bitmap == 2 );
  std::this_thread::sleep_for( std::chrono::milliseconds( 6 ) );
  assert( put( far, 65, 1 ).delivered.empty() );
  assert( put( far, 0, 0 ).delivered.size() == 2 );
}
#endif

int main()
{
  protect();
  cadence();
  clamped_epoch();
#ifdef CHECK_REFILL
  refill( true );
  refill( false );
#endif
#ifdef CHECK_STEADY
  migration();
#endif
#ifdef CHECK_SLOT
  backoff();
#endif
#ifdef CHECK_AGE
  stale_after_step();
#endif
#ifdef CHECK_BURST
  compression();
#endif
#ifdef CHECK_COVERED_SACK
  feedback();
#endif
}
