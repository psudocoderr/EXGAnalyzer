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
| `firmware/BioSignal-Recorder-v7.5/` | Current sketch: single-channel EEG on ESP32 (GPIO35) at 250 Hz over serial, filtered with `synapse.h`. |
| `recorder/` | Python tools for the current version: `recorder.py` (capture to CSV), `analyzer.py` (offline filtering, artifact mapping, Welch PSD/FFT/spectrogram; CSV or EDF), `Live_EEG_viewer*.py`. |
| `data/` | Recorded sessions (gitignored, local only). See [data/README.md](data/README.md). |
| `docs/` | BioAmp EXG Pill datasheet, notes, third-party licenses. |
| `images/` | Example analysis figures. |

### Versions

| Tag / branch | What it is |
|--------------|------------|
| `v1` | Upstream Upside Down Labs BioSignal-Recorder (WiFi + SPIFFS web UI) |
| `v2` | Own ESP32 WiFi/WebSocket recorder |
| `v3` | Serial-only multi-channel firmware, binary framed protocol + Python bridge |
| `v4`–`v6` | Simplified serial sampling, `synapse.h` filters, live viewer |
| `v7` | nRF52840 single-channel, recorder/analyzer split |
| `v7.5` | Same pipeline ported to ESP32 |
| branch `esp32-test` | ADC + BioAmp diagnostic sketch |
| branch `web/esp32-exg-ap-dashboard` | Self-hosted WiFi AP with a browser dashboard |

## Quick start

1. Flash `firmware/BioSignal-Recorder-v7.5/BioSignal-Recorder-v7.5.ino` to an ESP32
   (Arduino IDE / arduino-cli).
2. Install Python dependencies:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Record and analyse (sessions land in `data/v7.5/`):
   ```bash
   python recorder/recorder.py --port /dev/ttyUSB0 --duration 30
   python recorder/analyzer.py --file data/v7.5/eeg_session_<timestamp>.csv --fs 250
   ```

## Analyzer

`recorder/analyzer.py` takes one recording, chosen by hand (a `recorder.py` CSV or an EDF file), and writes
`<name>_analysis.png` + `<name>_analysis.json` next to it:

1. **Raw** signal with ADC-rail clipping marked in red and artifact windows shaded.
2. **Filtered** signal: zero-phase FIR notch at mains (+ harmonics), optional `--bandstop LO HI`, band-pass (default 1-40 Hz).
3. **Welch PSD** of raw vs filtered vs artifact-free data, with the mains peak, its share of raw power and the dB attenuation annotated.
4. **FFT** amplitude spectrum (Hann window).
5. **Spectrogram** with artifact windows in a strip along the top.

Artifacts are flagged per 1 s window: clipping, flat line, amplitude outliers (robust z > 5, capped at `--p2p-limit` uV),
and muscle noise (high-frequency power ratio outliers). Band powers come from the artifact-free PSD only.

```bash
python recorder/analyzer.py --file session.csv --fs 250 [--gain <amp gain>] [--mains 50] [--bandstop 26 28]
python recorder/analyzer.py --file S001R02.edf --channel O1 [--reference average --ica]
```

Without `--gain`, amplitudes are at the ADC pin (mV), not at the scalp.

![EEGMMIDB S001R02, O1, eyes closed](images/eegmmidb_S001R02_O1_analysis.png)

*Example: PhysioNet EEG Motor Movement/Imagery Database (EEGMMIDB), subject 1, eyes-closed baseline, O1.
Alpha is 68% of 1-40 Hz band power here vs 15% in the eyes-open run (R01). Data: Schalk et al., 2004;
Goldberger et al., 2000; ODC-By 1.0.*

## Example results

The two images below come from the upstream project (`Lakshyaa1/EEGAnalyzer`), not from this hardware.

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
