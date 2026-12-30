#ifndef PACKET_INFO_HH
#define PACKET_INFO_HH

#include <cstddef>
#include <cstdint>

/* Shared, read-only descriptions passed between the sender modules.
 * The sender owns the actual packet bytes.  These structures contain
 * metadata only so that the controller, scheduler, and loss recovery
 * modules do not duplicate transport state.
 */

static constexpr uint64_t NO_SEQUENCE_NUMBER = UINT64_MAX;
static constexpr uint64_t NO_TIMESTAMP = UINT64_MAX;
static constexpr uint16_t NO_PATH = UINT16_MAX;
// A full window of out-of-order packets still leaves room for the gap itself.
static constexpr uint64_t MAX_REORDER_DISTANCE = 16384;

struct PacketInfo
{
  uint64_t sequence_number = NO_SEQUENCE_NUMBER;
  uint64_t transmission_id = 0;
  uint16_t path_id = 0;
  uint64_t send_timestamp = 0;
  std::size_t wire_size = 0;
  bool retransmission = false;
  bool crossed_paths = false; // Sticky across all attempts of this sequence.
};

struct AckInfo
{
  uint64_t sequence_number_acked = NO_SEQUENCE_NUMBER;
  uint64_t send_timestamp_acked = 0;
  uint64_t recv_timestamp_acked = NO_TIMESTAMP;
  uint64_t timestamp_ack_received = 0;
  uint16_t path_id = 0;
  uint64_t selective_ack_bitmap = 0;
  uint64_t newly_acked = 1;
  bool acked_packet_was_retransmitted = false;
  bool rtt_sample_valid = true;
  // Only the packet that triggered the ACK has a receiver timestamp. Zero is valid.
  bool recv_timestamp_valid = false;
};

struct PathState
{
  uint16_t path_id = 0;
  bool available = true;
  unsigned int congestion_window = 1;
  std::size_t in_flight_packets = 0;
  uint64_t rtt_ms = 0;
  uint64_t rto_ms = 1000;
  uint64_t last_ack_timestamp = 0;
};

#endif /* PACKET_INFO_HH */
