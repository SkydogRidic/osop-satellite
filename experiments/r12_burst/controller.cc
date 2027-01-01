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
constexpr double QUEUE_BUDGET_MS = 9.0;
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
  const double candidate = ceil(
    max( srtt_ + max( 10.0, 4.0 * rttvar_ ),
         ( path_id_ == 0 ? 1.08 : 1.05 ) * srtt_ + 10.0 ) );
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
    // Do not let a wall-clock step pin an old peak for seconds.
    rate_samples_.clear();
    crossing_epoch_ = now_ms;
    guard_until_ = 0;
    crossings_ = 0;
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
  if ( queued_ms >= 2 and queued_ms < 25 ) {
    // Bound a remembered rate by actual flight, not an isolated ACK burst.
    const double flight = min( cwnd_, sample_pps * min_rtt_ms_ / 1000.0 );
    service_flight_ = max( service_flight_, flight );
  }
  if ( queued_ms > 10.0 ) {
    startup_ = false;
  }
  // Allow the short path a little more flight when it has ample service.
  // Its packets otherwise arrive far ahead of adjacent long-path data.
  // Limit the extra queue in BOTH time and packets; remove it on a rate cut.
  const double lead = path_id_ == 0 and sample_pps >= 1000.0 and queued_ms < 30.0
    ? min( 12.0, 18000.0 / delivery_rate_pps_ ) : 0.0;
  const double horizon = startup_ ? STARTUP_GAIN * min_rtt_ms_
                                  : min_rtt_ms_ + QUEUE_BUDGET_MS + lead;
  const double target = delivery_rate_pps_ * horizon / 1000.0;
  // A sharp rate drop plus a standing queue invalidates the recent peak.
  // Retain some probing room to avoid locking onto one short ACK drought.
  if ( queued_ms > 25.0 and sample_pps < 0.65 * delivery_rate_pps_ ) {
    rate_samples_.clear();
    rate_samples_.emplace_back( now_ms, sample_pps );
    cwnd_ = max( 16.0, 1.2 * sample_pps * min_rtt_ms_ / 1000.0 );
    last_control_ms_ = now_ms;
    return;
  }
  const double ceiling = queued_ms < 5.0 ? 1.5 * target : target;
  cwnd_ = max( 16.0, min( 4096.0, max( target, min( cwnd_, ceiling ) ) ) );
  last_control_ms_ = now_ms;
}

// Estimate service from the receiver's dispersion of one compact original
// flight. No clock synchronization is needed: both endpoints of the time
// difference are on the receiver. Never count SACK credit or retransmits.
void Controller::observe_train( const AckInfo & ack )
{
  if ( train_count_ >= 48 or not ack.recv_timestamp_valid or not have_min_rtt_ ) {
    return;
  }
  if ( train_count_ == 0 ) {
    train_sent_ = ack.send_timestamp_acked;
    train_received_ = ack.recv_timestamp_acked;
  }
  if ( ++train_count_ != 48 or ack.send_timestamp_acked < train_sent_
       or ack.send_timestamp_acked - train_sent_ > 5
       or ack.recv_timestamp_acked < train_received_ + 8 ) {
    return;
  }
  const double rate = ( train_count_ - 1.0 ) / ( ack.recv_timestamp_acked - train_received_ + 1 );
  const double estimate = min( 10 * cwnd_, rate * min_rtt_ms_ );
  if ( estimate > 2 * cwnd_ ) {
    ramp_start_ = ack.timestamp_ack_received;
    ramp_rate_ = rate;
    ramp_base_ = cwnd_;
    train_bdp_ = estimate;
    cwnd_ = estimate;
    startup_ = false;
  }
}

// A drained low-rate path may again serve a compact train. Probe back
// towards the previously sustained flight only if receiver dispersion
// AND a low current RTT corroborate recovery. Pace the *additional* flight.
void Controller::observe_refill( const AckInfo & ack )
{
  const auto now = ack.timestamp_ack_received;
  if ( ramp_rate_ > 0 or not ack.recv_timestamp_valid or not have_min_rtt_
       or now < retry_ramp_after_ or cwnd_ > service_flight_ * 0.5 ) {
    dispersion_.clear();
    return;
  }
  const auto rx = ack.recv_timestamp_acked;
  if ( not dispersion_.empty() and rx < dispersion_.back() ) { dispersion_.clear(); }
  dispersion_.push_back( rx );
  if ( dispersion_.size() < 6 ) { return; }
  const auto span = rx - dispersion_.front();
  dispersion_.pop_front();
  const auto rtt = now - ack.send_timestamp_acked;
  if ( rtt < min_rtt_ms_ or rtt > min_rtt_ms_ + 8 or srtt_ > min_rtt_ms_ + 20
       or 5.0 * min_rtt_ms_ < 0.55 * service_flight_ * ( span + 1.0 ) ) { return; }
  ramp_start_ = now;
  ramp_base_ = cwnd_;
  cwnd_ = 0.94 * service_flight_;
  ramp_rate_ = ( cwnd_ - ramp_base_ ) / min_rtt_ms_;
  retry_ramp_after_ = now + 6 * min_rtt_ms_;
  rate_samples_.clear();
  startup_ = false;
}

