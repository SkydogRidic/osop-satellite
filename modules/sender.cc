/* UDP sender for the experiment version.
 *
 * The sender owns sockets and packet bytes.  Controller, scheduler, and loss
 * recovery modules only make decisions through metadata.  One path is the
 * default, so the three single-path environments retain the original usage.
 * Set SENDER_PATH_COUNT and SENDER_PATH_<n>_PORT to use multiple paths.
 */

#include <algorithm>
#include <cstdio>
#include <unistd.h>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "contest_message.hh"
#include "controller.hh"
#include "loss_recovery.hh"
#include "poller.hh"
#include "scheduler.hh"
#include "socket.hh"
#include "timestamp.hh"

using namespace std;
using namespace PollerShortNames;

class DatagrumpSender
{
private:
  vector<unique_ptr<UDPSocket>> sockets_;
  vector<Controller> controllers_;
  vector<size_t> path_in_flight_;
  vector<uint64_t> path_unavailable_until_;
  vector<uint64_t> last_ack_;
  vector<uint64_t> timeout_before_id_;
  vector<uint64_t> recovery_before_id_;
  LossRecovery loss_recovery_;
  Scheduler scheduler_;

  uint64_t next_sequence_number_;
  uint64_t receiver_base_;
  uint64_t next_transmission_id_;
  unsigned int max_window_size_;
  bool debug_;
  int timeout_fd_;
  uint64_t timeout_events_;

  // Optional endpoint diagnostics. The first 8 bytes retain the old timeout
  // counter. Events use a separate budget from ordinary periodic samples.
  bool sampling_ = false;
  bool first_ack_seen_ = false;
  unsigned int ordinary_ = 0, retries_ = 0, timeouts_ = 0;
  uint64_t last_sample_ = 0, last_retry_ = 0, last_timeout_ = 0;
  enum Event : uint64_t { SENT, ACK, RETRY, TIMEOUT };
  void sample( const uint64_t now, const Event event, const uint64_t sequence,
               const uint16_t path, const uint64_t cumulative = NO_SEQUENCE_NUMBER,
               const uint64_t sack = 0 )
  {
    if ( not sampling_ ) {
      return;
    }
    const auto index = ordinary_ + retries_ + timeouts_;
    // A burst must not consume the whole timeline. After the detailed
    // budget is filled, retain the first event of each later second.
    if ( event == RETRY ) {
      if ( retries_ >= 768 and ( retries_ >= 912 or now / 1000 <= last_retry_ / 1000 ) ) { return; }
      last_retry_ = now;
      ++retries_;
    } else if ( event == TIMEOUT ) {
      if ( timeouts_ >= 256 and ( timeouts_ >= 400 or now / 1000 <= last_timeout_ / 1000 ) ) { return; }
      last_timeout_ = now;
      ++timeouts_;
    } else {
      const bool first_ack = event == ACK and not first_ack_seen_;
      first_ack_seen_ = first_ack_seen_ or first_ack;
      if ( ordinary_ >= 1536 or ( ordinary_ >= 24 and not first_ack and now < last_sample_ + 100 ) ) {
        return;
      }
      ++ordinary_;
      last_sample_ = now;
    }
    // One event, one simultaneous snapshot of the scheduler-visible state.
    // ACK path is the incoming path, even after a cross-path retry.
    // Use callback time: a queued ACK's kernel arrival can predate the last send.
    const auto observed = timestamp_ms();
    uint64_t row[18] = { observed, event, sequence, path, next_sequence_number_, cumulative, sack,
                         loss_recovery_.outstanding() };
    for ( size_t i = 0; i < controllers_.size() and i < 2; ++i ) {
      const Controller & c = controllers_[i];
      auto * state = row + 8 + 5 * i;
      state[0] = c.window_size();
      state[1] = path_in_flight_[i];
      state[2] = c.rtt_ms();
      state[3] = c.timeout_ms();
      state[4] = observed >= path_unavailable_until_[i];
    }
    const auto written = pwrite( timeout_fd_, row, sizeof row, 16 + index * sizeof row );
    if ( written != static_cast<ssize_t>( sizeof row ) ) {
      sampling_ = false;
    }
  }

