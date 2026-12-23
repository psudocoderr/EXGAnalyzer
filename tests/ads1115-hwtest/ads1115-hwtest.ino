// ADS1115 hardware test for the EXG Analyser v9 board. Flash it, open serial at 115200.
// Wiring under test: ADS1115 SDA -> GPIO21, SCL -> GPIO22, ADDR -> GND (0x48),
// A0..A3 = the same four Pill outputs that also go to GPIO32..35.
// Best run with electrodes on (or Pill inputs shorted): 50 Hz pickup on loose leads also works,
// the cross-check uses correlation, not just the mean.
#include <Arduino.h>
#include <Wire.h>

const uint8_t SDA_PIN = 21, SCL_PIN = 22, ADDR = 0x48;
const uint8_t GPIO_OF[4] = { 32, 33, 34, 35 };   // ESP32 pin wired to the same Pill as A0..A3
const float LSB_MV = 0.125f;                     // PGA +-4.096 V
const uint32_t FIRMWARE_FS_4CH = 160;            // ADS_FS_HZ the v9 firmware uses for 4 ch per board
const int PAIRS = 200;

int fails = 0;

void verdict(bool ok, const char *what)
{
  Serial.printf("[%s] %s\n", ok ? "PASS" : "FAIL", what);
  fails += !ok;
}

bool writeReg(uint8_t reg, uint16_t v)
{
  Wire.beginTransmission(ADDR);
  Wire.write(reg);
  Wire.write(v >> 8);
  Wire.write(v & 0xFF);
  return Wire.endTransmission() == 0;
}

bool readReg(uint8_t reg, uint16_t &v)
{
  Wire.beginTransmission(ADDR);
  Wire.write(reg);
  if (Wire.endTransmission() != 0 || Wire.requestFrom(ADDR, (uint8_t)2) != 2) return false;
  v = Wire.read() << 8;
  v |= Wire.read();
  return true;
}

// Single-shot, AINx vs GND, +-4.096 V, 860 SPS, comparator off
uint16_t configFor(uint8_t ch) { return 0x8000 | (4 + ch) << 12 | 1 << 9 | 1 << 8 | 7 << 5 | 3; }

// Starts a conversion, polls the OS bit; returns false on I2C error or >5 ms timeout.
bool convert(uint8_t ch, int16_t &raw, uint32_t *us = NULL)
{
  uint32_t t0 = micros();
  uint16_t cfg;
  if (!writeReg(1, configFor(ch))) return false;
  do {
    if (!readReg(1, cfg) || micros() - t0 > 5000) return false;
  } while (!(cfg & 0x8000));
  uint16_t v;
  if (!readReg(0, v)) return false;
  raw = (int16_t)v;
  if (us) *us = micros() - t0;
  return true;
}

void setup()
{
  Serial.begin(115200);
  delay(1500);
  Serial.println("\n=== ADS1115 test ===");
  Wire.begin(SDA_PIN, SCL_PIN, 400000);

  // 1. Bus scan
  bool found = false;
  Serial.print("I2C devices:");
  for (uint8_t a = 0x08; a < 0x78; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf(" 0x%02X", a);
      found |= a == ADDR;
    }
  }
  Serial.println();
  verdict(found, "ADS1115 answers at 0x48");
  if (!found) {
    Serial.println("  check: VCC 3V3 + GND, SDA=GPIO21 / SCL=GPIO22 not swapped, ADDR tied to GND");
    return;
  }

  // 2. Write / read back (Lo_thresh is a plain R/W register; power-on value 0x8000)
  uint16_t old, back;
  bool ok = readReg(2, old) && writeReg(2, 0x1234) && readReg(2, back) && back == 0x1234;
  writeReg(2, 0x8000);
  verdict(ok, "register write/read-back");

  // 3. Each input vs its paired ESP32 pin
  for (uint8_t ch = 0; ch < 4; ch++) {
    pinMode(GPIO_OF[ch], INPUT);
    analogSetPinAttenuation(GPIO_OF[ch], ADC_11db);
    double sa = 0, se = 0, saa = 0, see = 0, sae = 0;
    int n = 0;
    for (int i = 0; i < PAIRS; i++) {
      int16_t raw;
      if (!convert(ch, raw)) break;
      double a = raw * LSB_MV, e = analogReadMilliVolts(GPIO_OF[ch]);
      sa += a; se += e; saa += a * a; see += e * e; sae += a * e;
      n++;
    }
    char what[96];
    if (n < PAIRS) {
      snprintf(what, sizeof(what), "A%u: conversion failed after %d reads", ch, n);
      verdict(false, what);
      continue;
    }
    double ma = sa / n, me = se / n;
    double va = saa / n - ma * ma, ve = see / n - me * me, cov = sae / n - ma * me;
    double sda = sqrt(max(va, 0.0)), sde = sqrt(max(ve, 0.0));
    bool flat = sda < 20 && sde < 20;   // nothing moving: compare levels instead of shapes
    double r = flat ? 1 : cov / (sda * sde + 1e-9);
    Serial.printf("  A%u vs GPIO%u: ADS %.1f mV (sd %.2f)  ESP32 %.1f mV (sd %.2f)  r=%.3f\n",
                  ch, GPIO_OF[ch], ma, sda, me, sde, r);
    snprintf(what, sizeof(what), "A%u matches GPIO%u (%s)", ch, GPIO_OF[ch],
             flat ? "flat signal, |mean diff| < 100 mV" : "correlation > 0.9");
    verdict(flat ? fabs(ma - me) < 100 : r > 0.9, what);
  }

  // 4. Timing: worst conversion and full sweeps (firmware does read+start per slot, about the same work)
  uint32_t worst = 0, us;
  int16_t raw;
  for (int i = 0; i < 100; i++)
    for (uint8_t ch = 0; ch < 4; ch++)
      if (convert(ch, raw, &us)) worst = max(worst, us);
  uint32_t sweep4 = worst * 4, sweep2 = worst * 2;
  Serial.printf("  worst conversion %lu us -> max %lu Hz at 2 ch, %lu Hz at 4 ch\n", (unsigned long)worst,
                (unsigned long)(1000000 / sweep2), (unsigned long)(1000000 / sweep4));
  verdict(sweep4 <= 1000000 / FIRMWARE_FS_4CH, "4-ch sweep fits the firmware's 160 Hz");
  verdict(sweep2 <= 1000000 / 250, "2-ch sweep fits 250 Hz");

  Serial.printf("=== %s (%d failed) ===\n", fails ? "FAIL" : "ALL PASS", fails);
}

void loop() {}
