#include <Arduino.h>

const int EEG_PIN_CH1 = 32;  // ADC1_CH4
const int EEG_PIN_CH2 = 33;  // ADC1_CH5
const int EEG_PIN_CH3 = 35;  // ADC1_CH7 (input-only, no internal pullups)

// 250 Hz sampling, all channels read per cycle
const uint32_t SAMPLE_INTERVAL_US = 4000;
uint32_t nextSampleUs = 0;

// SETUP
void setup()
{
  Serial.begin(115200);
  analogReadResolution(12);
  pinMode(EEG_PIN_CH1, INPUT);
  pinMode(EEG_PIN_CH2, INPUT);
  pinMode(EEG_PIN_CH3, INPUT);

  delay(1000);

  nextSampleUs = micros();
}

// LOOP
void loop()
{
  if ((int32_t)(micros() - nextSampleUs) > (int32_t)SAMPLE_INTERVAL_US) {
    nextSampleUs = micros();
  }

  // Wait for the next 4 ms slot (wrap-safe comparison)
  while ((int32_t)(micros() - nextSampleUs) < 0) {
    // busy-wait
  }
  nextSampleUs += SAMPLE_INTERVAL_US;

  // Read all channels' ADCs
  float rawCh1 = analogRead(EEG_PIN_CH1);
  float rawCh2 = analogRead(EEG_PIN_CH2);
  float rawCh3 = analogRead(EEG_PIN_CH3);

  Serial.print(rawCh1);
  Serial.print(",");
  Serial.print(rawCh2);
  Serial.print(",");
  Serial.println(rawCh3);
}