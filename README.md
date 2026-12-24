# EXGAnalyzer

Low-cost biopotential (EEG / ECG / EMG / EOG) acquisition and analysis using the
[Upside Down Labs BioAmp EXG Pill](https://github.com/upsidedownlabs/BioAmp-EXG-Pill).
Firmware samples the analog front end and streams it over USB serial. Python tools
record and analyse the signal (filtering, FFT, spectrograms).

> **Experimental.** Research/educational project, not a medical device.

## Repository layout

`main` holds the current single-channel version. Other firmware variants live on their own branches, and
older versions are reachable via their tags (`git checkout v3`).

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

### Versions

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
| branch `esp32-test` | ADC + BioAmp diagnostic sketch |
| branch `web/esp32-exg-ap-dashboard` | Self-hosted WiFi AP with a browser dashboard |

## Quick start

1. Connect the BioAmp EXG Pill's output to **GPIO32** and flash
   `firmware/BioSignal-Recorder-v7.5/BioSignal-Recorder-v7.5.ino` to an ESP32 (Arduino IDE / arduino-cli).
2. Install Python dependencies:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Record and analyse (sessions land in `data/v7.5/`):
   ```bash
   python recorder/recorder.py --port /dev/ttyUSB0 --duration 30
   python analysis/analyzer.py --csv data/v7.5/eeg_session_<timestamp>.csv
   ```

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

To make the same plots from your own recording (analyser v2 also needs `pip install mne`):

```bash
python analysis/simple_analyser.py recording.csv --fs 250
python analysis/analyzer_v2.py --file recording.csv --fs 250
```

## Safety

Only power the circuit from a battery or an isolated USB source (e.g. a laptop
running on battery). Never connect electrodes to a person while the device is
connected to mains-powered equipment.

## License

[MIT](LICENSE). `v1` is derived from
[upsidedownlabs/BioSignal-Recorder](https://github.com/upsidedownlabs/BioSignal-Recorder)
(MIT, see [docs/third-party/upsidedownlabs-LICENSE](docs/third-party/upsidedownlabs-LICENSE)).
