# Firmware guide

All sketches read a BioAmp EXG Pill and send samples over USB serial. Each branch holds only its own
version in `firmware/`. Hardware experiments are in [`tests/`](../tests/README.md).

## Versions

| Branch | Sketch | Board | Channels and pins | Serial output (115200 baud) |
|---|---|---|---|---|
| `main` | `BioSignal-Recorder-v7.5` | ESP32 | 1: GPIO32 | `value` |
| `sd-card` | `BioSignal-Recorder-v7.5` with SD recording | ESP32 DevKit V1 | 1: GPIO32 | `value`, plus status text |
| `multichannel-v8` | `BioSignal-Recorder-v8` | ESP32 | 2: GPIO32, 33 | `ch1,ch2` |
| `multichannel-v9` | `BioSignal-Recorder-v9` | ESP32 | 3: GPIO32, 33, 35 | `ch1,ch2,ch3` |
| `uno-r4` | `BioSignal-Recorder-R4` | Arduino UNO R4 | 1: A5 | `value` (14 bit, 5 V) |
| `nodemcu32s-eeg-serial-nofilters` | `nodemcu32s_eeg_serial_nofilters` | ESP32-S3 pins + ADS1015 | 1: ADS1015 AIN0 - AIN1 (SDA GPIO5, SCL GPIO6, RDY GPIO4) | `idx,mv` |

Switch version with `git checkout <branch>`.

The ADS1015 version runs at about 254 Hz and needs the recorder on its own branch. On a classic ESP32, change
its I2C pins before flashing, because GPIO6 belongs to the flash chip.

All the others target 250 Hz. That is an exact multiple of 50 Hz, so mains harmonics fold onto
0, 50 and 100 Hz and not into the EEG bands. ESP32 values are 12 bit (0-4095, about 3.3 V full scale).

The comment at the top of the R4 sketch says A0, but the code reads **A5**. Wire to A5.

## Timing

- **v7.5** checks `micros()` in `loop()`.
- **v8, v9 and R4** wait for the next 4 ms slot, and resynchronise if they fall more than one slot behind.

## Recording

```bash
python recorder/recorder.py --port /dev/ttyUSB0 --duration 60
python recorder/recorder.py --port /dev/ttyACM0 --duration 60 --adc adc14    # UNO R4
```

Two things to know:

- This `recorder.py` keeps only the **first** value on each line. For v8 and v9, use the recorder on their
  own branch, which saves every channel.
- Timestamps are the time each line reached the PC. The average rate is accurate, but the spacing
  between individual samples is not.

## SD card recording

The SD card versions, their wiring and their controls are on the `sd-card` branch.

## Safety

Run the circuit from a battery or a laptop on battery power. Never connect electrodes to a person
while the device is attached to mains-powered equipment.
