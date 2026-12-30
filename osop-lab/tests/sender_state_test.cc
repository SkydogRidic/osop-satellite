// Linux integration test. Use real UDP sockets and the sender's actual state
// transitions, a controlled clock and a controller that records each callback.
#include <cassert>
#include <vector>
#include "controller.hh"
#include "loss_recovery.hh"
#include "scheduler.hh"

class TestScheduler : public Scheduler
{
public:
  bool force_b = false;
  uint16_t choose_path( const PacketInfo & packet, const std::vector<PathState> & paths ) const
  {
    return force_b ? 1 : Scheduler::choose_path( packet, paths );
  }
};

// Simulate a student loss policy reporting a SACK gap before its real deadline.
class TestRecovery : public LossRecovery
{
public:
  bool early = false;
  std::vector<InFlightPacket> expired( uint64_t now )
  {
    return LossRecovery::expired( early ? UINT64_MAX : now );
  }
};

class RecordingController : public Controller
{
public:
  using Controller::Controller;
  std::vector<AckInfo> feedback{};
  void ack_received( const AckInfo & info )
  {
    feedback.push_back( info );
    Controller::ack_received( info );
  }
};

// The sender class and main share a translation unit. Keep all test hooks here.
#define Controller RecordingController
#define Scheduler TestScheduler
#define LossRecovery TestRecovery
#define main datagrump_program_main
#include "sender.cc"
#undef main
#undef Controller
#undef Scheduler
#undef LossRecovery

static uint64_t clock_ms = 1000;
uint64_t timestamp_ms() { return clock_ms; }
uint64_t timestamp_ms( const timespec & ) { return clock_ms; }

static ContestMessage read_data( UDPSocket & peer )
{
  pollfd fd { peer.fd_num(), POLLIN, 0 };
  assert( poll( &fd, 1, 500 ) == 1 );
  return ContestMessage( peer.recv().payload );
}

static void confirm( DatagrumpSender & sender, ContestMessage trigger, uint64_t cumulative,
                     uint64_t bitmap = 0, uint64_t received = 51 )
{
  trigger.transform_into_ack( cumulative, trigger.header.send_timestamp, received, bitmap );
  sender.process_ack( trigger.path_id(), clock_ms, ContestMessage( trigger.to_string() ) );
}

static void cross_path( UDPSocket & peer, bool original_first )
{
  DatagrumpSender sender( "::1", "0", false );
  assert( sender.send_new_datagram() );
  const auto original = read_data( peer );
  assert( original.path_id() == 0 );
  clock_ms += sender.controllers_[0].timeout_ms();
  sender.process_expired_packets( clock_ms );
  const auto retry = read_data( peer );
  assert( retry.path_id() == 1 and original.header.sequence_number == retry.header.sequence_number );
  assert( original.header.transmission_id != retry.header.transmission_id );
  assert( sender.path_in_flight_[0] == 0 and sender.path_in_flight_[1] == 1 );
  const auto & first = original_first ? original : retry;
  const auto & second = original_first ? retry : original;
  const auto & winner = sender.controllers_.at( first.path_id() );
  const auto & other = sender.controllers_.at( second.path_id() );
  const double before = winner.congestion_window(), unchanged = other.congestion_window();
  clock_ms += 10;
  confirm( sender, first, 0 );
  assert( sender.loss_recovery_.empty() );
  assert( sender.path_in_flight_[0] == 0 and sender.path_in_flight_[1] == 0 );
  assert( winner.congestion_window() > before and other.congestion_window() == unchanged );
  assert( winner.feedback.size() == 1 and other.feedback.empty() );
  const auto & info = winner.feedback.front();
  assert( info.path_id == first.path_id() and info.send_timestamp_acked == first.header.send_timestamp );
  assert( info.recv_timestamp_valid and info.recv_timestamp_acked == 51 );
  assert( info.acked_packet_was_retransmitted and not info.rtt_sample_valid and not winner.rtt_ms() );
  confirm( sender, second, 0 );
  assert( winner.feedback.size() == 1 and other.feedback.empty() );
  assert( sender.path_in_flight_[0] == 0 and sender.path_in_flight_[1] == 0 );
}

