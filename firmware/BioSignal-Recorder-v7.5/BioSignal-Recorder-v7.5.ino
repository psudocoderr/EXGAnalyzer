#include <Arduino.h>
#include <SPI.h>
#include <SD.h>

// DOIT ESP32 DevKit V1, SD on the left (D32) side via HSPI:
//   SCK=D14  MISO=D27  MOSI=D13  CS=D26  VCC=VIN (5V module w/ regulator; bare adapter -> 3V3, right side)  GND=GND
// D33/D25 left free as a gap between the EEG input (D32) and the SPI lines. D12 avoided: boot strapping pin.
// Reset (EN) = new session /EXG/SNNNN/rec_0001.csv, blue LED on. BOOT = close file, LED off (serial keeps streaming).
// No/unusable SD card: LED stays off and it streams over serial only.

const int EEG_PIN  = 32;  // ADC1, safe with WiFi/SPI
const int SD_SCK = 14, SD_MISO = 27, SD_MOSI = 13, SD_CS = 26;
const int LED_PIN  = 2;   // onboard blue LED
const int STOP_PIN = 0;   // BOOT button
const int OVERSAMPLE = 4; // reads averaged per sample: cuts ADC noise, rough anti-alias
const TickType_t SAMPLE_TICKS = pdMS_TO_TICKS(4);  // 250 Hz (1 ms FreeRTOS tick)
const char *DIR = "/EXG"; // base folder on the SD card

struct Sample { int64_t us; uint16_t adc; };
QueueHandle_t q;
TaskHandle_t samplerTask;
File f;
SPIClass sdSpi(HSPI);
int64_t t0;

// Samples on its own task so SD write stalls (50-150 ms) only delay writing, never sampling.
void sampler(void *)
{
  TickType_t last = xTaskGetTickCount();
  for (;;) {
    vTaskDelayUntil(&last, SAMPLE_TICKS);
    int64_t us = esp_timer_get_time();
    uint32_t sum = 0;
    for (int i = 0; i < OVERSAMPLE; i++) sum += analogRead(EEG_PIN);
    Sample s{us, (uint16_t)(sum / OVERSAMPLE)};
    xQueueSend(q, &s, 0);  // full queue = SD stalled >2 s; the gap shows in elapsed_s
  }
}

// Creates /EXG, picks the next /EXG/SNNNN folder, and opens rec_0001.csv inside it.
// On any failure the recorder still streams over serial.
bool openSd()
{
  sdSpi.begin(SD_SCK, SD_MISO, SD_MOSI, SD_CS);
  if (!SD.begin(SD_CS, sdSpi, 1000000)) {
    Serial.println("SD FAIL: SD.begin (no card, wiring, power, or not FAT32) - serial only");
    return false;
  }
  Serial.printf("SD ok: type %d, %llu MB\n", SD.cardType(), SD.cardSize() >> 20);
  if (!SD.exists(DIR) && !SD.mkdir(DIR)) {
    Serial.println("SD FAIL: mkdir /EXG - serial only");
    return false;
  }

  char sessionDir[24];
  int sIdx = 1;
  for (; sIdx < 10000; sIdx++) {
    snprintf(sessionDir, sizeof sessionDir, "%s/S%04d", DIR, sIdx);
    if (!SD.exists(sessionDir)) break;
  }
  if (sIdx == 10000) {
    Serial.println("SD FAIL: 10000 sessions - serial only");
    return false;
  }
  if (!SD.mkdir(sessionDir)) {
    Serial.println("SD FAIL: mkdir session - serial only");
    return false;
  }

  char name[40];
  int rIdx = 1;
  for (; rIdx < 10000; rIdx++) {
    snprintf(name, sizeof name, "%s/rec_%04d.csv", sessionDir, rIdx);
    if (!SD.exists(name)) break;
  }
  if (rIdx == 10000) {
    Serial.println("SD FAIL: 10000 files in session - serial only");
    return false;
  }

  f = SD.open(name, FILE_WRITE);
  if (!f) {
    Serial.println("SD FAIL: open file - serial only");
    return false;
  }
  Serial.printf("Recording to %s\n", name);
  f.println("elapsed_s,value");
  f.flush();
  return true;
}

void setup()
{
  Serial.begin(115200);  // live stream for recorder.py when a laptop is attached
  pinMode(LED_PIN, OUTPUT);
  pinMode(STOP_PIN, INPUT_PULLUP);
  analogReadResolution(12);  // 0-4095

  bool sdOk = openSd();

  q = xQueueCreate(500, sizeof(Sample));  // 2 s of buffer
  t0 = esp_timer_get_time();
  xTaskCreatePinnedToCore(sampler, "sampler", 4096, nullptr, 5, &samplerTask, 1);
  digitalWrite(LED_PIN, sdOk);  // blue LED = recording to SD
}

void loop()
{
  static uint32_t lines = 0;
  Sample s;
  // One sample per pass (waits <=10 ms), so the BOOT check below runs every 4 ms.
  // A drain-until-empty loop never exits: a new sample arrives every 4 ms.
  if (xQueueReceive(q, &s, pdMS_TO_TICKS(10)) == pdTRUE) {
    Serial.println(s.adc);
    if (f) {
      f.printf("%.4f,%u\n", (s.us - t0) / 1e6, s.adc);
      if (++lines % 250 == 0) f.flush();  // power-cut safety: lose at most ~1 s
    }
  }

  if (f && digitalRead(STOP_PIN) == LOW) {  // BOOT: close the SD file, keep streaming serial
    f.close();
    f = File();
    digitalWrite(LED_PIN, LOW);
  }
}