  void record_timeout_count() const
  {
    if ( timeout_fd_ >= 0 ) {
      // Diagnostics only. Missing diagnostics must never affect the sender.
      const auto written = pwrite( timeout_fd_, &timeout_events_, sizeof timeout_events_, 0 );
      (void)written;
    }
  }

  static unsigned int read_positive_env( const char * name,
                                         const unsigned int default_value );
  static string path_env( const unsigned int path_id,
                          const char * suffix );

  vector<PathState> path_states() const;
  unsigned int total_window_size() const;
  bool window_is_open() const;
  int poll_timeout_ms() const;

  bool send_new_datagram();
  void retransmit_datagram( const InFlightPacket & old_packet );
  void process_ack( uint16_t receiving_path,
                    uint64_t timestamp,
                    const ContestMessage & ack );
  void process_expired_packets( uint64_t now );
  void fill_window();

public:
  DatagrumpSender( const char * host, const char * port, bool debug );
  int loop();
};

unsigned int DatagrumpSender::read_positive_env( const char * const name,
                                                 const unsigned int default_value )
{
  const char * value = getenv( name );
  if ( value == nullptr ) {
    return default_value;
  }

  try {
    const unsigned long parsed = stoul( value );
    if ( parsed == 0 or parsed > numeric_limits<unsigned int>::max() ) {
      throw invalid_argument( "value is outside the positive range" );
    }
    return static_cast<unsigned int>( parsed );
  } catch ( const exception & error ) {
    throw runtime_error( string( name ) + " is invalid: " + error.what() );
  }
}

string DatagrumpSender::path_env( const unsigned int path_id,
                                  const char * const suffix )
{
  return string( "SENDER_PATH_" ) + to_string( path_id ) + "_" + suffix;
}

DatagrumpSender::DatagrumpSender( const char * const host,
                                  const char * const port,
                                  const bool debug )
  : sockets_(),
    controllers_(),
    path_in_flight_(),
    path_unavailable_until_(),
    last_ack_(),
    timeout_before_id_(),
    recovery_before_id_(),
    loss_recovery_(),
    scheduler_(),
    next_sequence_number_( 0 ),
    receiver_base_( 0 ),
    next_transmission_id_( 0 ),
    max_window_size_( read_positive_env( "SENDER_MAX_WINDOW_SIZE", 1024 ) ),
    debug_( debug ),
    timeout_fd_( -1 ),
    timeout_events_( 0 )
{
  if ( const char * descriptor = getenv( "LAB_TIMEOUT_FD" ) ) {
    timeout_fd_ = stoi( descriptor );
    record_timeout_count();
    if ( timeout_fd_ >= 0 and getenv( "LAB_ENDPOINT_SAMPLES" ) ) {
      sampling_ = pwrite( timeout_fd_, "OSOPDAT2", 8, 8 ) == 8;
    }
  }
  const unsigned int path_count = read_positive_env( "SENDER_PATH_COUNT", 1 );
  if ( path_count > 16 ) {
    throw runtime_error( "SENDER_PATH_COUNT cannot exceed 16" );
  }

  sockets_.reserve( path_count );
  controllers_.reserve( path_count );
  path_in_flight_.assign( path_count, 0 );
  path_unavailable_until_.assign( path_count, 0 );
  last_ack_.assign( path_count, 0 );
  timeout_before_id_.assign( path_count, 0 );
  recovery_before_id_.assign( path_count, 0 );

  for ( unsigned int path_id = 0; path_id < path_count; ++path_id ) {
    const string host_name = [&] {
      const string variable = path_env( path_id, "HOST" );
      const char * value = getenv( variable.c_str() );
      return value == nullptr ? string( host ) : string( value );
    }();

    const string port_name = path_env( path_id, "PORT" );
    const char * configured_port = getenv( port_name.c_str() );
    const string port_value =
      configured_port == nullptr
      ? string( port )
      : string( configured_port );

    unique_ptr<UDPSocket> socket( new UDPSocket() );
    socket->set_timestamps();
    socket->connect( Address( host_name, port_value ) );
    sockets_.push_back( move( socket ) );
    controllers_.emplace_back( debug );

    cerr << "Sending path " << path_id << " to "
         << sockets_.back()->peer_address().to_string() << endl;
  }
}

