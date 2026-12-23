# Firmware guide

All sketches read a BioAmp EXG Pill and send samples over USB serial. Each branch holds only its own
version in `firmware/`. Hardware experiments are in [`tests/`](../tests/README.md).

## Versions

| Branch | Sketch | Board | Channels and pins | Serial output (115200 baud) |
|---|---|---|---|---|
| `main` | `BioSignal-Recorder-v7.4` | ESP32 | 1: GPIO34 | `value` |
| `main` | `BioSignal-Recorder-v7.5` | ESP32 | 1: GPIO32 | `value` |
| `sd-card` | `BioSignal-Recorder-v7.5` with SD recording | ESP32 DevKit V1 | 1: GPIO32 | `value`, plus status text |
| `multichannel-v8` | `BioSignal-Recorder-v8` | ESP32 | 2: GPIO32, 33 | `ch1,ch2` |
| `multichannel-v9` | `BioSignal-Recorder-v9` | ESP32 | 3: GPIO32, 33, 35 | `ch1,ch2,ch3` |
| `uno-r4` | `BioSignal-Recorder-R4` | Arduino UNO R4 | 1: A5 | `value` (14 bit, 5 V) |

Switch version with `git checkout <branch>`.

All of them target 250 Hz. That is an exact multiple of 50 Hz, so mains harmonics fold onto
0, 50 and 100 Hz and not into the EEG bands. ESP32 values are 12 bit (0-4095, about 3.3 V full scale).

The comment at the top of the R4 sketch says A0, but the code reads **A5**. Wire to A5.

## Timing

- **v7.4 and v7.5** check `micros()` in `loop()`.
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