static void endpoint_samples( UDPSocket & peer )
{
  FILE * file = tmpfile();
  assert( file );
  setenv( "LAB_TIMEOUT_FD", to_string( fileno( file ) ).c_str(), 1 );
  setenv( "LAB_ENDPOINT_SAMPLES", "1", 1 );
  cross_path( peer, true );
  uint64_t rows[5][18] = {};
  assert( pread( fileno( file ), rows, sizeof rows, 16 ) == static_cast<ssize_t>( sizeof rows ) );
  // A sends, A times out, B retries, then A's late ACK frees B's slot.
  assert( rows[0][1] == 0 and rows[0][3] == 0 and rows[0][9] == 1 );
  assert( rows[1][1] == 3 and rows[1][3] == 0 and not rows[1][12] );
  assert( rows[2][1] == 2 and rows[2][3] == 1 and rows[2][9] == 0 and rows[2][14] == 1 );
  assert( rows[3][1] == 1 and rows[3][3] == 0 and rows[3][7] == 0 and rows[3][14] == 0 );
  DatagrumpSender sampled( "::1", "0", false );
  for ( size_t i = 0; i < 1000; ++i ) {
    sampled.sample( clock_ms, DatagrumpSender::RETRY, i, 0 );
    sampled.sample( clock_ms, DatagrumpSender::TIMEOUT, i, 0 );
  }
  assert( sampled.retries_ == 768 and sampled.timeouts_ == 256 );
  clock_ms += 1000;
  sampled.sample( clock_ms, DatagrumpSender::RETRY, 42, 0 );
  sampled.sample( clock_ms, DatagrumpSender::TIMEOUT, 42, 0 );
  assert( sampled.retries_ == 769 and sampled.timeouts_ == 257 );
  assert( sampled.timeout_events_ == 0 and sampled.loss_recovery_.empty() );
  fclose( file );
  unsetenv( "LAB_TIMEOUT_FD" );
  unsetenv( "LAB_ENDPOINT_SAMPLES" );
}

static void all_down( UDPSocket & peer )
{
  DatagrumpSender sender( "::1", "0", false );
  for ( unsigned i = 0; i < 2; ++i ) {
    assert( sender.send_new_datagram() );
    assert( read_data( peer ).path_id() == i );
  }
  clock_ms += sender.controllers_[0].timeout_ms();
  sender.process_expired_packets( clock_ms );
  const auto wait = sender.poll_timeout_ms();
  assert( wait > 0 and not sender.send_new_datagram() );
  assert( sender.next_transmission_id_ == 2 and sender.loss_recovery_.outstanding() == 2 );
  assert( sender.path_in_flight_[0] == 1 and sender.path_in_flight_[1] == 1 );
  const auto backoff = sender.controllers_[0].timeout_ms();
  clock_ms += wait - 1;
  sender.process_expired_packets( clock_ms );
  assert( sender.controllers_[0].timeout_ms() == backoff );
  pollfd fd { peer.fd_num(), POLLIN, 0 };
  assert( poll( &fd, 1, 0 ) == 0 );
  ++clock_ms;
  sender.process_expired_packets( clock_ms );
  assert( sender.next_transmission_id_ == 4 );
  for ( unsigned i = 0; i < 2; ++i ) {
    const auto retry = read_data( peer );
    assert( retry.header.sequence_number == i and retry.header.transmission_id == 2 + i );
    confirm( sender, retry, i );
  }
  assert( sender.loss_recovery_.empty() );
}