vector<PathState> DatagrumpSender::path_states() const
{
  vector<PathState> result;
  const uint64_t now = timestamp_ms();
  for ( size_t i = 0; i < controllers_.size(); ++i ) {
    PathState state;
    state.path_id = static_cast<uint16_t>( i );
    state.available = now >= path_unavailable_until_.at( i );
    state.congestion_window = controllers_.at( i ).window_size();
    state.in_flight_packets = path_in_flight_.at( i );
    state.rtt_ms = controllers_.at( i ).rtt_ms();
    state.rto_ms = controllers_.at( i ).timeout_ms();
    state.last_ack_timestamp = last_ack_.at( i );
    result.push_back( state );
  }
  return result;
}

unsigned int DatagrumpSender::total_window_size() const
{
  unsigned int result = 0;
  for ( const auto & controller : controllers_ ) {
    const unsigned int window = controller.window_size();
    if ( numeric_limits<unsigned int>::max() - result < window ) {
      result = numeric_limits<unsigned int>::max();
      break;
    }
    result += window;
  }
  return min( max_window_size_, max( 1u, result ) );
}

bool DatagrumpSender::window_is_open() const
{
  // SACK frees congestion-window slots but cannot move the receive window.
  return next_sequence_number_ - receiver_base_ <= MAX_REORDER_DISTANCE
    and loss_recovery_.outstanding() < total_window_size();
}

int DatagrumpSender::poll_timeout_ms() const
{
  const uint64_t now = timestamp_ms();
  uint64_t wait = numeric_limits<uint64_t>::max();

  for ( const auto & controller : controllers_ ) {
    wait = min( wait, static_cast<uint64_t>( controller.timeout_ms() ) );
  }
  bool any_available = false;
  for ( const auto until : path_unavailable_until_ ) {
    if ( until > now ) {
      wait = min( wait, until - now );
    } else {
      any_available = true;
    }
  }

  // Already expired packets stay outstanding. Sleep until a path reopens
  // or an incoming ACK wakes poll(), instead of spinning on a past deadline.
  if ( not any_available ) {
    return static_cast<int>( min<uint64_t>( wait, 60000 ) );
  }
  const uint64_t deadline = loss_recovery_.next_deadline( now + wait );
  if ( deadline <= now ) {
    return 1; // A custom scheduler can also decline all available paths.
  }

  wait = min( wait, deadline - now );
  return static_cast<int>( min<uint64_t>( wait, 60000 ) );
}

bool DatagrumpSender::send_new_datagram()
{
  static const string dummy_payload(
    ContestMessage::MAX_DATAGRAM_SIZE - ContestMessage::WIRE_HEADER_SIZE, 'x' );

  PacketInfo candidate;
  candidate.sequence_number = next_sequence_number_;
  candidate.transmission_id = next_transmission_id_;
  candidate.wire_size = ContestMessage::WIRE_HEADER_SIZE + dummy_payload.size();
  const vector<PathState> paths = path_states();
  const uint16_t selected_path = scheduler_.choose_path( candidate, paths );
  if ( selected_path == NO_PATH ) {
    return false;
  }
  if ( selected_path >= sockets_.size() ) {
    throw runtime_error( "scheduler selected an invalid path" );
  }
  const PathState & path = paths.at( selected_path );
  if ( not path.available or path.in_flight_packets >= path.congestion_window ) {
    return false;
  }

  ContestMessage message( next_sequence_number_,
                          next_transmission_id_++,
                          selected_path,
                          dummy_payload );
  message.set_send_timestamp();
  const string wire_data = message.to_string();

  candidate.transmission_id = message.header.transmission_id;
  candidate.path_id = selected_path;
  candidate.send_timestamp = message.header.send_timestamp;
  candidate.wire_size = wire_data.size();

  sockets_.at( selected_path )->send( wire_data );
  loss_recovery_.remember( candidate,
                           wire_data,
                           controllers_.at( selected_path ).timeout_ms() );
  ++path_in_flight_.at( selected_path );
  controllers_.at( selected_path ).datagram_was_sent( candidate );
  ++next_sequence_number_;
  sample( candidate.send_timestamp, SENT, candidate.sequence_number, selected_path );
  return true;
}

