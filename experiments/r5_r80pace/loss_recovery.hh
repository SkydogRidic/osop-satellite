#ifndef LOSS_RECOVERY_HH
#define LOSS_RECOVERY_HH

#include <cstdint>
#include <map>
#include <string>
#include <vector>

#include "packet_info.hh"

/* The in-flight packet table is the sender's authoritative record of logical
 * data packets that have been sent but not cumulatively acknowledged.  A
 * retransmission keeps the sequence_number and changes transmission_id.
 */
struct InFlightPacket
{
  PacketInfo info{};
  std::string wire_data{};
  uint64_t deadline_ms = 0;
  unsigned int retransmission_count = 0;
  // A SACK can reveal a hole before its RTO expires. Accumulate evidence for
  // the earliest outstanding hole and allow the sender to repair it early.
  unsigned int sack_evidence = 0;
  bool sack_retry = false;
  bool sack_retry_used = false;
  uint64_t early_retry_after_ms = 0;
};

class LossRecovery
{
private:
  std::map<uint64_t, InFlightPacket> packets_{};
  std::map<uint16_t, double> path_rtt_ms_{};
  // ACK credits are returned at the observed path capacity rather than all at
  // the ACK instant. This spreads the refill burst after a cumulative jump.
  std::map<uint16_t, uint64_t> path_flight_{};
  std::map<uint16_t, uint64_t> path_max_flight_{};
  std::map<uint16_t, double> next_release_ms_{};
  std::map<uint64_t, uint32_t> credit_release_{};
  uint64_t held_credits_ = 0;
  void hold_ack( const InFlightPacket & packet, uint64_t now_ms );
  void hold_credit( const InFlightPacket & packet, uint64_t now_ms );

  uint64_t early_retry_delay( uint16_t path_id, uint64_t rto_ms ) const;

public:
  void remember( const PacketInfo & info,
                 const std::string & wire_data,
                 uint64_t rto_ms );

  std::vector<InFlightPacket> acknowledge_cumulative(
      uint64_t cumulative_ack,
      uint64_t selective_ack_bitmap,
      uint64_t accepted_sequence = NO_SEQUENCE_NUMBER );

  // Return the original records, including their unchanged deadlines.
  // Before the deadline sender calls packet_lost(), afterwards timeout_expired().
  std::vector<InFlightPacket> expired( uint64_t now_ms );

  bool mark_retransmitted( uint64_t sequence_number,
                           const PacketInfo & new_info,
                           const std::string & wire_data,
                           uint64_t rto_ms );

  const InFlightPacket * find( uint64_t sequence_number ) const;
  std::size_t outstanding() const { return packets_.size() + held_credits_; }
  bool empty() const { return packets_.empty(); }
  uint64_t next_deadline( uint64_t default_value ) const;
};

#endif /* LOSS_RECOVERY_HH */
