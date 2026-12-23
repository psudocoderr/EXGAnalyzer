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

All of them target 250 Hz. That rate is an exact multiple of 50 Hz, so mains harmonics fold onto
0, 50 and 100 Hz and not into the EEG bands. ESP32 values are 12 bit (0-4095, about 3.3 V full scale).

The comment at the top of the R4 sketch says A0, but the code reads **A5**. Wire to A5.

## Timing

- **v7.4 and v7.5 on `main`** check `micros()` in `loop()`.
- **v8, v9 and R4** wait for the next 4 ms slot, and resynchronise if they fall more than one slot behind.
- **v7.5 with SD recording** samples in its own FreeRTOS task and averages four reads per sample. Samples go through a
  2-second queue, so a slow SD write delays the writing and not the sampling.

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

## SD card recording (v7.5)

Wiring, on the HSPI bus:

| SD module | ESP32 |
|---|---|
| SCK / MISO / MOSI / CS | GPIO14 / 27 / 13 / 26 |
| VCC | VIN for a 5 V module with a regulator, 3V3 for a bare adapter |
| GND | GND |

**The card needs two partitions.** v7.5 only mounts partition 2, which must be FAT32. A normal
single-partition card is reported as an SD error, and nothing is written to it.

| Control | Action |
|---|---|
| EN (reset) | Start a new record |
| BOOT once | Resume a paused record, or start a new one when idle |
| BOOT twice | Pause; the file is flushed and closed |
| BOOT three times | **Delete the latest record**, then stay idle |

| Blue LED | Meaning |
|---|---|
| Steady | Recording |
| Off | Paused or idle |
| Slow blink | SD problem, retried every 2 s |
| Fast blink | Record deleted |

Each record is `/EXG/RNNNN/data.csv` with the columns `elapsed_s,value`. A pause shows up as a jump in
`elapsed_s`. `/EXG/events.log` lists starts, pauses, deletions and SD faults. The file is flushed every
250 samples, so a power cut loses about one second. Serial output continues whatever the SD state.

### How the SD approach developed

| Version | Files on the card | Controls |
|---|---|---|
| `tests/sd-flat` | `/EXG/rec_NNNN.csv` | BOOT stops |
| `tests/sd-session` | `/EXG/SNNNN/rec_0001.csv` | BOOT stops |
| `firmware/BioSignal-Recorder-v7.5` | `/EXG/RNNNN/data.csv` and `events.log` | Pause, resume, delete, card recovery |

The two earlier versions mount the card's default partition, so they work with an ordinary FAT32 card.

## Safety

Run the circuit from a battery or a laptop on battery power. Never connect electrodes to a person
while the device is attached to mains-powered equipment.