static void batch_ack( UDPSocket & peer )
{
  DatagrumpSender sender( "::1", "0", false );
  vector<ContestMessage> sent;
  for ( unsigned i = 0; i < 5; ++i ) {
    ++clock_ms;
    assert( sender.send_new_datagram() );
    sent.push_back( read_data( peer ) );
  }
  clock_ms += 40;
  // 0 and 1 are cumulative, 2 is missing, 3 and 4 are selectively ACKed.
  confirm( sender, sent[1], 1, 6, 0 );
  assert( sender.loss_recovery_.outstanding() == 1 and sender.loss_recovery_.find( 2 ) );
  size_t callbacks = 0;
  for ( size_t path = 0; path < 2; ++path ) {
    for ( const auto & info : sender.controllers_[path].feedback ) {
      ++callbacks;
      const auto n = info.sequence_number_acked;
      assert( n != 2 and sent.at( n ).path_id() == path and info.path_id == path );
      assert( info.send_timestamp_acked == sent[n].header.send_timestamp );
      assert( info.recv_timestamp_valid == ( n == 1 ) );
      assert( info.recv_timestamp_acked == ( n == 1 ? 0 : NO_TIMESTAMP ) );
      assert( info.rtt_sample_valid == ( n == 1 ) );
    }
  }
  assert( callbacks == 4 );
  assert( sender.path_in_flight_[0] == 1 and sender.path_in_flight_[1] == 0 );
  assert( not sender.controllers_[0].rtt_ms() and sender.controllers_[1].rtt_ms() == 43 );
  confirm( sender, sent[2], 4 );
  assert( sender.loss_recovery_.empty() );
  confirm( sender, sent[1], 1 );
  assert( sender.receiver_base_ == 5 ); // An old ACK must not shrink the receive window.
  sender.next_sequence_number_ = sender.receiver_base_ + MAX_REORDER_DISTANCE + 1;
  assert( not sender.window_is_open() );
}

static void ack_after_skip( UDPSocket & peer )
{
  DatagrumpSender sender( "::1", "0", false );
  vector<ContestMessage> sent;
  for ( unsigned i = 0; i < 4; ++i ) {
    assert( sender.send_new_datagram() );
    sent.push_back( read_data( peer ) );
  }
  confirm( sender, sent[0], 0 );
  // 1 was skipped. The first post-skip ACK was lost, 3 carries the boundary again.
  auto trigger = sent[3];
  trigger.transform_into_ack( 3, trigger.header.send_timestamp, 42, 0 );
  trigger.header.ack_resume_sequence = 2;
  const ContestMessage parsed( trigger.to_string() );
  assert( parsed.header.ack_resume_sequence == 2 and parsed.header.ack_payload_length == 1404 );
  sender.process_ack( trigger.path_id(), ++clock_ms, parsed );
  assert( sender.receiver_base_ == 4 and sender.loss_recovery_.empty() );
  assert( sender.path_in_flight_[0] == 0 and sender.path_in_flight_[1] == 0 );
  confirm( sender, sent[1], 1 );
  assert( sender.receiver_base_ == 4 );
  assert( sender.controllers_[0].feedback.size() == 2 );
  assert( sender.controllers_[1].feedback.size() == 1 );
  assert( sender.controllers_[1].feedback.front().sequence_number_acked == 3 );
}

static void ambiguous_ack( UDPSocket & peer )
{
  DatagrumpSender sender( "::1", "0", false );
  assert( sender.send_new_datagram() );
  const auto original = read_data( peer );
  clock_ms += sender.controllers_[0].timeout_ms();
  sender.process_expired_packets( clock_ms );
  assert( read_data( peer ).path_id() == 1 );
  assert( sender.send_new_datagram() );
  confirm( sender, read_data( peer ), 1 );
  confirm( sender, original, 0 );
  assert( sender.loss_recovery_.empty() );
  assert( sender.path_in_flight_[0] == 0 and sender.path_in_flight_[1] == 0 );
  assert( sender.controllers_[0].feedback.empty() );
  const auto & feedback = sender.controllers_[1].feedback;
  assert( feedback.size() == 1 and feedback.front().sequence_number_acked == 1 );
}

