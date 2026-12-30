#include "reorder.hh"

using namespace std;

// Zero keeps the reliable baseline. A positive limit permits delivery
// across a gap once this many distinct packets are waiting behind it.
static constexpr size_t SKIP_AFTER_BUFFERED = 992;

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
    if ( buffered_.size() < limit ) {
      return make_result( false, true );
    }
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

