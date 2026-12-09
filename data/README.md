# data/

Recorded sessions live here, **locally only**. Everything in this folder except
this README is gitignored: recordings are personal/subject data, not source.

## Layout

| Path | Written by | Contents |
|------|------------|----------|
| `data/EEG_Dataset/<Subject>/<Date>/<Task>/` | v2/v3 recorders (`eegrecorder-*.py`, `bridge/`) | Raw CSV runs + metadata. These scripts use `./EEG_Dataset` relative to the working directory, so run them from `data/`. |
| `data/v7/`, `data/v7.5/` | v7/v7.5 `recorder.py` | `eeg_session_<YYYYMMDD_HHMMSS>.csv` |
| `data/` | `recorder/recorder.py` (this branch) | `<YYYYMMDD_HHMMSS>_<label>.csv` (+ `.png` from `analyzer.py`) |
| `data/datasets/` | `baseline/make_baseline.py` | downloaded public EEG (EEGMMIDB EDF files) |

Subfolders under a version (per subject, per test, per day) are free-form.

## CSV format (simple-baseline branch)

```
# fs=500 label=eyes_closed start=2026-12-09T10:15:00
pin_mV
1251.3
```

One ESP32 pin voltage (mV) per sample; sample time = index / fs.
Input-referred µV = (pin_mV − median) / 0.5 (divider) / gain × 1000.

## CSV format (v7, v7.5)

```
elapsed_s,value
0.0,546.0
```

`elapsed_s` is seconds since the recording started, `value` is the raw 12-bit ADC reading (0-4095).
