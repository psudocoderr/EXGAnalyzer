// exg_reader -- read the BioAmp EXG Pill on an ESP32 and print it over USB serial.
//
// Output: one line per sample, the ADC pin voltage in millivolts, e.g. "1251.3".
//         fs = 10 x mains frequency (500 Hz for 50 Hz mains, 600 Hz for 60 Hz).
//
// Wiring (see docs/HARDWARE.md) -- this is what prevents clipping:
//   Pill VCC -> ESP32 5V   (the Pill's op-amps need >= 4.5 V; at 3.3 V it clips)
//   Pill GND -> ESP32 GND
//   Pill OUT -> 10k -> GPIO35 -> 10k -> GND
//       The Pill swings 0..5 V around 2.5 V. The divider maps that to 0..2.5 V,
//       which fits the ESP32 ADC's 11 dB range (~0.1..2.45 V), so the ADC
//       never clips before the amplifier does. Idle reading should be ~1250 mV.
//   If blinks/movement still clip: lower the Pill gain (docs/HARDWARE.md, section 3).
//
// Laptop on battery (charger unplugged) while electrodes are on a person.

#include <Arduino.h>
#include "esp_timer.h"

#define MAINS_HZ 50                 // set 60 in the Americas

const int      EXG_PIN    = 35;     // ADC1 pin
const uint32_t FS_HZ      = 10 * MAINS_HZ;
const uint32_t OVERSAMPLE = 4;      // average 4 reads per sample (less ADC noise)

int64_t  t0;
uint64_t tick = 0;
uint32_t sum_mv = 0;

void setup()
{
  Serial.begin(230400);
  analogReadResolution(12);
  analogSetPinAttenuation(EXG_PIN, ADC_11db);   // 0..~2.45 V input span
  t0 = esp_timer_get_time();
}

void loop()
{
  // Exact, drift-free schedule: read number `tick` is due at t0 + tick / (FS * OVERSAMPLE).
  // A sample rate that is an exact multiple of mains makes every mains harmonic
  // land on 0/50/100.. Hz where the notch filter removes it.
  int64_t due = t0 + (int64_t)(tick * 1000000ULL / (FS_HZ * OVERSAMPLE));
  if (esp_timer_get_time() < due) return;

  sum_mv += analogReadMilliVolts(EXG_PIN);      // eFuse-calibrated millivolts
  tick++;

  if (tick % OVERSAMPLE == 0) {
    Serial.println(sum_mv / (float)OVERSAMPLE, 1);
    sum_mv = 0;
  }
}