void DatagrumpSender::retransmit_datagram( const InFlightPacket & old_packet )
{
  PacketInfo candidate = old_packet.info;
  candidate.retransmission = true;
  const vector<PathState> paths = path_states();
  const uint16_t selected_path = scheduler_.choose_path( candidate, paths );
  if ( selected_path == NO_PATH ) {
    return;
  }
  if ( selected_path >= sockets_.size() ) {
    throw runtime_error( "scheduler selected an invalid retransmission path" );
  }
  // A retry on its owner path reuses a slot. Moving it to another path
  // needs a free destination slot even if a custom scheduler ignores cwnd.
  const auto & target = paths.at( selected_path );
  if ( not target.available or ( selected_path != old_packet.info.path_id
                                 and target.in_flight_packets >= target.congestion_window ) ) {
    return;
  }

  ContestMessage message( old_packet.wire_data );
  message.header.transmission_id = next_transmission_id_++;
  message.header.path_id = selected_path;
  message.set_send_timestamp();
  const string wire_data = message.to_string();

  candidate.transmission_id = message.header.transmission_id;
  candidate.path_id = selected_path;
  candidate.send_timestamp = message.header.send_timestamp;
  candidate.wire_size = wire_data.size();

  sockets_.at( selected_path )->send( wire_data );
  if ( old_packet.info.path_id != selected_path ) {
    candidate.crossed_paths = true;
    if ( path_in_flight_.at( old_packet.info.path_id ) > 0 ) {
      --path_in_flight_.at( old_packet.info.path_id );
    }
    ++path_in_flight_.at( selected_path );
  }
  loss_recovery_.mark_retransmitted( old_packet.info.sequence_number,
                                     candidate,
                                     wire_data,
                                     controllers_.at( selected_path ).timeout_ms() );
  controllers_.at( selected_path ).datagram_was_sent( candidate );
  sample( candidate.send_timestamp, RETRY, candidate.sequence_number, selected_path );
}

namespace {
AckInfo make_ack_info( const PacketInfo & packet, const ContestMessage & ack,
                       const uint64_t timestamp )
{
  const bool current = packet.transmission_id == ack.header.transmission_id
    and packet.path_id == ack.header.path_id;
  const bool earlier = packet.retransmission
    and ack.header.transmission_id < packet.transmission_id
    and ( packet.crossed_paths or packet.path_id == ack.header.path_id );
  const bool direct = packet.sequence_number == ack.header.sequence_number
    and ( current or earlier );

  AckInfo info;
  info.sequence_number_acked = packet.sequence_number;
  info.timestamp_ack_received = timestamp;
  info.selective_ack_bitmap = ack.header.ack_bitmap;
  info.acked_packet_was_retransmitted = packet.retransmission;
  info.path_id = direct ? ack.path_id() : packet.path_id;
  info.send_timestamp_acked = direct and earlier ? ack.header.ack_send_timestamp : packet.send_timestamp;
  info.recv_timestamp_valid = direct and ack.header.ack_recv_timestamp != NO_TIMESTAMP;
  if ( info.recv_timestamp_valid ) {
    info.recv_timestamp_acked = ack.header.ack_recv_timestamp;
  }
  info.rtt_sample_valid = direct and current and not packet.retransmission;
  // A cumulative ACK/SACK alone cannot identify which copy won across paths.
  // A cumulative ACK can release slots for abandoned data. Even if the
  // first ACK after a skip was lost, later ACKs still carry the boundary.
  const bool uncertain = packet.crossed_paths or packet.sequence_number < ack.header.ack_resume_sequence;
  info.newly_acked = uncertain and not direct ? 0 : 1;
  return info;
}
}

