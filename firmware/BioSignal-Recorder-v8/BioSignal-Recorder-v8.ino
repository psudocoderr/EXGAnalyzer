// ============================================================================
// BioSignal-Recorder v8 -- ESP32 + BioAmp EXG Pill, single channel, USB serial
// ============================================================================
//
// What changed vs v7.5 and why (see docs/HARDWARE.md for the full reasoning):
//
//  * Exact, mains-locked sample clock. fs = 10 x mains (500 Hz @ 50 Hz,
//    600 Hz @ 60 Hz), scheduled from the 64-bit esp_timer clock instead of
//    delayMicroseconds(). The old loop really ran at ~230 Hz, so the 250 Hz
//    mains harmonic aliased to ~20 Hz -- the "21 Hz oscillation" noted in v7.5.
//    With fs an exact multiple of mains every harmonic aliases onto 0/50/100/..
//    Hz, where the notch filters remove it, never into the EEG bands.
//  * 4x oversampling + averaging (ADC runs at 4 x fs). Cuts ESP32 ADC noise by
//    ~2x and acts as a first anti-alias stage.
//  * analogReadMilliVolts(): uses the chip's eFuse calibration, so the output
//    is in real millivolts and the ESP32 ADC non-linearity is corrected.
//  * Sequence number on every sample: the recorder detects lost samples.
//  * Clipping detection + 1 s status lines ("# stat ...") for headroom tuning.
//  * Live filtered column (HP 0.5 Hz, notch mains + 2x mains, LP 45 Hz) in
//    input-referred microvolts, for Serial Plotter / quick checks. The raw
//    column is always sent; post analysis uses the raw column.
//
// Wiring (BioAmp EXG Pill v1.0b, 3-electrode mode):
//    Pill VCC -> ESP32 5V/VIN pin   (TL074H needs >= 4.5 V; do NOT use 3V3)
//    Pill GND -> ESP32 GND
//    Pill OUT -> 10k -> GPIO35 -> 10k -> GND     (divider = 0.5, keeps the pin
//                                                 below 2.5 V; ESP32 pins are
//                                                 NOT 5 V tolerant)
//    Optional: 100 nF from GPIO35 to GND (with the 10k||10k = 5k source this is
//    a 318 Hz anti-alias pole and gives the ADC sample cap a stiff source).
//
// Serial protocol (230400 baud, ASCII, one line per sample):
//    <seq>,<pin_mV>,<live_uV>
//    # exg v8 fs=500 ...        header (at boot and when 'h' is received)
//    # stat seq=... ...         once per second
//
// SAFETY: laptop on battery (charger unplugged) while electrodes are on a person.
// ============================================================================

#include <Arduino.h>
#include "esp_timer.h"

// ------------------------------- configuration ------------------------------
#define MAINS_HZ 50                 // 50 (EU/India/...) or 60 (Americas/...)
#include "exg_filters.h"

static const int      EXG_PIN       = 35;       // ADC1 channel (works with WiFi off/on)
static const uint32_t BAUD          = 230400;
static const uint32_t FS_HZ         = 10 * MAINS_HZ;   // output sample rate
static const uint32_t OVERSAMPLE    = 4;               // ADC reads per output sample
static const float    DIVIDER       = 0.5f;     // pin voltage / Pill OUT voltage
static const float    GAIN          = 11000.0f; // Pill gain: INA 11 x stage-2 1000
static const float    CLIP_LO_MV    = 100.0f;   // pin mV considered saturated low
static const float    CLIP_HI_MV    = 2400.0f;  // pin mV considered saturated high
static const float    MID_EXPECT_MV = 2500.0f * DIVIDER;  // Pill idles at VCC/2
// ESP32 ADC attenuation is its only "programmable gain": 11 dB (IDF: 12 dB)
// gives ~0.1-2.45 V usable span, matching the 0-2.5 V the divider produces.
// ----------------------------------------------------------------------------

static ExgLiveFilter liveFilter;

static int64_t  t0_us      = 0;     // start of the sample clock
static uint64_t tick       = 0;     // ADC tick counter (OVERSAMPLE ticks per sample)
static uint32_t seq        = 0;     // output sample counter
static uint32_t accum_mv   = 0;
static uint32_t accum_n    = 0;
static float    baseline_mv = MID_EXPECT_MV;