static void full_destination( UDPSocket & peer )
{
  DatagrumpSender sender( "::1", "0", false );
  vector<ContestMessage> data;
  for ( unsigned i = 0; i < 8; ++i ) {
    assert( sender.send_new_datagram() );
    data.push_back( read_data( peer ) );
  }
  assert( sender.path_in_flight_[0] == 4 and sender.path_in_flight_[1] == 4 );
  sender.scheduler_.force_b = true; // exercise the sender guard independently
  const auto packet = *sender.loss_recovery_.find( 0 );
  sender.retransmit_datagram( packet );
  assert( sender.next_transmission_id_ == 8 and sender.loss_recovery_.outstanding() == 8 );
  assert( sender.path_in_flight_[0] == 4 and sender.path_in_flight_[1] == 4 );
  assert( sender.loss_recovery_.find( 0 )->info.path_id == 0 );
  confirm( sender, data[1], NO_SEQUENCE_NUMBER );
  sender.retransmit_datagram( packet );
  const auto moved = read_data( peer );
  assert( moved.path_id() == 1 and moved.header.sequence_number == 0 );
  assert( sender.path_in_flight_[0] == 3 and sender.path_in_flight_[1] == 4 );
}

static void consecutive_timeouts( UDPSocket & peer )
{
  setenv( "SENDER_PATH_COUNT", "1", 1 );
  DatagrumpSender sender( "::1", "0", false );
  for ( int i = 0; i < 2; ++i ) {
    assert( sender.send_new_datagram() );
    read_data( peer );
  }
  const auto & controller = sender.controllers_[0];
  assert( controller.timeout_ms() == 300 );
  for ( unsigned int expected : { 600u, 1000u } ) {
    clock_ms += controller.timeout_ms();
    sender.process_expired_packets( clock_ms );
    assert( controller.timeout_ms() == expected );
    for ( unsigned i = 0; i < 2; ++i ) {
      const auto attempt = read_data( peer );
      assert( attempt.header.send_timestamp == clock_ms );
      assert( sender.loss_recovery_.find( i )->deadline_ms == clock_ms + expected );
    }
  }
  setenv( "SENDER_PATH_COUNT", "2", 1 );
}

static void fast_retransmit( UDPSocket & peer )
{
  DatagrumpSender sender( "::1", "0", false );
  assert( sender.send_new_datagram() );
  read_data( peer );
  const auto & controller = sender.controllers_[0];
  const auto rto = controller.timeout_ms();
  const double window = controller.congestion_window();
  sender.loss_recovery_.early = true;
  sender.process_expired_packets( ++clock_ms );
  const auto retry = read_data( peer );
  assert( retry.header.sequence_number == 0 and retry.header.transmission_id == 1 );
  assert( controller.congestion_window() < window and controller.timeout_ms() == rto );
  assert( sender.path_states()[0].available and sender.path_states()[1].available );
  sender.loss_recovery_.early = false;
  clock_ms += rto;
  sender.process_expired_packets( clock_ms );
  assert( not sender.path_states()[retry.path_id()].available );
  assert( read_data( peer ).path_id() != retry.path_id() );
}

int main()
{
  UDPSocket peer;
  peer.bind( Address( "::1", uint16_t( 0 ) ) );
  const auto port = to_string( peer.local_address().port() );
  setenv( "SENDER_PATH_COUNT", "2", 1 );
  for ( unsigned i = 0; i < 2; ++i ) {
    setenv( ( "SENDER_PATH_" + to_string( i ) + "_HOST" ).c_str(), "::1", 1 );
    setenv( ( "SENDER_PATH_" + to_string( i ) + "_PORT" ).c_str(), port.c_str(), 1 );
  }
  cross_path( peer, true );
  cross_path( peer, false );
  endpoint_samples( peer );
  all_down( peer );
  batch_ack( peer );
  ack_after_skip( peer );
  ambiguous_ack( peer );
  full_destination( peer );
  consecutive_timeouts( peer );
  fast_retransmit( peer );
  cout << "PASS sender ACKs, blackout, consecutive RTOs and fast retransmission" << endl;
}
