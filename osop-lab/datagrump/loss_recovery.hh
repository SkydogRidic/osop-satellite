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
};

class LossRecovery
{
private:
  std::map<uint64_t, InFlightPacket> packets_{};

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
  std::size_t outstanding() const { return packets_.size(); }
  bool empty() const { return packets_.empty(); }
  uint64_t next_deadline( uint64_t default_value ) const;
};

#endif /* LOSS_RECOVERY_HH */
