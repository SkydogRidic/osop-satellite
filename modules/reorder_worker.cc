// This executable links the submitted reorder module. Only the teacher
// receiver has the measurement stream and the UDP socket.
#include "reorder_channel.hh"
#include "reorder.hh"
#include <chrono>
#include <cstdio>
#include <unistd.h>

namespace {
// Older submissions may omit the optional buffer-size accessor.
template<class Buffer>
auto occupancy( Buffer & buffer, int ) -> decltype( buffer.buffered_packets() )
{
  return buffer.buffered_packets();
}
template<class Buffer> uint64_t occupancy( Buffer &, long ) { return UINT64_MAX; }

void observe( ReorderBuffer & buffer, const ContestMessage & msg, const ReorderResult & result )
{
  static const char * descriptor = std::getenv( "LAB_BUFFER_FD" );
  static int fd = descriptor ? std::atoi( descriptor ) : -1;
  if ( fd < 0 ) { return; }
  using namespace std::chrono;
  static const auto start = steady_clock::now();
  static uint64_t last = 0, regular = 0, extra = 0;
  const uint64_t now = duration_cast<milliseconds>( steady_clock::now() - start ).count();
  const auto index = regular + extra;
  if ( regular < 1536 and ( regular < 24 or now >= last + 100 ) ) {
    ++regular;
    last = now;
  } else if ( extra < 128 and ( result.buffered or result.duplicate or result.delivered.size() > 1 ) ) {
    ++extra;
  } else {
    return;
  }
  const uint64_t row[] = { now, msg.header.sequence_number, msg.path_id(), occupancy( buffer, 0 ),
                           result.cumulative_ack, result.selective_ack_bitmap, result.delivered.size(),
                           result.buffered, result.duplicate };
  if ( pwrite( fd, row, sizeof row, index * sizeof row ) != static_cast<ssize_t>( sizeof row ) ) {
    fd = -1;
  }
}
}

int main()
{
  setvbuf( stdout, nullptr, _IOLBF, 0 );
  using namespace reorder_channel;
  try {
    const int fd = endpoint();
    ReorderBuffer reorder;
    char data[ContestMessage::MAX_DATAGRAM_SIZE];
    while ( read_record( fd, data, sizeof data ) ) {
      const ContestMessage packet( std::string( data, sizeof data ) );
      const auto result = reorder.insert( packet );
      const Feedback reply{{result.duplicate, result.buffered, result.cumulative_ack,
                            result.selective_ack_bitmap, result.delivered.size()}};
      send_record( fd, reply.data(), sizeof reply );
      for ( const auto & msg : result.delivered ) {
        send_message( fd, msg );
      }
      observe( reorder, packet, result );
    }
    return EXIT_SUCCESS;
  } catch ( const std::exception & ) {
    return EXIT_FAILURE;
  }
}
