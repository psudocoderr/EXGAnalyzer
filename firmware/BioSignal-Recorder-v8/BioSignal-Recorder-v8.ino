#include <Arduino.h>

// ESP32 DUAL-CHANNEL BIOSIGNAL INPUT
const int EEG_PIN_CH1 = 32;  // ADC1_CH5
const int EEG_PIN_CH2 = 33;  // ADC1_CH4 (has internal pullups, unlike GPIO34-39)

// 250 Hz sampling, both channels read per cycle.
// Must stay an exact multiple of 50 Hz: mains harmonics then alias onto
// 0/50/100 Hz, where the analyzer's notches remove them.
const uint32_t SAMPLE_INTERVAL_US = 4000;
uint32_t nextSampleUs = 0;

// SETUP
void setup()
{
  Serial.begin(115200);
  analogReadResolution(12);
  pinMode(EEG_PIN_CH1, INPUT);
  pinMode(EEG_PIN_CH2, INPUT);

  delay(1000);

  nextSampleUs = micros();
}

// LOOP
void loop()
{
  // Fell more than a slot behind (e.g. serial stall): resync instead of bursting
  if ((int32_t)(micros() - nextSampleUs) > (int32_t)SAMPLE_INTERVAL_US) {
    nextSampleUs = micros();
  }

  // Wait for the next 4 ms slot (wrap-safe comparison)
  while ((int32_t)(micros() - nextSampleUs) < 0) {
    // busy-wait
  }
  nextSampleUs += SAMPLE_INTERVAL_US;

  // Read both channels' ADCs
  float rawCh1 = analogRead(EEG_PIN_CH1);
  float rawCh2 = analogRead(EEG_PIN_CH2);

  Serial.print(rawCh1);
  Serial.print(",");
  Serial.println(rawCh2);
}