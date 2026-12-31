#include "reorder.hh"

using namespace std;

// Zero keeps the reliable baseline. A positive limit permits delivery
// across a gap once this many distinct packets are waiting behind it.
static constexpr size_t SKIP_AFTER_BUFFERED = 1024;

ReorderBuffer::ReorderBuffer()
  : next_expected_( 0 ),
    buffered_()
{}

uint64_t ReorderBuffer::make_bitmap() const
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
  }
  return bitmap;
}

ReorderResult ReorderBuffer::make_result( const bool duplicate,
                                          const bool buffered )
{
  ReorderResult result;
  result.duplicate = duplicate;
  result.buffered = buffered;
  result.cumulative_ack =
    next_expected_ == 0 ? NO_SEQUENCE_NUMBER : next_expected_ - 1;
  result.selective_ack_bitmap = make_bitmap();
  return result;
}

ReorderResult ReorderBuffer::insert( const ContestMessage & message )
{
  const uint64_t sequence = message.header.sequence_number;

  if ( sequence < next_expected_ or buffered_.find( sequence ) != buffered_.end() ) {
    return make_result( true, false );
  }

  // Never evict packets already acknowledged via SACK. A refused packet
  // must be neither echoed nor marked as a duplicate by the receiver.
  if ( sequence == NO_SEQUENCE_NUMBER or sequence - next_expected_ > MAX_REORDER_DISTANCE ) {
    return make_result( false, false );
  }
  ReorderResult result;
  if ( sequence > next_expected_ ) {
    buffered_.emplace( sequence, message );
    const size_t limit = SKIP_AFTER_BUFFERED ? SKIP_AFTER_BUFFERED : MAX_REORDER_DISTANCE + 1;
    // Only age packets actually waiting here. The sender timestamp changes on
    // retries, and the two paths can have very different propagation times.
    using std::chrono::milliseconds;
    const auto now = Clock::now();
    if ( message.header.path_id < 2 ) {
      recent_[message.header.path_id] = now;
    }
    while ( not arrivals_.empty() and arrivals_.front().first < next_expected_ ) {
      arrivals_.pop_front();
    }
    arrivals_.emplace_back( sequence, now );
    // Keep full recovery space during outages/burst losses. Only release an
    // isolated hole when both links are active and the oldest packet is late.
    const bool isolated = buffered_.begin()->first == next_expected_ + 1;
    bool slow_continuation = buffered_.size() >= 8;
    unsigned int checked = 0;
    for ( auto it = buffered_.begin(); it != buffered_.end() and checked < 8;
          ++it, ++checked ) {
      if ( it->second.header.path_id != 1 ) {
        slow_continuation = false;
        break;
      }
    }
    if ( checked < 8 ) {
      slow_continuation = false;
    }
    const bool late = isolated and buffered_.size() >= 128
      and now - recent_[0] <= milliseconds( 20 )
      and now - recent_[1] <= milliseconds( 20 )
      and now - last_skip_ >= milliseconds( 12 )
      and now - arrivals_.front().second >= milliseconds( 60 )
      and slow_continuation;
    if ( not late and buffered_.size() < limit ) {
      return make_result( false, true );
    }
    last_skip_ = now;
    next_expected_ = buffered_.begin()->first;
  } else {
    result.delivered.push_back( message );
    ++next_expected_;
  }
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
  result.selective_ack_bitmap = make_bitmap();
  return result;
}
