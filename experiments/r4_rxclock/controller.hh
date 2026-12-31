#ifndef CONTROLLER_HH
#define CONTROLLER_HH

#include "packet_info.hh"

class Controller
{
  // Arrival-rate measurement uses only differences on the receiver clock.
  uint64_t start_rx_ = NO_TIMESTAMP;
  unsigned int count_ = 0;
  double rate_ = 0;
  double window_ = 4;
  double target_ = 64;
  double srtt_ = 0;
  double base_ = 0;
  double jitter_ = 0;
  double previous_queue_ = 0;
  unsigned int timeout_ = 300;
  uint16_t path_ = NO_PATH;

  void sample_rate( uint64_t rx );

public:
  explicit Controller( bool debug );
  unsigned int window_size() const;
  void datagram_was_sent( const PacketInfo & packet );
  void ack_received( const AckInfo & ack );
  void timeout_expired( uint64_t now );
  void packet_lost( uint64_t sequence_number );
  unsigned int timeout_ms() const { return timeout_; }
  uint64_t rtt_ms() const { return static_cast<uint64_t>( srtt_ ); }
  double congestion_window() const { return window_; }
};

#endif
