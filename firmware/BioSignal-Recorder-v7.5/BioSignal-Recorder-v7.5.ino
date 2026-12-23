#include <Arduino.h>

const int EEG_PIN = 32; // EEG PIN

const unsigned long SAMPLE_INTERVAL = 4000; // 250 Hz

unsigned long previousMicros = 0;

void setup()
{
  Serial.begin(115200);

  analogReadResolution(12);
  analogSetPinAttenuation(EEG_PIN, ADC_11db);

  pinMode(EEG_PIN, INPUT);

  delay(1000);
}

void loop()
{
  unsigned long currentMicros = micros();

  if (currentMicros - previousMicros >= SAMPLE_INTERVAL)
  {
    previousMicros += SAMPLE_INTERVAL;

    int rawSignal = analogRead(EEG_PIN);

    Serial.println(rawSignal);
  }
}
