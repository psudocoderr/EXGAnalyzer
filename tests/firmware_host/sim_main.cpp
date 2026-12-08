// Host runner for the v8 sketch. Build: see tests/test_firmware.py
//   sim --wave pin_mv.f32 --wave-fs 8000 --seconds 30 [--realtime] [--fd N]
//       [--noise-mv 2] [--seed 1]
#include <fcntl.h>
#include <time.h>
#include "Arduino.h"

namespace sim {
bool realtime = false;
int64_t virtual_us = 0;
int64_t real_t0 = 0;
std::vector<float> wave_mv;
double wave_fs = 8000.0;
double noise_mv = 2.0;
std::mt19937 rng(1);
int fd_out = 1, fd_in = -1;
int attenuation = ADC_0db;
int resolution = 12;
static int64_t mono_us() {
  timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}
int64_t now_us() { return realtime ? mono_us() - real_t0 : virtual_us; }
}  // namespace sim
MockSerial Serial;

#include "esp_timer.h"
#include "../../firmware/BioSignal-Recorder-v8/BioSignal-Recorder-v8.ino"

int main(int argc, char **argv) {
  double seconds = 10.0;
  const char *wave = nullptr;
  for (int i = 1; i < argc; i++) {
    std::string a = argv[i];
    auto next = [&]() { return argv[++i]; };
    if (a == "--wave") wave = next();
    else if (a == "--wave-fs") sim::wave_fs = atof(next());
    else if (a == "--seconds") seconds = atof(next());
    else if (a == "--realtime") sim::realtime = true;
    else if (a == "--noise-mv") sim::noise_mv = atof(next());
    else if (a == "--seed") sim::rng.seed(atoi(next()));
    else if (a == "--fd") { sim::fd_out = sim::fd_in = atoi(next());
                            fcntl(sim::fd_in, F_SETFL, fcntl(sim::fd_in, F_GETFL) | O_NONBLOCK); }
  }
  if (wave) {
    FILE *f = fopen(wave, "rb");
    if (!f) { perror(wave); return 1; }
    fseek(f, 0, SEEK_END); long n = ftell(f) / 4; fseek(f, 0, SEEK_SET);
    sim::wave_mv.resize(n);
    if (fread(sim::wave_mv.data(), 4, n, f) != (size_t)n) return 1;
    fclose(f);
  }
  sim::real_t0 = sim::mono_us();
  setup();
  const int64_t end_us = (int64_t)(seconds * 1e6);
  int idle = 0;
  while (sim::now_us() < end_us) {
    loop();
    if (sim::realtime && ++idle % 64 == 0) usleep(50);
  }
  return 0;
}
