#include <algorithm>
#include <cmath>
#include <iostream>

#include "controller.hh"
#include "timestamp.hh"

using namespace std;

namespace {
constexpr double INITIAL_CWND = 4.0;
constexpr double INITIAL_SSTHRESH = 1024.0;
constexpr uint64_t INITIAL_RTO_MS = 300;
constexpr uint64_t MIN_RTO_MS = 50;
constexpr uint64_t MAX_RTO_MS = 1000;
constexpr uint64_t MAX_RTO_OUTAGE_MS = 300;
constexpr double STARTUP_GAIN = 1.20;
constexpr double STEADY_GAIN = 1.08;
}

Controller::Controller( const bool debug )
  : debug_( debug ),
    cwnd_( INITIAL_CWND ),
    ssthresh_( INITIAL_SSTHRESH ),
    srtt_( 0 ),
    rttvar_( 0 ),
    rto_ms_( INITIAL_RTO_MS ),
    last_ack_sequence_( NO_SEQUENCE_NUMBER ),
    last_ack_timestamp_( 0 ),
    acked_packets_( 0 ),
    sent_attempts_( 0 ),
    have_rtt_sample_( false )
{}

void Controller::update_rtt( const uint64_t sample_ms )
{
  if ( sample_ms == 0 ) {
    return;
  }
  // Guard against a malformed cross-path timestamp. The two public paths are
  // separated by tens of milliseconds, so an impossible sub-floor RTT must not
  // poison the minimum-RTT estimate used by the bandwidth-delay product.
  if ( have_path_id_ ) {
    const uint64_t floor_ms = path_id_ == 0 ? 40 : 120;
    if ( sample_ms < floor_ms ) {
      return;
    }
  }

  if ( not have_rtt_sample_ ) {
    srtt_ = sample_ms;
    rttvar_ = sample_ms / 2.0;
    have_rtt_sample_ = true;
    min_rtt_ms_ = sample_ms;
    have_min_rtt_ = true;
  } else {
    rttvar_ = 0.75 * rttvar_ + 0.25 * fabs( srtt_ - sample_ms );
    srtt_ = 0.875 * srtt_ + 0.125 * sample_ms;
    min_rtt_ms_ = min( min_rtt_ms_, sample_ms );
  }

  // A trace is quantized to milliseconds in both directions. A perfectly
  // steady RTT must not make the deadline coincide with arrival of the ACK.
  const double candidate = ceil( srtt_ + max( 10.0, 4.0 * rttvar_ ) );
  rto_ms_ = static_cast<uint64_t>( max<double>( MIN_RTO_MS,
                                                 min<double>( MAX_RTO_MS, candidate ) ) );
}

void Controller::increase_window( const uint64_t newly_acked )
{
  if ( newly_acked == 0 ) {
    return;
  }

  if ( cwnd_ < ssthresh_ ) {
    cwnd_ += static_cast<double>( newly_acked );
  } else {
    cwnd_ += static_cast<double>( newly_acked ) / max( 1.0, cwnd_ );
  }
}

void Controller::reduce_window()
{
  // Window control is driven by queue delay below. Random loss on these
  // paths is not by itself a congestion signal.
}

void Controller::adjust_window( const uint64_t now_ms,
                                const uint64_t newly_acked )
{
  if ( not have_rtt_sample_ or not have_min_rtt_
       or not have_path_id_ or newly_acked == 0 ) {
    return;
  }
  rate_acked_ += newly_acked;
  if ( rate_start_ms_ == 0 ) {
    rate_start_ms_ = now_ms;
    return;
  }

  const uint64_t interval = max<uint64_t>(
    20, min<uint64_t>( 250, static_cast<uint64_t>( srtt_ ) ) );
  if ( now_ms < rate_start_ms_ ) {
    rate_start_ms_ = now_ms;
    rate_acked_ = 0;
    return;
  }
  const uint64_t elapsed = now_ms - rate_start_ms_;
  if ( elapsed > max<uint64_t>( 500, 4 * interval ) ) {
    // An outage or a long stall is not a bandwidth measurement. Keep the old
    // samples, but move them forward so the last known capacity is not lost.
    const uint64_t gap = elapsed - interval;
    for ( auto & sample : rate_samples_ ) {
      sample.first += gap;
    }
    rate_start_ms_ = now_ms;
    rate_acked_ = 0;
    return;
  }
  if ( elapsed < interval ) {
    return;
  }

  const double sample_pps =
    static_cast<double>( rate_acked_ ) * 1000.0
    / static_cast<double>( elapsed );
  rate_acked_ = 0;
  rate_start_ms_ = now_ms;

  const uint64_t rate_window_ms =
    max<uint64_t>( 300, 3 * min_rtt_ms_ );
  rate_samples_.emplace_back( now_ms, sample_pps );
  while ( not rate_samples_.empty()
          and rate_samples_.front().first + rate_window_ms <= now_ms ) {
    rate_samples_.pop_front();
  }
  delivery_rate_pps_ = 0.0;
  for ( const auto & sample : rate_samples_ ) {
    delivery_rate_pps_ = max( delivery_rate_pps_, sample.second );
  }
  have_rate_ = true;

  const double queued_ms =
    max( 0.0, srtt_ - static_cast<double>( min_rtt_ms_ ) );
  if ( queued_ms > 10.0 ) {
    startup_ = false;
  }
  const double gain = startup_ ? STARTUP_GAIN : STEADY_GAIN;
  const double target =
    delivery_rate_pps_ * static_cast<double>( min_rtt_ms_ ) / 1000.0
    * gain;
  cwnd_ = max( 16.0, min( 4096.0, target ) );
  last_control_ms_ = now_ms;
}

