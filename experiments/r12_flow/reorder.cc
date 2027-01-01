#include "reorder.hh"

#include <algorithm>

using namespace std;

// Zero keeps the reliable baseline. A positive limit permits delivery
// across a gap once this many distinct packets are waiting behind it.
static constexpr size_t SKIP_AFTER_BUFFERED = 1024;

ReorderBuffer::ReorderBuffer()
  : next_expected_( 0 ),
    buffered_()
{}

uint64_t ReorderBuffer::make_bitmap( const uint64_t return_path )
{
  uint64_t bitmap = 0;
  for ( const auto & entry : buffered_ ) {
    if ( entry.first < next_expected_ ) {
      continue;
    }
    const uint64_t offset = entry.first - next_expected_;
    if ( offset >= 64 ) {
      break;
    }
    bitmap |= uint64_t( 1 ) << offset;
    // A real SACK carried by the short path may cover several adjacent
    // gaps. Remember only B data actually present in the 64-bit window.
    if ( return_path == 0 and entry.second.header.path_id == 1 ) {
      reported_b_ = max( reported_b_, entry.first );
    }
  }
  return bitmap;
}

ReorderResult ReorderBuffer::make_result( const bool duplicate,
                                          const bool buffered,
                                          const uint64_t return_path )
{
  ReorderResult result;
  result.duplicate = duplicate;
  result.buffered = buffered;
  result.cumulative_ack =
    next_expected_ == 0 ? NO_SEQUENCE_NUMBER : next_expected_ - 1;
  result.selective_ack_bitmap = make_bitmap( return_path );
  return result;
}

ReorderResult ReorderBuffer::insert( const ContestMessage & message )
{
  const uint64_t sequence = message.header.sequence_number;
  const auto path = message.header.path_id;

  if ( sequence < next_expected_ or buffered_.find( sequence ) != buffered_.end() ) {
    return make_result( true, false, path );
  }

  // Never evict packets already acknowledged via SACK. A refused packet
  // must be neither echoed nor marked as a duplicate by the receiver.
  if ( sequence == NO_SEQUENCE_NUMBER or sequence - next_expected_ > MAX_REORDER_DISTANCE ) {
    return make_result( false, false, path );
  }
  ReorderResult result;
  using std::chrono::milliseconds;
  const auto now = Clock::now();
  if ( path < 2 ) {
    recent_[path] = now;
    frontier_[path] = max( frontier_[path], sequence );
  }
  if ( sequence > next_expected_ ) {
    buffered_.emplace( sequence, message );
    const size_t limit = SKIP_AFTER_BUFFERED ? SKIP_AFTER_BUFFERED : MAX_REORDER_DISTANCE + 1;
    // Only age packets actually waiting here. The sender timestamp changes on
    // retries, and the two paths can have very different propagation times.
    while ( not arrivals_.empty() and arrivals_.front().first < next_expected_ ) {
      arrivals_.pop_front();
    }
    arrivals_.emplace_back( sequence, now );
    // Both paths must have passed this gap. Give the new SACK window time
    // to propagate over the fast feedback path before advancing it again.
    const bool passed = min( frontier_[0], frontier_[1] ) > next_expected_
      and now - min( recent_[0], recent_[1] ) <= milliseconds( 20 );
    // Do not freeze the progress gate for the entire duration of a failure.
    // Wait out the initial migration flight; protect runs of missing packets.
    const bool solo = path < 2 and recent_[1 - path] != Clock::time_point{}
      and now - recent_[1 - path] >= milliseconds( 450 )
      and frontier_[path] > next_expected_ + 4
      and buffered_.begin()->first <= next_expected_ + 2;
    bool ready = false;
    if ( passed or solo ) {
      if ( passed_ == Clock::time_point{} ) {
        passed_ = now;
      }
      // If A has already reported B past the hole, requiring three more A
      // packets per gap can pin the queue when A's service rate collapses.
      // A bitmap being sent is not proof of ACK reception: retain the dwell,
      // both progress checks and the normal fallback for uncovered gaps.
      const bool covered = passed and reported_b_ > next_expected_;
      ready = ( covered or reports_ >= 3 ) and now - passed_ >= milliseconds( solo ? 8 : 4 );
      if ( path == 0 or solo ) {
        ++reports_;
      }
    } else {
      passed_ = Clock::time_point{};
      reports_ = 0;
    }
    const bool isolated = buffered_.begin()->first == next_expected_ + 1;
    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( 220 );
    if ( not ready and not late and buffered_.size() < limit ) {
      return make_result( false, true, path );
    }
    last_skip_ = now;
    next_expected_ = buffered_.begin()->first;
  } else {
    result.delivered.push_back( message );
    ++next_expected_;
  }
  passed_ = Clock::time_point{};
  reports_ = 0;
  while ( true ) {
    const auto it = buffered_.find( next_expected_ );
    if ( it == buffered_.end() ) {
      break;
    }

    result.delivered.push_back( it->second );
    buffered_.erase( it );
    ++next_expected_;
  }

  result.cumulative_ack =
    next_expected_ == 0 ? NO_SEQUENCE_NUMBER : next_expected_ - 1;
  result.buffered = sequence >= next_expected_;
  result.selective_ack_bitmap = make_bitmap( path );
  return result;
}
