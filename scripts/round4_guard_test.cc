// Link against v2.6 with a controllable sender clock.
#include <cassert>
#include "controller.hh"
#include "timestamp.hh"

static uint64_t now_ms = 2000;
uint64_t timestamp_ms() { return now_ms; }

int main()
{
  Controller c( false );
  PacketInfo p;
  p.path_id = 0;
  c.datagram_was_sent( p );
  for ( unsigned int i = 0; i < 32; ++i ) {
    AckInfo ack;
    ack.sequence_number_acked = i;
    ack.timestamp_ack_received = 1000 + i;
    ack.send_timestamp_acked = ack.timestamp_ack_received - 60;
    c.ack_received( ack );
  }
  const auto baseline = c.timeout_ms();
  assert( baseline < 108 );
  p.retransmission = true;
  p.send_timestamp = now_ms;
  for ( int i = 0; i < 15; ++i ) c.datagram_was_sent( p );
  assert( c.timeout_ms() == baseline );
  p.crossed_paths = true;
  for ( int i = 0; i < 11; ++i ) c.datagram_was_sent( p );
  assert( c.timeout_ms() == baseline );
  c.datagram_was_sent( p );
  assert( c.timeout_ms() == 108 );
  now_ms += 239;
  assert( c.timeout_ms() == 108 );
  ++now_ms;
  assert( c.timeout_ms() == baseline );
}
