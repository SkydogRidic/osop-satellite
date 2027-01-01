#ifndef REORDER_HH
#define REORDER_HH

#include <cstddef>
#include <cstdint>
#include <map>
#include <chrono>
#include <deque>
#include <utility>
#include <string>
#include <vector>

#include "contest_message.hh"

struct ReorderResult
{
  bool duplicate = false;
  bool buffered = false;
  uint64_t cumulative_ack = NO_SEQUENCE_NUMBER;
  uint64_t selective_ack_bitmap = 0;
  std::vector<ContestMessage> delivered{};
};

class ReorderBuffer
{
private:
  using Clock = std::chrono::steady_clock;
  std::deque<std::pair<uint64_t, Clock::time_point>> arrivals_{};
  Clock::time_point recent_[2]{};
  Clock::time_point last_skip_{};
  uint64_t frontier_[2]{};
  uint64_t reported_b_ = 0;
  Clock::time_point passed_{};
  unsigned int reports_ = 0;
  uint64_t next_expected_;
  std::map<uint64_t, ContestMessage> buffered_;

  uint64_t make_bitmap( uint64_t return_path );
  ReorderResult make_result( bool duplicate, bool buffered, uint64_t return_path );

public:
  ReorderBuffer();
  ReorderResult insert( const ContestMessage & message );
  uint64_t next_expected() const { return next_expected_; }
  std::size_t buffered_packets() const { return buffered_.size(); }
};

#endif /* REORDER_HH */