unsigned int Controller::window_size() const
{
  double bounded = max( 1.0, min( cwnd_, 65536.0 ) );
  if ( ramp_rate_ > 0 ) {
    const uint64_t now = timestamp_ms();
    const uint64_t growth = now > ramp_start_ + 5 ? now - ramp_start_ - 5 : 0;
    bounded = min( bounded, ramp_base_ + growth * ramp_rate_ );
  }
  if ( debug_ ) {
    cerr << "Current congestion window is " << bounded << endl;
  }
  return static_cast<unsigned int>( bounded );
}

void Controller::datagram_was_sent( const PacketInfo & packet )
{
  ++sent_attempts_;
  // A concentrated wave of migrated retries can temporarily occupy the
  // surviving queue. Isolated reinjections do not trigger this guard.
  if ( packet.retransmission and packet.crossed_paths and have_min_rtt_ ) {
    if ( packet.send_timestamp >= crossing_epoch_ + min_rtt_ms_ ) {
      crossing_epoch_ = packet.send_timestamp;
      crossings_ = 0;
    }
    if ( ++crossings_ >= 12 ) {
      guard_until_ = packet.send_timestamp + 4 * min_rtt_ms_;
    }
  }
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

  // Kernel receive times can step back, then be clamped to zero until
  // wall time catches up. Zero is a legitimate first SEND timestamp, but
  // ACKs on this plateau have no usable interval or bandwidth information.
  const auto now = ack.timestamp_ack_received;
  if ( not now or now + 2 < feedback_clock_ ) {
    reset_at_ = now;
    reset_seen_ = true;
    dispersion_.clear();
    retry_ramp_after_ = now + min_rtt_ms_;
    last_queued_ = 0;
    rate_samples_.clear();
    rate_acked_ = rate_start_ms_ = 0;
    crossings_ = 0;
    guard_until_ = crossing_epoch_ = 0;
    if ( ramp_rate_ > 0 ) {
      cwnd_ = ramp_base_;
      ramp_rate_ = 0;
    }
  }
  feedback_clock_ = now;
  if ( not now ) { return; }

  if ( ack.rtt_sample_valid and not ack.acked_packet_was_retransmitted
       and ( not reset_seen_ or ack.send_timestamp_acked > reset_at_ )
       and ack.timestamp_ack_received >= ack.send_timestamp_acked ) {
    update_rtt( ack.timestamp_ack_received - ack.send_timestamp_acked );
    observe_train( ack );
    observe_refill( ack );
    if ( have_min_rtt_ and srtt_ >= min_rtt_ms_ + 5.0 ) { last_queued_ = now; }
    // Clock growth with direct ACKs, not a whole BDP step in one burst.
    // Re-open probing whenever the queue drains after a rate transition.
    if ( ramp_rate_ == 0 and have_min_rtt_ and srtt_ < min_rtt_ms_ + 5.0 ) {
      double step = srtt_ < min_rtt_ms_ + 2.0 ? 0.5 : 0.125;
      // Close to the measured flight, a half-packet per echo can inject
      // half a BDP before feedback. Probe at most one queue budget per RTT.
      // After a sustained rate cut, the startup estimate is no longer the
      // knee. Bound growth near the *current* flight for one feedback cycle
      // after the queue drains. Persistent low delay or a verified compact
      // train still permits a fast return to the old rate.
      const bool reduced = service_flight_ > 2 * cwnd_ and last_queued_
        and now >= last_queued_ and now - last_queued_ <= min_rtt_ms_
        and have_rate_ and cwnd_ >= 0.8 * delivery_rate_pps_ * min_rtt_ms_ / 1000.0;
      if ( reduced or ( train_bdp_ > 0 and cwnd_ >= 0.8 * train_bdp_ ) ) {
        step = min( step, QUEUE_BUDGET_MS / min_rtt_ms_ );
      }
      cwnd_ = min( 4096.0, cwnd_ + step );
    }
  }

  if ( last_ack_sequence_ == NO_SEQUENCE_NUMBER
       or ack.sequence_number_acked > last_ack_sequence_ ) {
    last_ack_sequence_ = ack.sequence_number_acked;
  }
  last_ack_timestamp_ = ack.timestamp_ack_received;
  acked_packets_ += ack.newly_acked;
  if ( ramp_rate_ > 0 ) {
    // Do not interpret the idle interval before the first echo as low
    // capacity. Stop on a clock step or on strong contrary queue evidence.
    rate_acked_ = 0;
    rate_start_ms_ = last_ack_timestamp_;
    if ( last_ack_timestamp_ >= ramp_start_ and last_ack_timestamp_ < ramp_start_ + min_rtt_ms_
         and srtt_ < min_rtt_ms_ + 30 ) {
      return;
    }
    if ( last_ack_timestamp_ < ramp_start_ or srtt_ >= min_rtt_ms_ + 30 ) {
      cwnd_ = ramp_base_;
    }
    ramp_rate_ = 0;
  }
  adjust_window( ack.timestamp_ack_received, ack.newly_acked );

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
  uint64_t floor = MIN_RTO_MS;
  if ( guard_until_ and timestamp_ms() < guard_until_ ) {
    floor = min<uint64_t>( MAX_RTO_MS, min_rtt_ms_ * 180 / 100 );
  }
  return static_cast<unsigned int>( max<uint64_t>( floor, rto_ms_ ) );
}
