/* UDP receiver with duplicate suppression and an optional reorder buffer. */

#include <csignal>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cinttypes>
#include <poll.h>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

#include "contest_message.hh"
#ifdef LAB_GRADED_RECEIVER
#include "reorder_channel.hh"
#else
#include "reorder.hh"
#endif
#include "socket.hh"

using namespace std;

namespace {
volatile sig_atomic_t stop_requested = 0;

void request_stop( int )
{
  stop_requested = 1;
}
}

int main( int argc, char * argv[] )
{
  if ( argc != 2 ) {
    cerr << "Usage: " << argv[ 0 ] << " PORT" << endl;
    return EXIT_FAILURE;
  }

  try {
    signal( SIGINT, request_stop );
    signal( SIGTERM, request_stop );

    UDPSocket socket;
    socket.set_timestamps();
    socket.bind( Address( "::0", argv[ 1 ] ) );

#ifdef LAB_GRADED_RECEIVER
    reorder_channel::RemoteBuffer reorder;
#else
    ReorderBuffer reorder;
#endif
    // The official runner reserves a separate descriptor for measurements.
    // RECEIVER_EVENTS on its own retains the local stdout debugging mode.
    FILE * events = getenv( "RECEIVER_EVENTS" ) ? stdout : nullptr;
    if ( const char * fd = getenv( "RECEIVER_EVENT_FD" ) ) {
      events = fdopen( stoi( fd ), "w" );
      if ( not events ) {
        throw runtime_error( "cannot open receiver event stream" );
      }
    }
    const auto now_ns = [] {
      return chrono::duration_cast<chrono::nanoseconds>(
          chrono::steady_clock::now().time_since_epoch() ).count();
    };
    uint64_t delivered_packets = 0;
    uint64_t delivered_bytes = 0;
    uint64_t duplicate_packets = 0;
    uint64_t buffered_packets = 0;
    uint64_t retired_before = 0;
    uint64_t resume_sequence = 0;

    cerr << "Listening on " << socket.local_address().to_string() << endl;
    if ( events ) {
      fputs( "ready\n", events );
      fflush( events );
    }

    while ( not stop_requested ) {
      try {
        pollfd fd { socket.fd_num(), POLLIN, 0 };
        const int ready = poll( &fd, 1, 100 );
        if ( ready == 0 or ( ready < 0 and errno == EINTR ) ) {
          continue;
        }
        if ( ready < 0 or not ( fd.revents & POLLIN ) ) {
          throw runtime_error( "receiver poll failed" );
        }
        const UDPSocket::received_datagram received = socket.recv();
        const auto received_ns = now_ns();
        ContestMessage message( received.payload );
        if ( not message.is_data() ) {
          continue;
        }

        if ( events ) {
          fprintf( events, "R %" PRId64 " %" PRIu64 " %" PRIu64 " %" PRIu64 "\n",
                   static_cast<int64_t>( received_ns ), message.header.sequence_number,
                   message.header.transmission_id, static_cast<uint64_t>( message.header.path_id ) );
        }
        const auto result = reorder.insert( message );
        if ( result.duplicate ) {
          ++duplicate_packets;
        }
        if ( result.buffered ) {
          ++buffered_packets;
        }
        bool trigger_delivered = false;
        for ( const ContestMessage & delivered : result.delivered ) {
          const auto seq = delivered.header.sequence_number;
          trigger_delivered |= seq == message.header.sequence_number;
          if ( seq > retired_before ) {
            resume_sequence = seq;
          }
          if ( seq >= retired_before ) {
            retired_before = seq + 1;
          }
          if ( events ) {
            if ( delivered.payload.size() != ContestMessage::MAX_DATAGRAM_SIZE - ContestMessage::WIRE_HEADER_SIZE
                 or delivered.payload.find_first_not_of( 'x' ) != string::npos ) {
              throw runtime_error( "invalid delivered payload" );
            }
            fprintf( events, "D %" PRId64 " %" PRIu64 " %zu %" PRIu64 "\n",
                     static_cast<int64_t>( now_ns() ), delivered.header.sequence_number,
                     delivered.payload.size(), delivered.header.transmission_id );
          }
          ++delivered_packets;
          delivered_bytes += delivered.payload.size();
        }

        ContestMessage ack = message;
        // A module may explicitly retire a gap, or advance by delivering
        // higher sequences. Never translate that into success for a late copy.
        const uint64_t reported = result.cumulative_ack == NO_SEQUENCE_NUMBER ? 0 : result.cumulative_ack + 1;
        if ( reported > retired_before ) {
          resume_sequence = retired_before = reported;
        }
        const uint64_t shift = retired_before - reported;
        const uint64_t bitmap = shift < 64 ? result.selective_ack_bitmap >> shift : 0;
        const bool late_gap = message.header.sequence_number < resume_sequence and not trigger_delivered;
        if ( late_gap or ( message.header.sequence_number >= retired_before
                           and not result.buffered and not result.duplicate ) ) {
          ack.header.sequence_number = NO_SEQUENCE_NUMBER;
        }
        // A gap fill can advance the cumulative ACK past this datagram. Echo
        // both timestamps of the triggering attempt, even for a late copy.
        ack.transform_into_ack( retired_before == 0 ? NO_SEQUENCE_NUMBER : retired_before - 1,
                                message.header.send_timestamp,
                                received.timestamp,
                                bitmap );
        ack.header.ack_resume_sequence = resume_sequence;
        socket.sendto( received.source_address, ack.to_string() );
      } catch ( const exception & error ) {
        if ( stop_requested ) {
          break;
        }
        throw;
      }
    }

    if ( events ) {
      fputs( "end\n", events );
      if ( fflush( events ) or ferror( events ) ) {
        throw runtime_error( "receiver event stream write failed" );
      }
      if ( events != stdout ) {
        fclose( events );
      }
    }
    const char * metrics_path = getenv( "RECEIVER_METRICS_PATH" );
    if ( metrics_path != nullptr ) {
      ofstream metrics( metrics_path );
      if ( metrics ) {
        metrics << "delivered_packets " << delivered_packets << '\n'
                << "delivered_bytes " << delivered_bytes << '\n'
                << "duplicate_packets " << duplicate_packets << '\n'
                << "buffered_packets " << buffered_packets << '\n'
                << "next_expected " << reorder.next_expected() << '\n';
      }
    }

    cerr << "Receiver summary delivered_packets=" << delivered_packets
         << " delivered_bytes=" << delivered_bytes
         << " duplicate_packets=" << duplicate_packets
         << " buffered_packets=" << buffered_packets << endl;
    return EXIT_SUCCESS;
  } catch ( const exception & error ) {
    cerr << "receiver error: " << error.what() << endl;
    return EXIT_FAILURE;
  }
}
