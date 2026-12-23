# Firmware guide

All sketches read a BioAmp EXG Pill and send samples over USB serial. The main versions are in
`firmware/`. Hardware experiments are in [`tests/`](../tests/README.md).

## Versions

| Sketch | Board | Channels and pins | Serial output (115200 baud) |
|---|---|---|---|
| `BioSignal-Recorder-v7.4` | ESP32 | 1: GPIO34 | `value` |
| `BioSignal-Recorder-v7.5` | ESP32 | 1: GPIO35 | `value` |
| `BioSignal-Recorder-v8` | ESP32 | 2: GPIO32, 33 | `ch1,ch2` |
| `BioSignal-Recorder-v9` | ESP32 | 3: GPIO32, 33, 35 | `ch1,ch2,ch3` |
| `BioSignal-Recorder-R4` | Arduino UNO R4 | 1: A5 | `value` (14 bit, 5 V) |

All of them target 250 Hz. That is an exact multiple of 50 Hz, so mains harmonics fold onto
0, 50 and 100 Hz and not into the EEG bands. ESP32 values are 12 bit (0-4095, about 3.3 V full scale).

The comment at the top of the R4 sketch says A0, but the code reads **A5**. Wire to A5.

## Timing

- **v7.4** checks `micros()` in `loop()`.
- **v8, v9 and R4** wait for the next 4 ms slot, and resynchronise if they fall more than one slot behind.
- **v7.5** waits a fixed 4 ms after each read, so it runs slightly below 250 Hz.

## Recording

```bash
python recorder/recorder.py --port /dev/ttyUSB0 --duration 60
python recorder/recorder.py --port /dev/ttyACM0 --duration 60 --adc adc14    # UNO R4
```

Two things to know:

- `recorder.py` keeps only the **first** value on each line, so v8 and v9 recordings contain channel 1 only.
  The `multichannel-v8` and `multichannel-v9` branches have recorders that save every channel.
- Timestamps are the time each line reached the PC. The average rate is accurate, but the spacing
  between individual samples is not.

## SD card recording

The SD card versions, their wiring and their controls are on the `sd-card` branch.

## Safety

Run the circuit from a battery or a laptop on battery power. Never connect electrodes to a person
while the device is attached to mains-powered equipment.
