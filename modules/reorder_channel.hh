#ifndef REORDER_CHANNEL_HH
#define REORDER_CHANNEL_HH

#include "contest_message.hh"
#include <array>
#include <cerrno>
#include <cstdlib>
#include <stdexcept>
#include <sys/socket.h>
#include <vector>

// Local SOCK_SEQPACKET channel. No process pointers, timestamps for scoring
// or file descriptors are passed in the module's response.
namespace reorder_channel {
using Feedback = std::array<uint64_t, 5>; // duplicate, buffered, cumulative, bitmap, packet count

inline int endpoint()
{
  const char * value = std::getenv( "LAB_REORDER_FD" );
  if ( not value ) {
    throw std::runtime_error( "missing reorder channel" );
  }
  return std::stoi( value );
}

inline void send_record( const int fd, const void * data, const size_t n )
{
  ssize_t sent;
  do {
    sent = send( fd, data, n, MSG_NOSIGNAL );
  } while ( sent == -1 and errno == EINTR );
  if ( sent != static_cast<ssize_t>( n ) ) {
    throw std::runtime_error( "reorder channel send failed" );
  }
}

inline bool read_record( const int fd, void * data, const size_t n )
{
  ssize_t got;
  do {
    got = recv( fd, data, n, MSG_TRUNC );
  } while ( got == -1 and errno == EINTR );
  if ( got == 0 ) {
    return false;
  }
  if ( got != static_cast<ssize_t>( n ) ) {
    throw std::runtime_error( "invalid reorder response size" );
  }
  return true;
}

inline void send_message( const int fd, const ContestMessage & msg )
{
  const auto data = msg.to_string();
  send_record( fd, data.data(), data.size() );
}

#ifdef LAB_GRADED_RECEIVER
struct Result {
  bool duplicate;
  bool buffered;
  uint64_t cumulative_ack;
  uint64_t selective_ack_bitmap;
  std::vector<ContestMessage> delivered;
};

class RemoteBuffer {
  const int fd_ = endpoint();
  uint64_t next_ = 0;

public:
  uint64_t next_expected() const { return next_; }
  Result insert( const ContestMessage & msg )
  {
    send_message( fd_, msg );
    Feedback reply{};
    if ( not read_record( fd_, reply.data(), sizeof reply )
         or reply[0] > 1 or reply[1] > 1 or reply[4] > MAX_REORDER_DISTANCE + 1 ) {
      throw std::runtime_error( "invalid reorder feedback" );
    }
    Result result{bool( reply[0] ), bool( reply[1] ), reply[2], reply[3], {}};
    next_ = reply[2] == NO_SEQUENCE_NUMBER ? 0 : reply[2] + 1;
    result.delivered.reserve( reply[4] );
    for ( uint64_t i = 0; i < reply[4]; ++i ) {
      char data[ContestMessage::MAX_DATAGRAM_SIZE];
      if ( not read_record( fd_, data, sizeof data ) ) {
        throw std::runtime_error( "missing delivered datagram" );
      }
      result.delivered.emplace_back( std::string( data, sizeof data ) );
      if ( not result.delivered.back().is_data() ) {
        throw std::runtime_error( "invalid delivered datagram" );
      }
    }
    return result;
  }
};
#endif
}
#endif