// per-second statistics
static float    st_min = 1e9f, st_max = -1e9f;
static double   st_sum = 0.0;
static uint32_t st_n = 0, st_clip = 0, st_late = 0, st_skipped = 0;

static void printHeader()
{
  Serial.printf("# exg v8 fs=%u os=%u mains=%d pin=%d atten_db=12 divider=%.3f gain=%.0f "
                "clip_lo_mV=%.0f clip_hi_mV=%.0f baud=%u\n",
                (unsigned)FS_HZ, (unsigned)OVERSAMPLE, MAINS_HZ, EXG_PIN, DIVIDER, GAIN,
                CLIP_LO_MV, CLIP_HI_MV, (unsigned)BAUD);
}

static inline int64_t tickTime(uint64_t k)
{
  // Exact schedule without drift: t0 + k * 1e6 / (FS * OS)  (integer maths)
  return t0_us + (int64_t)((k * 1000000ULL) / (uint64_t)(FS_HZ * OVERSAMPLE));
}

void setup()
{
  Serial.setTxBufferSize(4096);
  Serial.begin(BAUD);

  analogReadResolution(12);
  analogSetPinAttenuation(EXG_PIN, ADC_11db);
  pinMode(EXG_PIN, INPUT);

  // Let the Pill's 47 uF coupling cap settle, and seed the live filter
  // baseline with the actual idle level.
  delay(500);
  uint32_t s = 0;
  for (int i = 0; i < 64; i++) { s += analogReadMilliVolts(EXG_PIN); delayMicroseconds(200); }
  baseline_mv = s / 64.0f;
  liveFilter.reset();

  printHeader();
  if (fabsf(baseline_mv - MID_EXPECT_MV) > 250.0f) {
    Serial.printf("# warn idle_mV=%.0f expected~%.0f: check Pill is powered from 5V and "
                  "the divider is 10k/10k\n", baseline_mv, MID_EXPECT_MV);
  }

  t0_us = esp_timer_get_time() + 1000;
  tick = 0;
}

static void emitSample(float pin_mv)
{
  const float uv = (pin_mv - baseline_mv) / DIVIDER / GAIN * 1000.0f;
  const float live = liveFilter.process(uv);
  Serial.printf("%u,%.2f,%.2f\n", (unsigned)seq, pin_mv, live);

  if (pin_mv < st_min) st_min = pin_mv;
  if (pin_mv > st_max) st_max = pin_mv;
  if (pin_mv <= CLIP_LO_MV || pin_mv >= CLIP_HI_MV) st_clip++;
  st_sum += pin_mv;
  st_n++;
  seq++;

  if (seq % FS_HZ == 0) {
    Serial.printf("# stat seq=%u min_mV=%.1f max_mV=%.1f mean_mV=%.1f clip=%u late=%u skipped=%u\n",
                  (unsigned)seq, st_min, st_max, st_sum / st_n, (unsigned)st_clip,
                  (unsigned)st_late, (unsigned)st_skipped);
    st_min = 1e9f; st_max = -1e9f; st_sum = 0.0;
    st_n = st_clip = st_late = st_skipped = 0;
  }
}

void loop()
{
  // Host commands
  while (Serial.available() > 0) {
    int c = Serial.read();
    if (c == 'h') printHeader();
  }

  const int64_t now = esp_timer_get_time();
  if (now < tickTime(tick)) return;            // not yet time for the next ADC read

  // If we fell far behind (e.g. serial blocked), skip whole output samples
  // and advance seq so the recorder sees the gap instead of a time warp.
  const int64_t late_us = now - tickTime(tick);
  const int64_t sample_us = 1000000LL / FS_HZ;
  if (late_us > 2 * sample_us) {
    uint64_t skip = (uint64_t)(late_us / sample_us);
    tick = (tick / OVERSAMPLE + skip) * OVERSAMPLE;
    seq += (uint32_t)skip;
    st_skipped += (uint32_t)skip;
    accum_mv = 0; accum_n = 0;
    return;
  }
  if (late_us > 100) st_late++;

  accum_mv += analogReadMilliVolts(EXG_PIN);
  accum_n++;
  tick++;

  if (accum_n == OVERSAMPLE) {
    emitSample((float)accum_mv / (float)OVERSAMPLE);
    accum_mv = 0;
    accum_n = 0;
  }
}
