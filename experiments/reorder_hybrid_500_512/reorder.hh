#ifndef REORDER_HH
#define REORDER_HH

#include <cstddef>
#include <cstdint>
#include <map>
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
  uint64_t next_expected_;
  std::map<uint64_t, ContestMessage> buffered_;
  uint64_t first_buffered_ms_;

  uint64_t make_bitmap() const;
  ReorderResult make_result( bool duplicate, bool buffered );

public:
  ReorderBuffer();
  ReorderResult insert( const ContestMessage & message );
  uint64_t next_expected() const { return next_expected_; }
  std::size_t buffered_packets() const { return buffered_.size(); }
};

#endif /* REORDER_HH */
