#include <Arduino.h>
#include <SPI.h>
#include <SD.h>
#include "ff.h"
#include <esp_system.h>

// DOIT ESP32 DevKit V1, SD module on HSPI.
// SD card layout: partition 1 = 3D printer, partition 2 = EXG. Only partition 2 is ever mounted,
// so a card without it is reported as an SD error instead of being written to.
//   EN (reset) = start a new record: /EXG/RNNNN/data.csv (one folder per record)
//   BOOT x1    = resume the paused record (same file, the gap shows in elapsed_s); when idle, start a new record
//   BOOT x2    = pause (file flushed and closed)
//   BOOT x3    = discard the latest record folder, then stay idle
// Blue LED: steady = recording, off = paused/idle, slow blink = SD problem (retried every 2 s),
//           fast blink = record discarded. Serial streams every sample in every state.
// /EXG/events.log: boot reset reason, start/pause/resume/discard, SD faults (logged once the card is back).

const int EEG_PIN  = 32;  // ADC1, safe with WiFi/SPI
const int SD_SCK = 14, SD_MISO = 27, SD_MOSI = 13, SD_CS = 26; // VCC=VIN (5V module w/ regulator; bare adapter -> 3V3) GND=GND
const int LED_PIN  = 2;   // onboard blue LED
const int BOOT_BTN = 0;   // BOOT button
const int OVERSAMPLE = 4; // reads averaged per sample: cuts ADC noise, rough anti-alias
const TickType_t SAMPLE_TICKS = pdMS_TO_TICKS(4);  // 250 Hz (1 ms FreeRTOS tick)
const char *DIR = "/EXG"; // base folder on the EXG partition
const BYTE SD_PARTITION = 2;

const uint32_t DEBOUNCE_MS = 40;
const uint32_t MULTI_PRESS_WINDOW_MS = 450;
const uint32_t SD_RETRY_MS = 2000;
const uint32_t ERR_BLINK_MS = 250;        // 2 Hz: SD problem
const uint32_t DEL_BLINK_MS = 90;         // fast: record discarded
const uint32_t DEL_BLINK_TOTAL_MS = 900;  // 5 blinks

enum State { IDLE, RECORDING, PAUSED, SD_ERROR };

struct Sample { int64_t us; uint16_t adc; };
QueueHandle_t q;
TaskHandle_t samplerTask;
SPIClass sdSpi(HSPI);
File f;
State state = IDLE;
char recDir[16] = "";   // e.g. /EXG/R0001
char recFile[32] = "";  // e.g. /EXG/R0001/data.csv
int64_t t0;
uint32_t lines = 0;
uint32_t lastRetryMs = 0;
uint32_t delBlinkUntil = 0;
char lastFail[64] = "";  // SD fault waiting to be logged after the remount
bool bootLogged = false;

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

// Appends one line to /EXG/events.log. Only call with the card mounted.
void logEvent(const char *fmt, ...)
{
  char msg[96];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(msg, sizeof msg, fmt, ap);
  va_end(ap);
  Serial.println(msg);
  File l = SD.open("/EXG/events.log", FILE_APPEND);
  if (l) { l.printf("%10lu ms  %s\n", millis(), msg); l.close(); }
}

const char *resetReason()
{
  // EN button and power-on both report POWERON on the ESP32.
  static const char *names[] = {"UNKNOWN", "POWERON/EN", "EXT", "SW", "PANIC", "INT_WDT", "TASK_WDT", "WDT", "DEEPSLEEP", "BROWNOUT", "SDIO"};
  int r = esp_reset_reason();
  return (r >= 0 && r < (int)(sizeof names / sizeof *names)) ? names[r] : "OTHER";
}

void sdFail(const char *why)
{
  snprintf(lastFail, sizeof lastFail, "%s", why);
  Serial.printf("SD FAIL: %s - serial only, retrying every %lu s\n", why, SD_RETRY_MS / 1000);
  if (f) f.close();
  f = File();
  SD.end();
  sdSpi.end();
  state = SD_ERROR;
  lastRetryMs = millis();
}

bool mountSd()
{
  // ponytail: remaps every FatFs volume to partition 2; fine while the SD card is the only FatFs user.
  for (int i = 0; i < FF_VOLUMES; i++) VolToPart[i].pt = SD_PARTITION;
  sdSpi.begin(SD_SCK, SD_MISO, SD_MOSI, SD_CS);
  if (!SD.begin(SD_CS, sdSpi, 1000000)) {
    sdFail("mount (no card, wiring, power, or no FAT32 partition 2)");
    return false;
  }
  if (!SD.exists(DIR) && !SD.mkdir(DIR)) {
    sdFail("mkdir /EXG");
    return false;
  }
  Serial.printf("SD ok: type %d, %llu MB card, partition %d\n", SD.cardType(), SD.cardSize() >> 20, SD_PARTITION);
  if (!bootLogged) { logEvent("boot, reset reason %s", resetReason()); bootLogged = true; }
  if (lastFail[0]) { logEvent("SD recovered after fault: %s", lastFail); lastFail[0] = '\0'; }
  return true;
}

