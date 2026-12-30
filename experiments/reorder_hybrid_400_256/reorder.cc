#include "reorder.hh"
#include "timestamp.hh"

using namespace std;

// Zero keeps the reliable baseline. A positive limit permits delivery
// across a gap once this many distinct packets are waiting behind it.
static constexpr size_t SKIP_AFTER_BUFFERED = 1024;
// Time-bounded waiting on top of the count bound. A gap is abandoned only
// when a deep backlog has been stuck for long enough; a single slow packet
// does not trigger this path.
static constexpr uint64_t SKIP_AFTER_MS = 400;
static constexpr size_t SKIP_AFTER_TIME_BUFFERED = 256;

ReorderBuffer::ReorderBuffer()
  : next_expected_( 0 ),
    buffered_(),
    first_buffered_ms_( 0 )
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
    const uint64_t now_ms = timestamp_ms();
    if ( first_buffered_ms_ == 0 ) {
      first_buffered_ms_ = now_ms;
    }
    const size_t limit = SKIP_AFTER_BUFFERED ? SKIP_AFTER_BUFFERED : MAX_REORDER_DISTANCE + 1;
    const bool count_full = buffered_.size() >= limit;
    const bool deep_and_old =
      buffered_.size() >= SKIP_AFTER_TIME_BUFFERED
      and now_ms >= first_buffered_ms_
      and now_ms - first_buffered_ms_ >= SKIP_AFTER_MS;
    if ( not count_full and not deep_and_old ) {
      return make_result( false, true );
    }
    next_expected_ = buffered_.begin()->first;
    first_buffered_ms_ = now_ms;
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

  if ( buffered_.empty() ) {
    first_buffered_ms_ = 0;
  } else if ( not result.delivered.empty() ) {
    // A new earliest gap has just become the blocking packet. Start its
    // waiting clock now rather than inheriting the previous gap's age.
    first_buffered_ms_ = timestamp_ms();
  }

  result.cumulative_ack =
    next_expected_ == 0 ? NO_SEQUENCE_NUMBER : next_expected_ - 1;
  result.buffered = sequence >= next_expected_;
  result.selective_ack_bitmap = make_bitmap();
  return result;
}
