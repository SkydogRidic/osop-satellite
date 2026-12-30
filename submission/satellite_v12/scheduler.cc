#include "scheduler.hh"

uint16_t Scheduler::choose_path( const PacketInfo & packet,
                                 const std::vector<PathState> & paths ) const
{
  uint16_t selected = NO_PATH;
  uint64_t most_free_slots = 0;
  uint64_t selected_rtt = 0;

  for ( const auto & path : paths ) {
    const bool reuse_slot = packet.retransmission and path.path_id == packet.path_id;
    if ( not path.available or ( not reuse_slot and path.in_flight_packets >= path.congestion_window ) ) {
      continue;
    }

    uint64_t free_slots =
      path.congestion_window > path.in_flight_packets
      ? path.congestion_window - path.in_flight_packets : 0;
    if ( reuse_slot ) {
      ++free_slots;
    }
    const uint64_t rtt = path.rtt_ms == 0 ? path.rto_ms : path.rtt_ms;

    const bool better_for_retry =
      packet.retransmission
      and ( selected == NO_PATH or rtt < selected_rtt );
    const bool better_for_new =
      not packet.retransmission
      and ( selected == NO_PATH or free_slots > most_free_slots
            or ( free_slots == most_free_slots and rtt < selected_rtt ) );
    if ( better_for_retry or better_for_new ) {
      most_free_slots = free_slots;
      selected_rtt = rtt;
      selected = path.path_id;
    }
  }

  return selected;
}
