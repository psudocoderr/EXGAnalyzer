#include <Arduino.h>

// Arduino Uno R4 (Minima / WiFi) single-channel EEG: the v7.5 sketch ported to the R4, 14-bit ADC
// BioAmp EXG Pill: OUT -> A0, VCC -> 5V, GND -> GND
const int EEG_PIN = A5;

// 250 Hz sampling
const uint32_t SAMPLE_INTERVAL_US = 4000;
uint32_t nextSampleUs = 0;

void setup()
{
  Serial.begin(115200);

  // R4 defaults to 10-bit; use the RA4M1's full 14 bit (0-16383) at the 5 V reference.
  // Record with: recorder.py --adc adc14 (so analyzer/qc scale 16383 counts = 5 V)
  analogReadResolution(14);

  delay(1000);
  nextSampleUs = micros();
}

void loop()
{
  // Fixed-rate schedule (same as v8/v9); resync if we fall behind
  if ((int32_t)(micros() - nextSampleUs) > (int32_t)SAMPLE_INTERVAL_US) {
    nextSampleUs = micros();
  }
  while ((int32_t)(micros() - nextSampleUs) < 0) {
  }
  nextSampleUs += SAMPLE_INTERVAL_US;

  Serial.println(analogRead(EEG_PIN));
}
