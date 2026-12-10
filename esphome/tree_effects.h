#pragma once

#include <cmath>

namespace tree {

class Motion {
 public:
  float advance(bool initial_run, float units_per_second, float cycle, float speed_percent) {
    const uint32_t now = millis();
    if (initial_run) {
      phase_ = 0;
    } else {
      const float elapsed = (now - last_frame_) / 1000.0f;
      phase_ = fmodf(phase_ + elapsed * units_per_second * speed_percent / 100.0f, cycle);
    }
    last_frame_ = now;
    return phase_;
  }

 private:
  uint32_t last_frame_{0};
  float phase_{0};
};

}  // namespace tree
