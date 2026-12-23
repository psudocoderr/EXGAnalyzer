/*
 * ADS1015 + BioAmp EXG Pill over USB serial, unfiltered.
 *
 * Wiring (must match the #defines below):
 *   ADS1015 VDD -> 3V3   | GND -> GND (shared with the Pill) | ADDR -> GND (0x48)
 *   ADS1015 SDA -> GPIO5 | SCL -> GPIO6 | ALERT/RDY -> GPIO4
 *   Pill OUT -> AIN0 (through a 1k/2.2k divider if the Pill runs on 5 V)
 *   1.65 V reference (10k/10k divider from 3V3) -> AIN1
 *
 * These pins suit an ESP32-S3. On a classic ESP32, GPIO6 belongs to the flash chip and the board
 * will crash: change SDA_PIN / SCL_PIN there (GPIO25 / 26 on the NodeMCU-32S).
 *
 * Serial (115200 baud): "idx,mv\n" at about 254 Hz (3300 SPS / 13).
 * Record with the recorder.py in this folder.
 */

#include <Wire.h>
#include <math.h>

// ---------- ADC & DSP Config ----------
#define SDA_PIN 5
#define SCL_PIN 6
#define ADS_ADDR 0x48
#define REG_CONVERSION 0x00
#define REG_CONFIG     0x01
#define REG_LO_THRESH  0x02
#define REG_HI_THRESH  0x03

#define RDY_PIN 4


// 1 = Differential (AIN0 - AIN1, +-2.048V), 0 = Single-Ended (AIN0, +-4.096V)
#define USE_DIFFERENTIAL 1

const uint32_t SERIAL_BAUD     = 115200;
const float    SAMPLE_RATE_HZ  = 250.0f;
const uint32_t ADC_INTERVAL_US = 500; // 2000 Hz raw ADC
const uint8_t  OSR             = 13;   // 3300 SPS / 13 = 253.8 Hz

volatile bool adcReady = false;
void IRAM_ATTR onAdsReady() { adcReady = true; }


#if USE_DIFFERENTIAL
  const uint16_t ADS_CFG = 0x04E0;
  const float    FSR_MV  = 2048.0f;
#else
  const uint16_t ADS_CFG = 0x42E3;
  const float    FSR_MV  = 4096.0f;
#endif

uint32_t totalSamples = 0;
uint32_t lastSampleUs = 0;
int32_t  acc = 0;
uint8_t  sampleCount = 0;

void writeAdsConfig(uint16_t cfg) {
  Wire.beginTransmission(ADS_ADDR);
  Wire.write(REG_CONFIG);
  Wire.write((uint8_t)(cfg >> 8));
  Wire.write((uint8_t)(cfg & 0xFF));
  Wire.endTransmission();
}

void writeAdsReg(uint8_t reg, uint16_t val) {
  Wire.beginTransmission(ADS_ADDR);
  Wire.write(reg);
  Wire.write((uint8_t)(val >> 8));
  Wire.write((uint8_t)(val & 0xFF));
  Wire.endTransmission();
}


int16_t readAdsRaw16() {
  Wire.beginTransmission(ADS_ADDR);
  Wire.write(REG_CONVERSION);
  Wire.endTransmission();
  Wire.requestFrom(ADS_ADDR, (uint8_t)2);
  if (Wire.available() < 2) return 0;
  return ((int16_t)Wire.read() << 8) | Wire.read();
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(400000);

  // Required by ADS1015 datasheet to switch ALERT/RDY into RDY mode:
  writeAdsReg(REG_LO_THRESH, 0x0000); // Lo_thresh MSB = 0
  writeAdsReg(REG_HI_THRESH, 0x8000); // Hi_thresh MSB = 1

  pinMode(RDY_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(RDY_PIN), onAdsReady, FALLING);

  writeAdsConfig(ADS_CFG);

  delay(200);
  lastSampleUs = micros();
}

void loop() {
  uint32_t now = micros();
  if (adcReady) { adcReady = false;
    lastSampleUs += ADC_INTERVAL_US;
    acc += readAdsRaw16();
    sampleCount++;

    if (sampleCount >= OSR) {
      float mv = ((float)acc / (float)OSR / 32768.0f) * FSR_MV;
      Serial.printf("%lu,%.2f\n", (unsigned long)totalSamples, mv);
      totalSamples++;
      acc = 0;
      sampleCount = 0;
    }
  }
}
