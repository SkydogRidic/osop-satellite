#include "scheduler.hh"
#include "timestamp.hh"
#include <algorithm>

uint16_t Scheduler::choose_path( const PacketInfo & packet,
                                 const std::vector<PathState> & paths ) const
{
  uint16_t selected = NO_PATH;
  uint64_t most_free_slots = 0;
  uint64_t selected_rtt = 0;
  bool probe = false;
  const auto now = timestamp_ms();

  // A clock step can make an old, silent path's ACK appear recent again.
  // Accumulate elapsed time until that path supplies a different timestamp.
  // Update BOTH ages even when a packet is declined or a meter has no credit.
  if ( paths.size() == 2 ) {
    for ( unsigned int i = 0; i < 2; ++i ) {
      auto & m = meter_[i];
      const auto ack = paths[i].last_ack_timestamp;
      if ( ack != m.observed_ack ) {
        m.observed_ack = ack;
        m.ack_age = now > ack ? now - ack : 0;
      } else if ( now >= observed_at_ ) {
        m.ack_age += now - observed_at_;
      }
    }
    observed_at_ = now;
  }

  for ( const auto & path : paths ) {
    bool silent = false;
    // Restarts and dense migrations have their own tighter limits. A short
    // burst budget also absorbs ACK compression after the initial flight.
    if ( paths.size() == 2 and path.path_id < 2 ) {
      auto & m = meter_[path.path_id];
      if ( not m.started ) {
        m.started = true;
        m.last = now;
      }
      if ( now < m.last ) {
        m.rejoin_until = m.rejoin_until > m.last ? now + ( m.rejoin_until - m.last ) : 0;
        m.next_probe = m.next_probe > m.last ? now + ( m.next_probe - m.last ) : 0;
        m.cross_start = m.drain_until = m.crossed = 0;
        m.drain_credit = 8.0;
        m.burst_credit = 12.0;
        m.reuse_ack = 0;
        m.first_echo = 0;
        m.last = now;
      }
      if ( not m.first_echo and path.rtt_ms and path.last_ack_timestamp ) {
        m.first_echo = path.last_ack_timestamp;
      }
      if ( now < m.reuse_epoch or now - m.reuse_epoch >= path.rtt_ms ) {
        m.reuse_epoch = now;
        m.reused = 0;
      }
      if ( path.rtt_ms and path.last_ack_timestamp and m.ack_age > path.rtt_ms ) {
        m.rejoin_until = now + 3 * path.rtt_ms;
        const auto & peer = paths[1 - path.path_id];
        silent = peer.available and peer.last_ack_timestamp and meter_[1 - path.path_id].ack_age <= 10;
        // Moving a probe to a healthy path frees its old slot. Do not let
        // that fact alone clock new probes into an unresponsive path.
        if ( silent and ( packet.retransmission or now < m.next_probe ) ) {
          continue;
        }
      }
      if ( now > m.last ) {
        const double dt = now - m.last;
        const double rate = path.rtt_ms
          ? 1.01 * path.congestion_window / path.rtt_ms : 1.0;
        if ( path.rtt_ms and path.last_ack_timestamp and m.ack_age <= 10 and now >= m.rejoin_until ) {
          m.peak = std::max( m.peak, std::min( rate, m.peak + 0.005 * std::min( dt, 2.0 ) ) );
        }
        m.credit = std::min( 10.0, m.credit + dt * m.peak );
        m.drain_credit = std::min( 8.0, m.drain_credit + dt * std::min( m.peak, rate ) );
        // Deliberately above the greater of recent flight rate and learned
        // peak: this bounds catch-up bursts, not the steady ACK clock.
        m.burst_credit = std::min( 12.0, m.burst_credit + dt * 1.25 * std::max( m.peak, rate ) );
        m.last = now;
      }
      if ( now < m.rejoin_until and m.credit < 1.0 ) {
        continue;
      }
      if ( now < m.drain_until and m.drain_credit < 1.0 ) { continue; }
      if ( m.first_echo and now >= m.first_echo + 3 * path.rtt_ms
           and m.burst_credit < 1.0 ) { continue; }
    }
    const bool reuse_slot = packet.retransmission and path.path_id == packet.path_id;
    if ( not path.available or ( not reuse_slot and path.in_flight_packets >= path.congestion_window ) ) {
      continue;
    }

    // A path can reopen on a timer without evidence of actual service.
    // If its peer is still active, permit only a probe-sized flight until
    // this path starts acknowledging packets again.
    if ( paths.size() == 2 and path.path_id < 2 and path.rtt_ms > 0
         and path.last_ack_timestamp and ( path.in_flight_packets >= 2 or packet.retransmission ) ) {
      const auto & peer = paths[1 - path.path_id];
      // A retry reuses a flight slot but can still hit a full FIFO. If many
      // such attempts cluster in one RTT, wait for actual peer credit
      // instead. Never wait on a silent peer or let this veto persist.
      // After backoff the original RTT may be stale. A batch of late
      // repairs cannot treat eight logical slots as eight departures from
      // the physical queue. Allow at most one such reuse per fresh ACK tick.
      const auto & meter = meter_[path.path_id];
      const bool stalled = path.rto_ms >= 2 * path.rtt_ms
        and now >= packet.send_timestamp + path.rtt_ms + path.rtt_ms / 2
        and meter.reuse_ack == path.last_ack_timestamp;
      if ( reuse_slot and ( meter.reused >= 8 or stalled )
           and peer.available and peer.rtt_ms and peer.last_ack_timestamp
           and meter_[1 - path.path_id].ack_age < 10 and now >= packet.send_timestamp
           and now - packet.send_timestamp < 2 * ( path.rtt_ms + peer.rtt_ms ) ) {
        continue;
      }
      // The first paced flight has no ACKs of its own until one RTT later.
      const auto first = meter_[path.path_id].first_echo;
      const bool filling = not silent and not packet.retransmission and path.congestion_window > 128
        and first and now >= first and now - first < path.rtt_ms;
      if ( not filling and peer.available and peer.last_ack_timestamp
           and meter_[1 - path.path_id].ack_age <= 10
           and meter.ack_age > std::max<uint64_t>( 20, path.rtt_ms / 3 ) ) {
        continue;
      }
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
      probe = silent;
    }
  }

  // It can be faster to wait one ACK for a fast slot than to immediately
  // reuse the slow slot. Do not reserve idle capacity or stall on silence.
  if ( packet.retransmission and paths.size() == 2 and selected == 1
       and packet.path_id == 1 and paths[0].available and paths[0].rtt_ms > 0
       and paths[1].rtt_ms > paths[0].rtt_ms + 30 ) {
    if ( paths[0].last_ack_timestamp and meter_[0].ack_age <= 3
         and now >= packet.send_timestamp
         and now - packet.send_timestamp < paths[1].rtt_ms + 55 ) {
      return NO_PATH;
    }
  }
  if ( probe ) {
    meter_[selected].next_probe = now + selected_rtt;
  }
  if ( paths.size() == 2 and selected < 2 ) {
    // Cumulative retirement can release a migrated slot before the copy
    // drains from the destination queue. Meter all sends on that path if a
    // burst of cross-path repairs would otherwise recycle slots at line rate.
    auto & m = meter_[selected];
    m.drain_credit = std::max( 0.0, m.drain_credit - 1.0 );
    m.burst_credit = std::max( 0.0, m.burst_credit - 1.0 );
    // A growing startup flight can outpace the peak estimator. Applying a
    // low temporary cap and then releasing it may create a catch-up burst.
    // Require several RTTs and a peak consistent with the current flight.
    if ( packet.retransmission and selected != packet.path_id and m.first_echo
         and now >= m.first_echo + 3 * selected_rtt
         and m.peak * selected_rtt >= 0.9 * paths[selected].congestion_window ) {
      if ( now - m.cross_start >= 10 ) {
        m.cross_start = now;
        m.crossed = 0;
      }
      if ( ++m.crossed >= 8 ) { m.drain_until = now + 2 * selected_rtt; }
    }
  }
  if ( paths.size() == 2 and selected < 2 and now < meter_[selected].rejoin_until ) {
    meter_[selected].credit -= 1.0;
  }
  if ( paths.size() == 2 and selected < 2 and packet.retransmission and selected == packet.path_id ) {
    ++meter_[selected].reused;
    meter_[selected].reuse_ack = paths[selected].last_ack_timestamp;
  }
  return selected;
}
