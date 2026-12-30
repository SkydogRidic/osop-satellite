#ifndef SCHEDULER_HH
#define SCHEDULER_HH

#include <cstddef>
#include <cstdint>
#include <vector>

#include "packet_info.hh"

class Scheduler
{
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
