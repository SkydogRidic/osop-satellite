#ifndef SCHEDULER_HH
#define SCHEDULER_HH

#include <cstddef>
#include <cstdint>
#include <vector>

#include "packet_info.hh"

class Scheduler
{
  struct Meter {
    double credit = 10.0;
    double peak = 1.0;
    uint64_t last = 0;
    uint64_t observed_ack = 0;
    uint64_t ack_age = 0;
    uint64_t first_echo = 0;
    uint64_t reuse_epoch = 0;
    uint64_t reuse_ack = 0;
    unsigned int reused = 0;
    uint64_t rejoin_until = 0;
    uint64_t next_probe = 0;
    uint64_t cross_start = 0;
    uint64_t drain_until = 0;
    unsigned int crossed = 0;
    double drain_credit = 8.0;
    double burst_credit = 12.0;
    bool started = false;
  };
  mutable Meter meter_[2]{};
  mutable uint64_t observed_at_ = 0;

public:
  /* The default policy is deliberately safe for the three single-path
   * environments.  When several paths are available it chooses the path with
   * the smallest estimated completion time.  Students can replace this
   * function with a new multipath policy for the satellite environment.
   * Return NO_PATH if there is no eligible path, including for retries.
   */
  uint16_t choose_path( const PacketInfo & packet,
                        const std::vector<PathState> & paths ) const;
};

#endif /* SCHEDULER_HH */