// Highest RNNNN folder + 1: one directory scan, numbers never reused after a discard.
int nextRecordIndex()
{
  File d = SD.open(DIR);
  if (!d) return -1;
  int maxIdx = 0;
  for (File e = d.openNextFile(); e; e = d.openNextFile()) {
    const char *n = e.name();
    if (e.isDirectory() && n[0] == 'R') maxIdx = max(maxIdx, atoi(n + 1));
    e.close();
  }
  d.close();
  return maxIdx + 1;
}

void startRecord()
{
  int idx = nextRecordIndex();
  if (idx < 1 || idx > 9999) { sdFail("scan /EXG (or 9999 records)"); return; }
  snprintf(recDir, sizeof recDir, "%s/R%04d", DIR, idx);
  snprintf(recFile, sizeof recFile, "%s/data.csv", recDir);
  if (!SD.mkdir(recDir)) { sdFail("mkdir record folder"); return; }
  f = SD.open(recFile, FILE_WRITE);
  if (!f) { sdFail("open record file"); return; }
  f.println("elapsed_s,value");
  f.flush();
  t0 = esp_timer_get_time();
  lines = 0;
  state = RECORDING;
  logEvent("start %s", recDir);
}

void pauseRecord()
{
  f.flush();
  f.close();
  f = File();
  state = PAUSED;
  logEvent("pause %s", recDir);
}

void resumeRecord()
{
  f = SD.open(recFile, FILE_APPEND);
  if (!f) { sdFail("reopen record file"); return; }
  state = RECORDING;
  logEvent("resume %s", recDir);
}

void discardRecord()
{
  if (recDir[0] == '\0') { Serial.println("No record to discard"); return; }
  if (f) f.close();
  f = File();
  if ((SD.exists(recFile) && !SD.remove(recFile)) || !SD.rmdir(recDir)) { sdFail("discard record"); return; }
  logEvent("discard %s", recDir);
  recDir[0] = recFile[0] = '\0';
  state = IDLE;
  delBlinkUntil = millis() + DEL_BLINK_TOTAL_MS;
}

void executePressCount(int presses)
{
  if (state == SD_ERROR) { Serial.println("SD error: button ignored"); return; }
  if (presses >= 3) discardRecord();
  else if (presses == 2 && state == RECORDING) pauseRecord();
  else if (presses == 1 && state == PAUSED) resumeRecord();
  else if (presses == 1 && state == IDLE) startRecord();
}

void updateLed(uint32_t now)
{
  bool on;
  if ((int32_t)(delBlinkUntil - now) > 0) on = (now / DEL_BLINK_MS) % 2;
  else if (state == SD_ERROR) on = (now / ERR_BLINK_MS) % 2;
  else on = (state == RECORDING);
  digitalWrite(LED_PIN, on);
}

void setup()
{
  Serial.begin(115200);  // live stream for recorder.py when a laptop is attached
  pinMode(LED_PIN, OUTPUT);
  pinMode(BOOT_BTN, INPUT_PULLUP);
  analogReadResolution(12);  // 0-4095

  if (mountSd()) startRecord();

  q = xQueueCreate(500, sizeof(Sample));  // 2 s of buffer
  xTaskCreatePinnedToCore(sampler, "sampler", 4096, nullptr, 5, &samplerTask, 1);
}

void loop()
{
  static int lastRaw = HIGH;
  static int debouncedState = HIGH;
  static uint32_t lastDebounceMs = 0;
  static int pressCount = 0;
  static uint32_t firstPressMs = 0;

  uint32_t now = millis();
  updateLed(now);

  // Card gone or never found: remount every 2 s, then carry on in a NEW record (the old file may be cut short).
  if (state == SD_ERROR && now - lastRetryMs >= SD_RETRY_MS) {
    if (mountSd()) startRecord();
  }

  Sample s;
  // One sample per pass (waits <=10 ms), so the BOOT check below runs every 4 ms.
  if (xQueueReceive(q, &s, pdMS_TO_TICKS(10)) == pdTRUE) {
    Serial.println(s.adc);
    if (state == RECORDING && s.us >= t0) {
      // ponytail: writes are buffered, so a pulled card can go unnoticed for up to ~1 s (one flush).
      if (f.printf("%.4f,%u\n", (s.us - t0) / 1e6, s.adc) == 0) sdFail("write (card removed?)");
      else if (++lines % 250 == 0) f.flush();  // power-cut safety: lose at most ~1 s
    }
  }

  int raw = digitalRead(BOOT_BTN);
  if (raw != lastRaw) {
    lastDebounceMs = now;
    lastRaw = raw;
  }
  if ((now - lastDebounceMs) >= DEBOUNCE_MS && raw != debouncedState) {
    debouncedState = raw;
    if (debouncedState == LOW) {  // falling edge = new press
      if (pressCount == 0) firstPressMs = now;
      if (++pressCount >= 3) {
        executePressCount(3);
        pressCount = 0;
      }
    }
  }
  if (pressCount > 0 && (now - firstPressMs) > MULTI_PRESS_WINDOW_MS) {
    executePressCount(pressCount);
    pressCount = 0;
  }
}
