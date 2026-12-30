#include <limits>

#include "scheduler.hh"

uint16_t Scheduler::choose_path( const PacketInfo & packet,
                                 const std::vector<PathState> & paths ) const
{
  uint16_t selected = NO_PATH;
  uint64_t best_completion = std::numeric_limits<uint64_t>::max();

  for ( const auto & path : paths ) {
    const bool reuse_slot = packet.retransmission and path.path_id == packet.path_id;
    if ( not path.available or ( not reuse_slot and path.in_flight_packets >= path.congestion_window ) ) {
      continue;
    }

    const uint64_t rtt = path.rtt_ms == 0 ? path.rto_ms : path.rtt_ms;
    const uint64_t completion =
      static_cast<uint64_t>( path.in_flight_packets + 1 ) * rtt;

    if ( selected == NO_PATH or completion < best_completion ) {
      best_completion = completion;
      selected = path.path_id;
    }
  }

  return selected;
}
