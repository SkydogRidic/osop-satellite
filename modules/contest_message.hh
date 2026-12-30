#ifndef CONTEST_MESSAGE_HH
#define CONTEST_MESSAGE_HH

#include <cstddef>
#include <cstdint>
#include <string>

#include "packet_info.hh"

/* Wire format shared by the sender and receiver in the experiment version.
 * Every field is serialized explicitly as a big-endian uint64_t.  The
 * logical sequence number stays the same during retransmission while the
 * transmission_id changes for each attempt.
 */
struct ContestMessage
{
  enum class MessageType : uint64_t {
    Data = 1,
    Ack = 2
  };

  static constexpr uint64_t MAGIC = 0x4f54524855425531ULL; /* OTRHUB01 */
  static constexpr uint64_t VERSION = 1;
  static constexpr std::size_t WIRE_FIELD_COUNT = 12;
  static constexpr std::size_t WIRE_HEADER_SIZE = WIRE_FIELD_COUNT * sizeof( uint64_t );
  static constexpr std::size_t MAX_DATAGRAM_SIZE = 1500;

  struct Header {
    uint64_t magic;
    uint64_t version;
    uint64_t message_type;
    uint64_t sequence_number;
    uint64_t transmission_id;
    uint64_t path_id;
    uint64_t send_timestamp;
    uint64_t ack_sequence_number;
    uint64_t ack_send_timestamp; // Triggering data attempt, sender's clock
    uint64_t ack_recv_timestamp; // Same attempt, receiver's clock
    uint64_t ack_payload_length;
    // First sequence after the latest retired gap. Packed into the upper
    // 48 bits of the ACK length field. A zero value preserves old ACKs.
    uint64_t ack_resume_sequence;
    uint64_t ack_bitmap;

    explicit Header( uint64_t sequence_number = 0,
                     uint64_t transmission_id = 0,
                     uint16_t path_id = 0 );
    explicit Header( const std::string & wire_data );

    std::string to_string() const;
  } header;

  std::string payload;

  ContestMessage( uint64_t sequence_number,
                  uint64_t transmission_id,
                  uint16_t path_id,
                  const std::string & payload );

  /* Compatibility constructor for simple single-path programs. */
  ContestMessage( uint64_t sequence_number, const std::string & payload );

  explicit ContestMessage( const std::string & wire_data );

  void set_send_timestamp();
  std::string to_string() const;

  void transform_into_ack( uint64_t ack_sequence_number,
                           uint64_t ack_send_timestamp,
                           uint64_t recv_timestamp,
                           uint64_t ack_bitmap = 0 );

  bool is_ack() const;
  bool is_data() const;
  uint16_t path_id() const { return static_cast<uint16_t>( header.path_id ); }
};

#endif /* CONTEST_MESSAGE_HH */