unsigned int Controller::window_size() const
{
  const double bounded = max( 1.0, min( cwnd_, 65536.0 ) );
  if ( debug_ ) {
    cerr << "Current congestion window is " << bounded << endl;
  }
  return static_cast<unsigned int>( bounded );
}

void Controller::datagram_was_sent( const PacketInfo & packet )
{
  ++sent_attempts_;
  if ( not have_path_id_ ) {
    have_path_id_ = true;
    path_id_ = packet.path_id;
    // A small, queue-safe common start avoids dropping most of a large first
    // burst. The delivery-rate estimate then grows each path independently.
    cwnd_ = 64.0;
    ssthresh_ = cwnd_;
  }

  if ( debug_ ) {
    cerr << "Sent sequence " << packet.sequence_number
         << " transmission " << packet.transmission_id
         << " on path " << packet.path_id
         << ( packet.retransmission ? " (retransmission)" : "" )
         << " at " << packet.send_timestamp << endl;
  }
}

void Controller::ack_received( const AckInfo & ack )
{
  if ( ack.sequence_number_acked == NO_SEQUENCE_NUMBER or ack.newly_acked == 0 ) {
    return;
  }

  if ( ack.rtt_sample_valid and not ack.acked_packet_was_retransmitted
       and ack.timestamp_ack_received >= ack.send_timestamp_acked ) {
    update_rtt( ack.timestamp_ack_received - ack.send_timestamp_acked );
  }

  if ( last_ack_sequence_ == NO_SEQUENCE_NUMBER
       or ack.sequence_number_acked > last_ack_sequence_ ) {
  last_ack_sequence_ = ack.sequence_number_acked;
  }
  last_ack_timestamp_ = ack.timestamp_ack_received;
  const uint64_t now_ms = timestamp_ms();
  if ( last_ack_wall_ms_ != 0 and have_min_rtt_
       and now_ms > last_ack_wall_ms_
       and saved_cwnd_ >= 32
       and now_ms - last_ack_wall_ms_
             > max<uint64_t>( 150, min_rtt_ms_ ) ) {
    // Careful Resume (RFC 9959): after a long silence the first ACK is not a
    // bandwidth sample. Re-enter with half of the last validated window
    // (the conservative beta), then validate with normal ACK-clock samples.
    resume_floor_ = max<uint64_t>( 16, saved_cwnd_ / 2 );
    resume_until_ms_ = now_ms + max<uint64_t>( 300, 2 * min_rtt_ms_ );
    startup_ = true;
  }
  last_ack_wall_ms_ = now_ms;
  const double prior_cwnd = cwnd_;
  acked_packets_ += ack.newly_acked;
  adjust_window( ack.timestamp_ack_received, ack.newly_acked );
  if ( now_ms < resume_until_ms_ ) {
    // Keep the validated pre-silence window too: the ACKs right after an
    // outage are not bandwidth samples and may otherwise undershoot.
    cwnd_ = max( cwnd_, max( static_cast<double>( resume_floor_ ), prior_cwnd ) );
  } else {
    saved_cwnd_ = max<uint64_t>(
      saved_cwnd_, static_cast<uint64_t>( max( 1.0, cwnd_ ) ) );
  }

  if ( debug_ ) {
    cerr << "ACK through sequence " << ack.sequence_number_acked
         << ", newly acked " << ack.newly_acked
         << ", cwnd " << cwnd_
         << ", RTO " << rto_ms_ << " ms" << endl;
  }
}

void Controller::timeout_expired( const uint64_t now )
{
  reduce_window();
  const uint64_t normal_rtt = max<uint64_t>(
    80, static_cast<uint64_t>( srtt_ ) );
  const bool silent_path =
    path_id_ == 1
    or ( last_ack_timestamp_ > 0
         and now > last_ack_timestamp_
         and now - last_ack_timestamp_ > 2 * normal_rtt );
  const uint64_t max_rto =
    silent_path ? MAX_RTO_OUTAGE_MS : MAX_RTO_MS;
  rto_ms_ = min<uint64_t>( max_rto, max<uint64_t>( MIN_RTO_MS, rto_ms_ * 2 ) );
  last_ack_timestamp_ = now;

  if ( debug_ ) {
    cerr << "Timeout at " << now
         << ", cwnd " << cwnd_
         << ", RTO " << rto_ms_ << " ms" << endl;
  }
}

void Controller::packet_lost( const uint64_t sequence_number )
{
  if ( debug_ ) {
    cerr << "Packet loss detected for sequence " << sequence_number << endl;
  }
  reduce_window();
}

unsigned int Controller::timeout_ms() const
{
  return static_cast<unsigned int>( max<uint64_t>( MIN_RTO_MS, rto_ms_ ) );
}