void DatagrumpSender::process_ack( const uint16_t receiving_path,
                                   const uint64_t timestamp,
                                   const ContestMessage & ack )
{
  if ( not ack.is_ack() or ack.header.path_id != receiving_path
       or ( ack.header.ack_resume_sequence
            and ( ack.header.ack_sequence_number == NO_SEQUENCE_NUMBER
                  or ack.header.ack_resume_sequence > ack.header.ack_sequence_number + 1 ) )
       or ( ack.header.ack_sequence_number != NO_SEQUENCE_NUMBER
            and ack.header.ack_sequence_number >= next_sequence_number_ ) ) {
    throw runtime_error( "invalid ACK path or sequence" );
  }
  last_ack_.at( receiving_path ) = timestamp;
  path_unavailable_until_.at( receiving_path ) = 0;
  if ( ack.header.ack_sequence_number != NO_SEQUENCE_NUMBER ) {
    receiver_base_ = max( receiver_base_, ack.header.ack_sequence_number + 1 );
  }

  const vector<InFlightPacket> acknowledged =
    loss_recovery_.acknowledge_cumulative( ack.header.ack_sequence_number,
                                           ack.header.ack_bitmap,
                                           ack.header.sequence_number );

  for ( const auto & packet : acknowledged ) {
    // The latest attempt owns the one logical slot, even if an earlier
    // attempt on a different path triggered the ACK.
    auto & outstanding = path_in_flight_.at( packet.info.path_id );
    if ( outstanding > 0 ) {
      --outstanding;
    }
    const AckInfo info = make_ack_info( packet.info, ack, timestamp );
    if ( info.newly_acked ) {
      controllers_.at( info.path_id ).ack_received( info );
    }
  }
  sample( timestamp, ACK, ack.header.sequence_number, receiving_path,
          ack.header.ack_sequence_number, ack.header.ack_bitmap );
}

void DatagrumpSender::process_expired_packets( const uint64_t now )
{
  const vector<InFlightPacket> expired_packets = loss_recovery_.expired( now );
  // Account for one loss event per flight. A retransmission sent in the
  // same millisecond has a new transmission ID and must get its own RTO.
  for ( const auto & packet : expired_packets ) {
    const auto path = packet.info.path_id;
    if ( packet.deadline_ms > now or packet.info.transmission_id < timeout_before_id_.at( path ) ) {
      continue;
    }
    controllers_.at( path ).timeout_expired( now );
    ++timeout_events_;
    record_timeout_count();
    timeout_before_id_.at( path ) = recovery_before_id_.at( path ) = next_transmission_id_;
    if ( controllers_.size() > 1 and last_ack_.at( path ) <= packet.info.send_timestamp ) {
      path_unavailable_until_.at( path ) =
        now + min( controllers_.at( path ).timeout_ms(), 1000u );
    }
    sample( now, TIMEOUT, packet.info.sequence_number, path );
  }
  // A policy can return a packet before its deadline (e.g. a SACK gap).
  // Do not mark a live path unavailable, or suppress a later genuine timeout.
  for ( const auto & packet : expired_packets ) {
    const auto path = packet.info.path_id;
    if ( packet.deadline_ms > now and packet.info.transmission_id >= recovery_before_id_.at( path ) ) {
      controllers_.at( path ).packet_lost( packet.info.sequence_number );
      recovery_before_id_.at( path ) = next_transmission_id_;
    }
  }
  // Decide availability for the entire batch before routing its first retry.
  for ( const auto & packet : expired_packets ) {
    retransmit_datagram( packet );
  }
}

void DatagrumpSender::fill_window()
{
  while ( window_is_open() and send_new_datagram() ) {}
}

int DatagrumpSender::loop()
{
  Poller poller;

  for ( size_t path_id = 0; path_id < sockets_.size(); ++path_id ) {
    const uint16_t receiving_path = static_cast<uint16_t>( path_id );
    poller.add_action( Action( *sockets_.at( path_id ), Direction::In,
                               [this, receiving_path] () {
      const UDPSocket::received_datagram received = sockets_.at( receiving_path )->recv();
      const ContestMessage ack( received.payload );
      process_ack( receiving_path, received.timestamp, ack );
      return ResultType::Continue;
    } ) );
  }

  while ( true ) {
    // Give pending retries first use of a slot released by an ACK.
    process_expired_packets( timestamp_ms() );
    fill_window();

    const auto result = poller.poll( poll_timeout_ms() );
    if ( result.result == PollResult::Exit ) {
      return result.exit_status;
    }
  }
}

int main( int argc, char * argv[] )
{
  setvbuf( stdout, nullptr, _IOLBF, 0 );
  if ( argc != 3 and argc != 4 ) {
    cerr << "Usage: " << argv[ 0 ] << " HOST PORT [debug]" << endl;
    return EXIT_FAILURE;
  }

  try {
    const bool debug = argc == 4 and string( argv[ 3 ] ) == "debug";
    DatagrumpSender sender( argv[ 1 ], argv[ 2 ], debug );
    return sender.loop();
  } catch ( const exception & error ) {
    cerr << "sender error: " << error.what() << endl;
    return EXIT_FAILURE;
  }
}
