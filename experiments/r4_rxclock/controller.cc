#include "controller.hh"
#include <algorithm>
#include <cmath>

using namespace std;

Controller::Controller( bool ) {}

unsigned int Controller::window_size() const
{
  return static_cast<unsigned int>( window_ );
}

void Controller::datagram_was_sent( const PacketInfo & packet )
{
  if ( path_ == NO_PATH ) {
    path_ = packet.path_id;
    window_ = 64;
  }
}

void Controller::sample_rate( const uint64_t rx )
{
  if ( start_rx_ == NO_TIMESTAMP or rx < start_rx_ or rx - start_rx_ > 2 * base_ ) {
    start_rx_ = rx;
    count_ = 0;
    return;
  }
  ++count_;
  const auto elapsed = rx - start_rx_;
  if ( elapsed < 16 ) {
    return;
  }
  const double instant = static_cast<double>( count_ ) / elapsed;
  count_ = 0;
  start_rx_ = rx;

  const double queue = max( 0.0, srtt_ - base_ );
  const double gradient = queue - previous_queue_;
  previous_queue_ = queue;
  // Follow a faster train quickly. Only a rising/standing queue justifies
  // interpreting a sparse train as reduced service rather than sender idling.
  const bool congested = queue > 24 or ( queue > 12 and gradient > 4 );
  const double weight = congested ? 0.65 : ( instant > rate_ ? 0.4 : 0.025 );
  rate_ = rate_ == 0 ? instant : rate_ + weight * ( instant - rate_ );
  const double budget = congested ? 2.0 : 8.0;
  target_ = max( 16.0, min( 2048.0, rate_ * ( base_ + budget ) * 1.05 ) );
}

void Controller::ack_received( const AckInfo & ack )
{
  if ( not ack.newly_acked or not ack.rtt_sample_valid or ack.acked_packet_was_retransmitted
       or ack.timestamp_ack_received <= ack.send_timestamp_acked ) {
    return;
  }
  const double rtt = ack.timestamp_ack_received - ack.send_timestamp_acked;
  if ( rtt < ( path_ == 0 ? 40 : 120 ) ) {
    return;
  }
  if ( srtt_ == 0 ) {
    srtt_ = base_ = rtt;
    jitter_ = rtt / 2;
  }
  jitter_ += 0.25 * ( abs( srtt_ - rtt ) - jitter_ );
  srtt_ += 0.125 * ( rtt - srtt_ );
  // Filter single low timestamps; let an old propagation floor drift up.
  base_ = min( base_ + 0.0002, srtt_ );
  timeout_ = static_cast<unsigned int>( min( 1000.0, ceil( srtt_ + max( 4 * jitter_, 10 + 0.06 * srtt_ ) ) ) );
  if ( ack.recv_timestamp_valid ) {
    sample_rate( ack.recv_timestamp_acked );
  }
  // Slew toward the target per direct ACK rather than bursting on an epoch.
  const double queue = srtt_ - base_;
  const double step = queue < 3 ? 0.8 : ( queue < 9 ? 0.25 : 0.04 );
  if ( window_ < target_ ) {
    window_ = min( target_, window_ + step );
  } else if ( queue < 3 ) {
    window_ = min( 2048.0, window_ + 0.15 );
  } else {
    window_ = max( target_, window_ - ( queue > 20 ? 2.0 : 0.12 ) );
  }
}

void Controller::timeout_expired( uint64_t )
{
  timeout_ = min( 300u, timeout_ * 2 );
}

void Controller::packet_lost( uint64_t ) {}
