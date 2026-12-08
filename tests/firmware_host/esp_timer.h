#pragma once
#include <cstdint>
inline int64_t esp_timer_get_time() {
  namespace s = sim;
  if (!s::realtime) s::virtual_us += 3;  // cost of one loop() poll
  return s::now_us();
}
