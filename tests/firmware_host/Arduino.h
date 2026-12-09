// Host-side mock of the few Arduino-ESP32 APIs the v8 sketch uses.
// Lets tests compile the *unmodified* exg_reader.ino with g++ and run it on a PC:
//   - analogReadMilliVolts() replays a simulated analog waveform (+ ADC noise,
//     1 mV quantisation, 0..3100 mV pin range),
//   - Serial writes to a file descriptor (stdout or a pseudo-terminal),
//   - esp_timer_get_time() is either the real clock (--realtime) or a virtual
//     clock that advances as the sketch polls it (fast, deterministic).
#pragma once
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <unistd.h>
#include <vector>

using std::fabs;
inline float fabsf(float x) { return std::fabs(x); }

#define INPUT 0x01
enum adc_attenuation_t { ADC_0db, ADC_2_5db, ADC_6db, ADC_11db };

namespace sim {
extern bool realtime;
extern int64_t virtual_us;
extern int64_t real_t0;
extern std::vector<float> wave_mv;   // simulated pin voltage, mV
extern double wave_fs;
extern double noise_mv;
extern std::mt19937 rng;
extern int fd_out, fd_in;
extern int attenuation;
extern int resolution;
int64_t now_us();
}

inline void analogReadResolution(int bits) { sim::resolution = bits; }
inline void analogSetPinAttenuation(int, adc_attenuation_t a) { sim::attenuation = a; }
inline void pinMode(int, int) {}
inline void delayMicroseconds(uint32_t us) {
  if (sim::realtime) usleep(us); else sim::virtual_us += us;
}
inline void delay(uint32_t ms) { delayMicroseconds(ms * 1000); }

inline uint32_t analogReadMilliVolts(int) {
  if (!sim::realtime) sim::virtual_us += 12;  // conversion time
  double t = sim::now_us() * 1e-6;
  double idx = t * sim::wave_fs;
  size_t i = (size_t)idx;
  double v;
  if (sim::wave_mv.empty()) v = 1250.0;
  else if (i + 1 >= sim::wave_mv.size()) v = sim::wave_mv.back();
  else { double fr = idx - i; v = sim::wave_mv[i] * (1 - fr) + sim::wave_mv[i + 1] * fr; }
  std::normal_distribution<double> n(0.0, sim::noise_mv);
  v += n(sim::rng);
  if (sim::attenuation != ADC_11db) v = std::min(v, 1100.0);  // lower atten -> smaller span
  v = std::max(0.0, std::min(3100.0, v));
  return (uint32_t)std::lround(v);
}

class MockSerial {
 public:
  void setTxBufferSize(size_t) {}
  void begin(uint32_t) {}
  int available() {
    if (sim::fd_in < 0) return 0;
    if (pending_ >= 0) return 1;
    unsigned char c;
    ssize_t r = ::read(sim::fd_in, &c, 1);
    if (r == 1) { pending_ = c; return 1; }
    return 0;
  }
  int read() { if (!available()) return -1; int c = pending_; pending_ = -1; return c; }
  size_t println(double v, int digits = 2) { return printf("%.*f\n", digits, v); }
  int printf(const char *fmt, ...) __attribute__((format(printf, 2, 3))) {
    char buf[512];
    va_list ap; va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    size_t off = 0;
    while (off < (size_t)n) {
      ssize_t w = ::write(sim::fd_out, buf + off, n - off);
      if (w > 0) off += w; else usleep(100);
    }
    return n;
  }
 private:
  int pending_ = -1;
};
extern MockSerial Serial;
