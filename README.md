# EXGAnalyzer

Low-cost biopotential (EEG / ECG / EMG / EOG) acquisition and analysis using the
[Upside Down Labs BioAmp EXG Pill](https://github.com/upsidedownlabs/BioAmp-EXG-Pill).
A microcontroller samples the Pill 250 times a second and streams the values over USB serial. Python tools
then record, view and analyse the signal (filtering, FFT, spectrograms, band powers).

> **Experimental.** This is a research and educational project, not a medical device. Read [Safety](#safety)
> before connecting electrodes to anyone.

## Contents

- [How it works](#how-it-works)
- [Hardware](#hardware)
- [Quick start](#quick-start)
- [Recording](#recording)
- [Live viewing](#live-viewing)
- [Analysis](#analysis)
- [Checking recording quality](#checking-recording-quality)
- [v7.5 results](#v75-results)
- [Versions and branches](#versions-and-branches)
- [Repository layout](#repository-layout)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)
- [Safety](#safety)

## How it works

```text
electrodes -> BioAmp EXG Pill -> ESP32 ADC (12 bit, 250 Hz) -> USB serial -> recorder.py -> CSV -> analysers
                                                                    \-> live viewers / web dashboard
```

- **The firmware does very little.** v7.5 reads the ADC every 4 ms and prints the raw value (0-4095), one per
  line. Filtering happens on the computer, so the recording always keeps the original signal.
- **Why 250 Hz:** it is an exact multiple of 50 Hz. The ADC has no anti-alias filter, and at this rate 50 Hz
  mains harmonics fold onto 0, 50 and 100 Hz and stay out of most of the EEG range. This does not hold for
  60 Hz mains.

## Hardware

| Part | Notes |
|---|---|
| ESP32 development board | Used by v7.5 on `main`. Other boards are on [other branches](#versions-and-branches). |
| BioAmp EXG Pill | One per channel |
| Electrodes and BioAmp cable | Three electrodes: two measuring, one reference |
| Two resistors | Voltage divider, if the Pill runs from 5 V |
| Laptop running on battery | See [Safety](#safety) |

### Wiring

| BioAmp EXG Pill | ESP32 |
|---|---|
| VCC | 5 V (VIN) |
| GND | GND |
| OUT | **GPIO32, through a voltage divider** |

> **Do not connect a 5 V Pill straight to GPIO32.** Its output can go above the 3.3 V limit of an ESP32 pin
> and damage the board. A divider with 10 kΩ from OUT to GPIO32 and 15 kΩ from GPIO32 to GND brings 5 V down to
> 3.0 V. These values are calculated, so measure the voltage before connecting the ESP32.

- **Check the polarity.** The datasheet warns that swapping VCC and GND destroys the Pill.
- **3.3 V supply:** the [datasheet](docs/BioAmp-EXG-Pill-Data-Sheet.pdf) says the Pill can be configured for
  3.3 V instead.
- **Voltages in the plots** are measured at the ESP32 pin, after any divider and the Pill's gain. They are not
  the voltages on the skin.

### Electrode placement

| Signal | Measuring electrodes | Notes |
|---|---|---|
| EEG, back of the head | O1 and O2, or O1 and a reference | Best place to look for alpha with eyes closed |
| EEG, forehead | Fp1 and Fp2 | No hair in the way, but picks up blinks |
| EOG, left/right | Outer corner of each eye | Used by the eye-movement tools |
| EOG, up/down and blinks | Above and below one eye | |
| ECG | Lead II: right arm and left leg | |
| EMG | Two electrodes along the muscle | |

The third electrode is the reference, for example on the bone behind the ear. The Pill is set up for EEG and EOG
by default. For better ECG and EMG, the datasheet recommends closing its band-pass solder jumper.

## Quick start

You need Python 3, and either the Arduino IDE or `arduino-cli` with ESP32 board support.

1. **Get the code and install the Python packages.**
   ```bash
   git clone https://github.com/psudocoderr/EXGAnalyzer.git
   cd EXGAnalyzer
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   pip install mne          # only for analyzer_v2.py
   ```
2. **Wire the Pill** as shown in [Wiring](#wiring), without attaching electrodes to anyone yet.
3. **Flash the firmware.** In the Arduino IDE, open
   `firmware/BioSignal-Recorder-v7.5/BioSignal-Recorder-v7.5.ino`. With `arduino-cli`:
   ```bash
   arduino-cli compile --fqbn esp32:esp32:esp32 -u -p /dev/ttyUSB0 firmware/BioSignal-Recorder-v7.5
   ```
4. **Switch the laptop to battery**, attach the electrodes and wait about 30 seconds for them to settle.
5. **Record for 30 seconds.**
   ```bash
   python recorder/recorder.py --port /dev/ttyUSB0 --duration 30
   ```
6. **Analyse it**, using the file name the recorder printed.
   ```bash
   python analysis/simple_analyser.py data/v7.5/eeg_session_<timestamp>.csv
   ```

The port is usually `/dev/ttyUSB0` or `/dev/ttyACM0` on Linux, and `COM3` or similar on Windows.

## Recording

```bash
python recorder/recorder.py --port /dev/ttyUSB0 --duration 60
```

| Option | Default | Meaning |
|---|---|---|
| `--port` | `/dev/ttyUSB0` | Serial port |
| `--duration` | `120` | Seconds to record |
| `--csv` | `data/v7.5/eeg_session_<timestamp>.csv` | Output file |
| `--baud` | `115200` | Serial speed |
| `--adc` | none | Saves the ADC scaling with the recording. Use `adc14` for an UNO R4 |
| `--v9` | off | Framed protocol used by the `nrf52840-framed` test sketch, with `--baud 921600`. Not for the v9 branch |

The CSV has two columns:

```text
elapsed_s,value
0.0,1859.0
```

`elapsed_s` is when the line reached the computer, and `value` is the raw ADC reading. The average sample rate is
accurate, but the spacing between individual samples is not.

To record without a computer, use the SD card firmware on the
[`sd-card` branch](https://github.com/psudocoderr/EXGAnalyzer/tree/sd-card). Its firmware guide covers the
wiring, card layout and buttons.

## Live viewing

Only one program can use the serial port at a time, so close the recorder first.

| Tool | Command | Shows |
|---|---|---|
| Live viewer | `python recorder/Live_EEG_viewer.py` | Trace and FFT |
| Live viewer v2 | `python recorder/Live_EEG_viewer_v2.py` | The same, plus a rolling spectrogram |
| Live viewer v3 | `python recorder/Live_EEG_viewer_v3.py` | v2 for the Arduino UNO R4 |
| Clip monitor | `python recorder/clip_monitor.py /dev/ttyUSB0` | Percentage of clipped samples, once a second |

The viewers' serial port is set at the top of each file. More detail is in
[recorder/README.md](recorder/README.md).

### Browser dashboards

```bash
python -m http.server 8765 --bind 127.0.0.1 -d web
```

Then open <http://localhost:8765> in Chrome or Edge, which support Web Serial.

- **EXG Monitor** (`index.html`): live signal and timed logging to CSV. It treats a one-value-per-line board as an
  UNO R4, so with v7.5 on an ESP32 the voltages read about 2.6 times too low. Frequencies are not affected.
- **EOG Gaze** (`eog.html`): follows your eyes after a short calibration. Written for the UNO R4 firmware.

### Eye movement (EOG)

| Tool | What it does |
|---|---|
| `python recorder/eog_calibrate.py /dev/ttyUSB0` | Follow a dot on the screen, then see how well each direction separates |
| `python scripts/eog_app.py /dev/ttyUSB0` | Learns your blinks and left/right looks, then detects them live. Needs `pip install PyQt5` |

## Analysis

Each analyser saves a PNG next to the recording. All options are in [analysis/README.md](analysis/README.md).

| Script | Shows | Best for |
|---|---|---|
| `simple_analyser.py` | Raw values and FFT | A quick check |
| `analyzer.py` | Filtered signal, power spectrum, spectrogram | Everyday use, all channels |
| `analyzer_v2.py` | The above plus clipping, artifacts, mains hum and band powers | One channel in depth |

```bash
python analysis/simple_analyser.py recording.csv --fs 250
python analysis/analyzer.py --csv recording.csv
python analysis/analyzer_v2.py --file recording.csv --fs 250
```

The EEG bands used by `analyzer_v2.py`:

| Band | Range | Often seen with |
|---|---|---|
| Delta | 1-4 Hz | Deep sleep, but also movement and electrode drift |
| Theta | 4-8 Hz | Drowsiness |
| Alpha | 8-13 Hz | Relaxed with eyes closed, strongest at the back of the head |
| Beta | 13-30 Hz | Alertness, but also muscle activity |
| Gamma | 30-45 Hz | Mostly muscle activity in scalp recordings |

## Checking recording quality

Score a recording before reading anything into it:

```bash
python scripts/qc.py data/v7.5/eeg_session_<timestamp>.csv
python scripts/qc.py session.csv --blocks 30     # eyes open/closed, 30 s each, starting open
```

| Check | Pass | A fail usually means |
|---|---|---|
| Sample rate | 250 ± 0.5 Hz | Firmware timing or a slow serial link |
| Longest gap | 20 ms or less | USB stalls or dropped lines |
| Clipping | 0% | Loose electrode, DC offset or too much gain |
| Mains hum | 30% or less | Poor contact, wiring or mains-powered equipment nearby |
| Alpha, closed/open | 1.5 or more | Electrode placement, or the signal is not EEG |

The [testing roadmap](docs/TESTING.md) goes from a bench test with no person attached up to task recordings.

## v7.5 results

Four recordings made with the SD card build of v7.5 (`sd-card` branch), dated December 2026. The ADC never
clipped and there is no clear 50 Hz mains peak in any of them.

| Recording | Length | Clipped | Mains (share of raw power) | Artifact windows | Delta | Theta | Alpha | Beta | Gamma |
|---|---|---|---|---|---|---|---|---|---|
| `rec_0015` | 100 s | 0% | 0.01% | 11 of 100 | 43.0% | 21.2% | 20.7% | 12.5% | 2.6% |
| `rec_0017` | 91 s | 0% | 0.00% | 8 of 91 | 57.7% | 16.3% | 9.4% | 12.2% | 4.3% |
| `rec_0018` | 95 s | 0% | 0.00% | 9 of 95 | 68.1% | 14.1% | 10.1% | 5.8% | 1.8% |
| `rec_0021` | 44 s | 0% | 0.00% | 4 of 44 | 71.0% | 13.8% | 7.3% | 5.1% | 2.7% |

Band powers are from `analyzer_v2.py`, with the artifact windows left out.

**Simple analyser**, `rec_0015`: raw values and FFT.

![Simple analyser: raw signal and FFT of rec_0015](images/v7.5_rec_0015_simple.png)

**Analyser v2**, `rec_0015`: artifacts, filtered signal, power spectrum and spectrogram.

![Analyser v2: full report for rec_0015](images/v7.5_rec_0015_analysis.png)

**What this does and does not show**

- The electronics and SD recording give an unclipped signal with very little mains hum.
- Most of the power is below 4 Hz, where movement, eye movement and electrode drift also appear.
- What the person was doing was not noted, so these recordings do not confirm brain activity. That needs the
  eyes open/closed test (T3) in the [testing roadmap](docs/TESTING.md).
- These are the better recordings. Many other v7.5 sessions were clipped or dominated by mains hum.
- Lines damaged while writing to the SD card (under 0.5% of each file) were removed first.

## Versions and branches

| Tag / branch | What it is |
|--------------|------------|
| `v1` | Upstream Upside Down Labs BioSignal-Recorder (WiFi + SPIFFS web UI) |
| `v2` | Own ESP32 WiFi/WebSocket recorder |
| `v3` | Serial-only multi-channel firmware, binary framed protocol + Python bridge |
| `v4`–`v6` | Simplified serial sampling, `synapse.h` filters, live viewer |
| `v7` | nRF52840 single-channel, recorder/analyzer split |
| `v7.5`, `main` | Same pipeline ported to ESP32 |
| branch `sd-card` | v7.5 with recording to an SD card |
| branch `multichannel-v8` | Two channels on ESP32 |
| branch `multichannel-v9` | Three channels on ESP32 |
| branch `uno-r4` | Single channel on Arduino UNO R4 (14 bit, 5 V) |
| branch `nodemcu32s-eeg-serial-nofilters` | Single channel on ESP32 with an external ADS1015 ADC, unfiltered |
| branch `esp32-test` | ADC + BioAmp diagnostic sketch |
| branch `web/esp32-exg-ap-dashboard` | Self-hosted WiFi AP with a browser dashboard |

Switch with `git checkout <branch>`. Pins, output formats and timing for each are in the
[firmware guide](docs/FIRMWARE.md). For v8 and v9, use the recorder on their own branch: the one on `main` saves
only the first channel.

## Repository layout

| Path | Contents |
|------|----------|
| `firmware/BioSignal-Recorder-v7.5/` | Current sketch: single-channel EEG on ESP32 (**GPIO32**) at 250 Hz over serial. |
| `recorder/` | `recorder.py` (capture to CSV), live viewers, clip monitor, EOG calibration. See [recorder/README.md](recorder/README.md). |
| `analysis/` | Three offline analysers, from a quick check to a detailed report. See [analysis/README.md](analysis/README.md). |
| `scripts/` | Recording quality check (`qc.py`), eye-movement app, filter tests. See [scripts/README.md](scripts/README.md). |
| `web/` | Browser signal and EOG dashboards. |
| `tests/` | Hardware test sketches (ADS1015, ADS1115, ESP32 ADC, nRF52840). See [tests/README.md](tests/README.md). |
| `docs/` | [Firmware guide](docs/FIRMWARE.md), [testing roadmap](docs/TESTING.md), BioAmp EXG Pill datasheet, third-party licenses. |
| `data/` | Recorded sessions (gitignored, local only). See [data/README.md](data/README.md). |
| `images/` | Example plots. |

## Troubleshooting

| Problem | Try |
|---|---|
| `Permission denied` on the serial port (Linux) | Add yourself to the port's group, usually `dialout` or `uucp`, then log in again |
| Port busy | Close the Serial Monitor, live viewer, recorder or browser tab using it |
| No samples recorded | Check the port, and that the baud rate is 115200 |
| Values stuck at 0 or 4095 | Check the wiring and electrodes, and watch `clip_monitor.py` while adjusting them |
| Large 50 Hz hum | Unplug the charger, clean the skin, use fresh electrodes, and keep leads short and twisted together |
| `No module named 'mne'` | `pip install mne` |
| Dashboard has no Connect button | Use Chrome or Edge, and open it through `localhost` |
| Voltages wrong for an UNO R4 | Record with `--adc adc14`. `analyzer_v2.py` always assumes 12 bit and 3.3 V |

To check the software without hardware:

```bash
python scripts/test_filter.py
python scripts/test_simple_analyser.py
node web/eog-core.test.js
```

Each one prints `ok`.

## Known limitations

- **Not yet shown to record EEG.** The eyes open/closed test in the testing roadmap has no logged result.
- **No anti-alias filter** before the ADC, so noise above 125 Hz folds into the recording.
- **The ESP32 ADC is noisy**, and not linear near 0 V and 3.3 V. Keep the signal near the middle of the range.
- **One channel on `main`.**

## Safety

- Run the circuit from a battery, or from a laptop that is **running on battery with its charger unplugged**.
- **Never connect electrodes to a person while the device is attached to mains-powered equipment.** This includes
  a charging laptop, a desktop computer, or an external monitor or dock plugged into the laptop.
- Do not use it for diagnosis, or for any decision about someone's health.
- Recordings are personal data. `data/` is ignored by git, so nothing in it is uploaded unless you copy it out.

## License

[MIT](LICENSE). `v1` is derived from
[upsidedownlabs/BioSignal-Recorder](https://github.com/upsidedownlabs/BioSignal-Recorder)
(MIT, see [docs/third-party/upsidedownlabs-LICENSE](docs/third-party/upsidedownlabs-LICENSE)).
