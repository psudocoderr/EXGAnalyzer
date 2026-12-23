#include <Adafruit_TinyUSB.h>



  // Single-channel EEG on an nRF52840 (Adafruit nRF52 core), framed serial protocol.
  //
  // BioAmp EXG Pill on A4, SAADC at 14 bit with 64x hardware oversampling, 250 Hz.
  // Full scale is 3.0 V (AR_INTERNAL_3_0). The header says adc14, which analyzer.py scales as
  // 5 V, so voltages it reports for this board are 5/3 too high. Frequencies are unaffected.
  // Record with: recorder/recorder.py --v9 --baud 921600
  //   "S:CFG:adc14:<nch>:<fs>"   once after the host sends "s"
  //   "D" + LIVE_BATCH lines "v1,..,vN,t_ms\n"   t_ms = sample index * sample period
  // Each frame is wrapped in NULs; the page splits on them. "q" stops streaming.

  const uint8_t PINS[] = { A4 };       // CH1..CH4
  const uint8_t NCH = sizeof(PINS);
  const uint32_t FS_HZ = 250;                      // multiple of 50 Hz: mains aliases onto 0/50 Hz
  const uint32_t SAMPLE_US = 1000000 / FS_HZ;
  const uint32_t LIVE_BATCH = 10;                  // samples per "D" frame (25 frames/s)
  const uint32_t BAUD = 921600;                    // must match openSerial() in web/index.html

  bool streaming;
  uint32_t idx, n, nextUs;
  char frame[1 + LIVE_BATCH * (NCH * 6 + 12)];
  size_t len = 1;

  void sendFrame(const char *p, size_t l)
  {
    Serial.write((uint8_t)0);
    Serial.write((const uint8_t *)p, l);
    Serial.write((uint8_t)0);
  }
void setup()
{
  Serial.begin(BAUD);
  analogReference(AR_INTERNAL_3_0);   // 0..3.0 V full scale from the internal reference
  analogReadResolution(14);       // 0..16383
  analogOversampling(64);         // 1, 2, 4, 8, 16, 32, 64, 128, or 256
  frame[0] = 'D';
  nextUs = micros();
}

//void setup()
//{
//  Serial.begin(BAUD);
//  analogReference(AR_INTERNAL);   // 0..3.6 V low-noise internal reference
//  analogReadResolution(14);       // 0..16383 (matches S:CFG:adc14)
//  frame[0] = 'D';
//  nextUs = micros();
//}
  void loop()
  {
    while (Serial.available()) {
      char c = Serial.read();
      if (c == 's') {
        // Source / channel count / rate first: the page builds its views and filters from it
        char cfg[32];
        int l = snprintf(cfg, sizeof(cfg), "S:CFG:adc14:%u:%lu", NCH, (unsigned long)FS_HZ);
        sendFrame(cfg, l);
        streaming = true;
        idx = n = 0;
        len = 1;
        nextUs = micros();
      } else if (c == 'q') {
        streaming = false;
      }
    }

    if ((int32_t)(micros() - nextUs) < 0) {
      return;
    }
    // Fixed schedule, not "now + period": a late loop catches up, so idx stays = time
    nextUs += SAMPLE_US;
    if (!streaming) {
      return;
    }

    for (uint8_t ch = 0; ch < NCH; ch++) {
      len += snprintf(frame + len, sizeof(frame) - len, "%u,", analogRead(PINS[ch]));
    }
    len += snprintf(frame + len, sizeof(frame) - len, "%lu\n",
                    (unsigned long)((uint64_t)idx * SAMPLE_US / 1000));
    idx++;
    if (++n == LIVE_BATCH) {
      sendFrame(frame, len);
      n = 0;
      len = 1;
    }
  }
