// Run the same deterministic trace on the original and indexed recovery types.
// Each decision is printed so cmp can check the complete trace, not a checksum.
#include <cassert>
#include <cstdio>
#include <random>
#include "loss_recovery.hh"
#include "timestamp.hh"

static uint64_t now_ms = 0;
uint64_t timestamp_ms() { return now_ms; }

static void print_packet( const InFlightPacket & p )
{
  std::printf( " %lu:%lu:%u:%lu:%lu:%u:%u:%u", p.info.sequence_number,
               p.info.transmission_id, p.info.path_id, p.deadline_ms,
               p.early_retry_after_ms, p.sack_evidence, p.sack_retry,
               p.sack_retry_used );
}

int main()
{
  LossRecovery recovery;
  std::mt19937 rng( 20260907 );
  uint64_t next = 0, tx = 0;
  for ( unsigned int event = 0; event < 12000; ++event ) {
    now_ms += rng() % 3;
    const auto add = event % 150 == 0 ? 160u : 2u;
    for ( unsigned int i = 0; i < add; ++i ) {
      PacketInfo info;
      info.sequence_number = next++;
      info.transmission_id = tx++;
      info.send_timestamp = now_ms;
      info.path_id = rng() % 2;
      recovery.remember( info, "data", add == 160 ? 12 : 60 + rng() % 240 );
    }
    const uint64_t cum = next < 360 ? NO_SEQUENCE_NUMBER : next - 360;
    const uint64_t echo = next - 1 - rng() % 150;
    const uint64_t mask = ( uint64_t( rng() ) << 32 ) | rng();
    std::printf( "\n%lu A", now_ms );
    for ( const auto & p : recovery.acknowledge_cumulative( cum, mask, echo ) ) {
      print_packet( p );
    }
    std::printf( " D%lu E", recovery.next_deadline( now_ms + 300 ) );
    for ( const auto & p : recovery.expired( now_ms ) ) {
      print_packet( p );
      if ( rng() % 5 == 0 ) continue; // Temporarily out of slots.
      auto info = p.info;
      info.retransmission = true;
      info.path_id = rng() % 2;
      info.send_timestamp = now_ms;
      info.transmission_id = tx++;
      assert( recovery.mark_retransmitted( info.sequence_number, info, "retry", 60 + rng() % 240 ) );
    }
    std::printf( " R%lu:%zu", recovery.next_deadline( now_ms + 300 ), recovery.outstanding() );
  }
  recovery.acknowledge_cumulative( next - 1, 0 );
  assert( recovery.empty() and recovery.next_deadline( now_ms + 999 ) == now_ms + 999 );
}
