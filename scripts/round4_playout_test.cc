// Exercise the real receiver clock and the two-live-path gate in v2.5.
#include <cassert>
#include <chrono>
#include <thread>
#include "reorder.hh"

int main()
{
  ReorderBuffer one, burst;
  auto add = []( ReorderBuffer & b, uint64_t seq, uint16_t path ) {
    return b.insert( ContestMessage( seq, seq, path, "payload" ) );
  };
  for ( uint64_t seq = 1; seq <= 127; ++seq ) {
    assert( add( one, seq, seq % 2 ).buffered );
    assert( add( burst, seq + 1, seq % 2 ).buffered );
  }
  // Age the buffered messages beyond the configured deadline with both paths idle.
  std::this_thread::sleep_for( std::chrono::milliseconds( 235 ) );
  assert( add( one, 128, 0 ).buffered );
  const auto result = add( one, 129, 1 );
  assert( result.delivered.size() == 129 and result.cumulative_ack == 129 );
  for ( uint64_t i = 0; i < 129; ++i ) {
    assert( result.delivered[i].header.sequence_number == i + 1 );
  }
  assert( add( one, 0, 1 ).duplicate );
  assert( add( one, 129, 0 ).duplicate );
  assert( one.buffered_packets() == 0 );
  assert( add( burst, 129, 0 ).buffered );
  assert( add( burst, 130, 1 ).buffered );
  assert( add( burst, 0, 0 ).delivered.size() == 1 );
  assert( add( burst, 1, 1 ).delivered.size() == 130 );
}
