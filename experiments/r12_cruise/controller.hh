#ifndef CONTROLLER_HH
#define CONTROLLER_HH

#include <cstdint>
#include <deque>
#include <utility>

#include "packet_info.hh"

/* Congestion controller.
 *
 * The controller owns congestion state and returns decisions.  It does not
 * own packet bytes and it never sends on a socket.  Keeping the state in the
 * object, instead of file globals, allows one controller per path.
 */
class Controller
{
private:
  bool debug_;
  double cwnd_;
  double ssthresh_;
  double srtt_;
  double rttvar_;
  uint64_t rto_ms_;
  uint64_t last_ack_sequence_;
  uint64_t last_ack_timestamp_;
  uint64_t acked_packets_;
  uint64_t sent_attempts_;
  bool have_rtt_sample_;
  bool have_path_id_ = false;
  uint16_t path_id_ = NO_PATH;
  bool have_min_rtt_ = false;
  uint64_t min_rtt_ms_ = 0;
  uint64_t last_control_ms_ = 0;
  uint64_t rate_start_ms_ = 0;
  uint64_t rate_acked_ = 0;
  uint64_t feedback_clock_ = 0;
  uint64_t reset_at_ = 0;
  bool reset_seen_ = false;
  double delivery_rate_pps_ = 0.0;
  bool have_rate_ = false;
  std::deque<std::pair<uint64_t, double>> rate_samples_{};
  bool startup_ = true;
  uint64_t crossing_epoch_ = 0;
  unsigned int crossings_ = 0;
  uint64_t guard_until_ = 0;
  unsigned int train_count_ = 0;
  uint64_t train_sent_ = 0;
  uint64_t train_received_ = 0;
  uint64_t ramp_start_ = 0;
  double ramp_base_ = 0.0;
  double ramp_rate_ = 0.0;
  double train_bdp_ = 0.0;
  double service_flight_ = 0.0;
  std::deque<uint64_t> dispersion_{};
  uint64_t retry_ramp_after_ = 0;
  uint64_t last_queued_ = 0;

  void observe_refill( const AckInfo & ack );
  void observe_train( const AckInfo & ack );
  void update_rtt( uint64_t sample_ms );
  void increase_window( uint64_t newly_acked );
  void reduce_window();
  void adjust_window( uint64_t now_ms, uint64_t newly_acked );

public:
  explicit Controller( bool debug = false );

  unsigned int window_size() const;

  void datagram_was_sent( const PacketInfo & packet );
  void ack_received( const AckInfo & ack );
  void timeout_expired( uint64_t now );
  void packet_lost( uint64_t sequence_number );

  unsigned int timeout_ms() const;
  uint64_t rtt_ms() const { return have_rtt_sample_ ? static_cast<uint64_t>( srtt_ ) : 0; }
  double congestion_window() const { return cwnd_; }
};

#endif /* CONTROLLER_HH */
