# EXGAnalyzer

Low-cost biopotential (EEG / ECG / EMG / EOG) acquisition and analysis using the
[Upside Down Labs BioAmp EXG Pill](https://github.com/upsidedownlabs/BioAmp-EXG-Pill).
Firmware samples the analog front end and streams it over USB serial. Python tools
record and analyse the signal (filtering, FFT, spectrograms).

> **Experimental.** Research/educational project, not a medical device.

## Repository layout

Each commit on `main` is one self-contained version: the tree holds only that
version's firmware and scripts. Older versions are reachable via their tags
(`git checkout v3`).

| Path | Contents |
|------|----------|
| `firmware/BioSignal-Recorder-v8/` | Current sketch: ESP32 + BioAmp EXG Pill on GPIO35. Exact mains-locked clock (500 Hz for 50 Hz mains), 4× oversampling, calibrated mV, sequence numbers, clipping stats, live hum-filtered column. |
| `recorder/recorder.py` | Captures the serial stream to CSV, with a live quality line (hum, clipping, ADC headroom, lost samples). `--check` only monitors. |
| `recorder/analyzer.py` | Post analysis: raw, filtered, FFT, PSD, band powers (delta to gamma), spectrogram. Also opens EDF files. |
| `recorder/exg_dsp.py` | Shared loading / filtering / spectral code. |
| `tools/` | `validate_dataset.py` (public-dataset validation), `bioamp_sim.py` (analog + firmware model), `design_firmware_filters.py`. |
| `tests/` | `pytest` suite, including a host build of the firmware and an end-to-end run over a pseudo-terminal. |
| `docs/HARDWARE.md` | **Read before wiring**: 5 V supply, divider, gain ("PGA") tuning, mains-hum checklist, clipping. |
| `docs/validation/` | Validation results on the EEGMMIDB dataset. |
| `data/` | Recorded sessions (gitignored, local only). See [data/README.md](data/README.md). |

### Versions

| Tag / branch | What it is |
|--------------|------------|
| `v1` | Upstream Upside Down Labs BioSignal-Recorder (WiFi + SPIFFS web UI) |
| `v2` | Own ESP32 WiFi/WebSocket recorder |
| `v3` | Serial-only multi-channel firmware, binary framed protocol + Python bridge |
| `v4`–`v6` | Simplified serial sampling, `synapse.h` filters, live viewer |
| `v7` | nRF52840 single-channel, recorder/analyzer split |
| `v7.5` | Same pipeline ported to ESP32 (also has the matplotlib live viewers) |
| `v8` | Exact mains-locked sampling, clipping/hum diagnostics, validated analysis |
| branch `esp32-test` | ADC + BioAmp diagnostic sketch |
| branch `web/esp32-exg-ap-dashboard` | Self-hosted WiFi AP with a browser dashboard |

## Quick start

1. **Wire it** ([docs/HARDWARE.md](docs/HARDWARE.md)): Pill VCC to **5V**, GND to GND,
   OUT → 10 kΩ → GPIO35 → 10 kΩ → GND. Laptop **on battery**.
2. Set `MAINS_HZ` (50 or 60) at the top of
   `firmware/BioSignal-Recorder-v8/BioSignal-Recorder-v8.ino` and flash it (Arduino IDE
   or arduino-cli, board "ESP32 Dev Module", Arduino-ESP32 core 2.x or 3.x).
3. Install Python dependencies:
   ```bash
   python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
4. Check the signal until hum and clipping are OK, then record and analyse:
   ```bash
   python recorder/recorder.py --check                         # live quality, Ctrl-C to stop
   python recorder/recorder.py --duration 60 --label eyes_open
   python recorder/recorder.py --duration 60 --label eyes_closed
   python recorder/analyzer.py data/v8/<timestamp>_eyes_closed.csv
   ```
   The port is auto-detected. Pass `--port COM5` or `--port /dev/ttyUSB0` if needed.
   The analyzer prints the band-power table and advice, and saves `<file>.png` and `<file>.json`.
5. (Optional) Re-run the validation:
   ```bash
   pytest -q tests/
   python tools/validate_dataset.py --subjects 1-10
   ```

## Validation

On 20 subjects of the public EEGMMIDB dataset (PhysioNet, also on Kaggle/OpenNeuro):
- **Berger effect:** with eyes closed, alpha rises in 20/20 subjects (median O1 alpha 14.6 % → 49.2 %).
- **Hardware chain:** pushing the same EEG through a model of the BioAmp, the ESP32 ADC and the
  compiled firmware, with 20 µV of mains hum added, changes band powers by < 2 percentage points
  and rejects the hum by > 30 dB.

See [docs/validation](docs/validation/README.md).

## Example results

| Eyes closed | Eyes open |
|---|---|
| ![Eyes closed](images/Eyes_Closed_both.png) | ![Eyes open](images/Eyes_Open_fft.png) |

## Safety

Only power the circuit from a battery or an isolated USB source (e.g. a laptop
running on battery). Never connect electrodes to a person while the device is
connected to mains-powered equipment.

## License

[MIT](LICENSE). `v1` is derived from
[upsidedownlabs/BioSignal-Recorder](https://github.com/upsidedownlabs/BioSignal-Recorder)
(MIT, see [docs/third-party/upsidedownlabs-LICENSE](docs/third-party/upsidedownlabs-LICENSE)).
