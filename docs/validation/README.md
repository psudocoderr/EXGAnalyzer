# Validation

Two layers. Both are reproducible from the repo.

## 1. Pipeline tests: `pytest -q tests/` (14 tests, ≈15 s)

| Test | What it proves |
|---|---|
| Parseval / band power | a 20 µV 10 Hz sine gives 200 µV² of alpha power (±5 %) |
| Mains + harmonics, 50 and 60 Hz | 50 µV hum (4 harmonics) → < 0.05 µV after filtering; signal amplitude kept within 2 % |
| FFT scaling | amplitude spectrum reads sine peaks in µV |
| Clipping | saturated samples flagged; their epochs excluded from spectra |
| Lost samples | sequence gaps detected and re-inserted, so the time axis stays exact |
| Legacy CSV | v7/v7.5 recordings still load |
| Firmware filter response | live filter: flat in band, ≥ 60 dB down at mains and 2× mains (both 50 and 60 Hz builds) |
| Header is current | `exg_filters.h` equals the output of `tools/design_firmware_filters.py` |
| Firmware (host build) | the **unmodified `.ino`**, compiled with g++ against mocks of the Arduino APIs, runs at exactly 500 Hz, scales correctly to µV (alpha and theta power within 8–10 %), and removes hum in the live column |
| Firmware clipping | a 400 µV electrode pop saturates the modelled amplifier; firmware `# stat clip=` and recorder flags agree |
| 3.3 V supply | a Pill powered from 3.3 V is detected and reported with advice |
| **End-to-end over a pseudo-terminal** | firmware in real time → pty → the real `recorder.py` → CSV → `analyzer.py`. Checks that nothing is lost (apart from gaps the firmware itself reports), the measured host rate is 500 Hz, hum is removed, and the figure and JSON are written |

## 2. Public EEG dataset: `python tools/validate_dataset.py --subjects 1-20`

**Dataset:** EEG Motor Movement/Imagery Dataset (EEGMMIDB; Schalk et al., *IEEE TBME*
2004; Goldberger et al., *Circulation* 2000), as distributed by PhysioNet. The same
files are mirrored on Kaggle and on OpenNeuro (ds004362). Runs R01 (1 min eyes
open) and R02 (1 min eyes closed); channels O1/Oz/O2; 160 Hz. The script downloads
from PhysioNet and falls back to the OpenNeuro S3 mirror. In this build environment
Hugging Face, Kaggle and PhysioNet were blocked, so the OpenNeuro copy was used.
The SHA-256 of `S001R02.edf` was checked against OpenNeuro's git-annex key.

**A. Physiology (Berger effect).** Alpha relative power must rise with eyes closed.

- O1: **20/20 subjects**, Oz: 20/20, O2: 20/20
- median O1 alpha: **14.6 % (eyes open) → 49.2 % (eyes closed)**, peak at 10 Hz

**B. Hardware chain.** Each subject's O1 signal goes through the BioAmp model (gain,
VCC/2 idle, rail clipping), plus 20 µV of 50 Hz mains hum with harmonics, the 10k/10k
divider, ESP32 ADC noise and 1 mV quantisation, and the compiled v8 firmware. Band
powers are then compared with the original file.

| Simulated gain | Subjects within 3 pp on every band | Worst error | Hum rejection | Max clipping |
|---|---|---|---|---|
| 11 000 (default) | 20/20 | 1.99 pp | ≥ 30 dB on all | 3.2 % (artifacts > ±210 µV) |
| 3 500 (R3 = 470 k) | 20/20 | 1.85 pp | ≥ 30 dB on all | **0 %** |

![validation](validation_eegmmidb_gain11000.png)

Raw numbers: `validation_eegmmidb_gain11000.json`, `validation_eegmmidb_gain3500.json`.

Example analyzer output on the same data (subject 1, O1):

| Eyes open | Eyes closed |
|---|---|
| ![eo](example_analysis_S001R01_O1_eyes_open.png) | ![ec](example_analysis_S001R02_O1_eyes_closed.png) |

## Limits

- The ESP32 firmware was compiled and run on a PC against mocked Arduino APIs. It
  was **not** compiled with the ESP32 toolchain here (the toolchain servers were not
  reachable). Mocked APIs that exist in Arduino-ESP32 2.x and 3.x: `analogReadMilliVolts`,
  `analogSetPinAttenuation`, `esp_timer_get_time`, `Serial.setTxBufferSize`, `Serial.printf`.
- The analog model uses the schematic's nominal gain. Real boards vary (resistor
  tolerance, frequency response). Section 6 of `docs/HARDWARE.md` shows how to calibrate.
- EEGMMIDB was recorded with a clinical amplifier (BCI2000 system). It validates the software path and
  the physiology checks, not the noise floor of an actual BioAmp board.
