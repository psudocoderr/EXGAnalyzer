# tests/

Standalone sketches for trying out ADCs, boards and SD layouts. Each folder except `analysis` is a complete Arduino
sketch. For the main recorder versions see [docs/FIRMWARE.md](../docs/FIRMWARE.md); for the
measurement plan see [docs/TESTING.md](../docs/TESTING.md).

| Folder | Hardware | What it does |
|---|---|---|
| `ads1015-serial` | ESP32-S3 pins + ADS1015 | Streams `idx,mv` at about 254 Hz, unfiltered |
| `ads1015-wifi` | NodeMCU-32S + ADS1015 | 250 Hz over serial, plus a phone dashboard over Wi-Fi |
| `ads1115-hwtest` | ESP32 + ADS1115 | PASS/FAIL check of the I2C bus, registers, inputs and speed |
| `esp32-adc` | ESP32 DevKit V1 | Menu-driven diagnosis of the built-in ADC and the Pill |
| `nrf52840-serial` | nRF52840, Pill on A0 | The v7 recorder: plain 12-bit values |
| `nrf52840-framed` | nRF52840, Pill on A4 | 14 bit, oversampled, framed protocol with device timestamps |
| `sd-flat` | ESP32 + SD card | First SD version: all recordings in one folder |
| `sd-session` | ESP32 + SD card | Second SD version: one folder per session |

## Building

```bash
arduino-cli compile --fqbn esp32:esp32:esp32 tests/ads1115-hwtest
arduino-cli compile --fqbn esp32:esp32:esp32s3 tests/ads1015-serial
arduino-cli compile --fqbn esp32:esp32:nodemcu-32s tests/ads1015-wifi    # needs the WebSockets library
arduino-cli compile --fqbn adafruit:nrf52:feather52840 tests/nrf52840-serial
```

Use the FQBN of your own nRF52840 board. Add `-u -p <port>` to upload.

## ADS1015

**`ads1015-serial`** measures AIN0 - AIN1 at ±2.048 V and averages 13 conversions per output sample.
The ADS1015's internal clock can be off by up to 10%, so the recorder in this folder measures the real rate.
Don't use `recorder/recorder.py` here: it would save the sample index instead of the voltage.

```bash
python tests/ads1015-serial/recorder.py --port /dev/ttyACM0 --duration 60
python tests/ads1015-serial/analyzer.py --csv <file printed by the recorder>
```

The default pins include GPIO6, which a classic ESP32 uses for its flash chip. Change `SDA_PIN` and
`SCL_PIN` before flashing one.

**`ads1015-wifi`** is timed by the ESP32 instead of the ADS1015, and flags samples near the Pill's rails.
Set `STA_SSID` and `STA_PASS` locally and don't commit them. If it can't join, it starts its own
access point, `EXG-Monitor`, whose password is in the sketch.

```bash
python tests/ads1015-wifi/exg_record.py -t 60 --live
python tests/ads1015-wifi/exg_analyse.py <file> --show
```

Wiring for each is in the comment at the top of the sketch.

## ADS1115

`ads1115-hwtest` expects SDA on GPIO21, SCL on GPIO22, and A0-A3 wired in parallel with GPIO32, 33, 34
and 35. Open the serial monitor at 115200 baud; it runs once and ends with `ALL PASS` or a failure count.

## ESP32 ADC

`esp32-adc` takes commands `1`-`9` over serial at 115200 baud, and `h` lists them. Never put more than
3.3 V on an ADC pin.

## nRF52840

- `nrf52840-serial` works with `recorder/recorder.py`. Its on-board filters (`synapse.h`) are included
  but switched off. Its delay is added on top of the read time, so it runs slightly below 250 Hz.
- `nrf52840-framed` needs `recorder/recorder.py --v9 --baud 921600`. `analyzer.py` scales its data as
  5 V when full scale is 3.0 V, so voltages read 5/3 too high; frequencies are correct.

## Analysis checks

These are in `tests/analysis/` and use the scripts in [`analysis/`](../analysis/README.md).

| Script | What it does |
|---|---|
| `test_simple_analyser.py`, `test_filter.py` | Check the filters on synthetic signals; each prints `ok` |
| `qc.py` | Scores a recording PASS/FAIL against [docs/TESTING.md](../docs/TESTING.md) |
| `baseline.py` | Runs `analyzer.py` and `analyzer_v2.py` over the public datasets in `data/EEG_Dataset` (needs `mne` and `pyarrow`) |
