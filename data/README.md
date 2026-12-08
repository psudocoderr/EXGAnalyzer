# data/

Recorded sessions live here, **locally only**. Everything in this folder except
this README is gitignored: recordings are personal/subject data, not source.

## Layout

| Path | Written by | Contents |
|------|------------|----------|
| `data/EEG_Dataset/<Subject>/<Date>/<Task>/` | v2/v3 recorders (`eegrecorder-*.py`, `bridge/`) | Raw CSV runs + metadata. These scripts use `./EEG_Dataset` relative to the working directory, so run them from `data/`. |
| `data/v7/`, `data/v7.5/` | v7/v7.5 `recorder.py` | `eeg_session_<YYYYMMDD_HHMMSS>.csv` |
| `data/v8/` | `recorder/recorder.py` | `<YYYYMMDD_HHMMSS>_<label>.csv` (+ `.png`/`.json` from `analyzer.py`) |
| `data/datasets/` | `tools/validate_dataset.py` | downloaded public EEG (EEGMMIDB EDF files) |
| `data/validation/` | `tools/validate_dataset.py` | validation report + figure |

Subfolders under a version (per subject, per test, per day) are free-form.

## CSV format (v8)

```
# exg v8 recorder csv
# exg v8 fs=500 os=4 mains=50 pin=35 atten_db=12 divider=0.500 gain=11000 clip_lo_mV=100 clip_hi_mV=2400 baud=230400
# label=eyes_closed start=2026-12-08T10:15:00 port=/dev/ttyUSB0
seq,host_s,pin_mV,live_uV
0,0.0012,1251.25,0.00
# stat seq=500 min_mV=1180.0 max_mV=1320.5 mean_mV=1250.9 clip=0 late=0 skipped=0
```

| Column | Meaning |
|---|---|
| `seq` | firmware sample counter. Gaps mean lost samples, which the analyzer re-inserts. |
| `host_s` | laptop arrival time (s). For reference only; the sample time is `seq / fs`. |
| `pin_mV` | calibrated ESP32 pin voltage (mean of 4 ADC reads). **This is what is analysed.** |
| `live_uV` | firmware's real-time filtered value (HP 0.5 / notch / LP 45 Hz), input-referred µV |

Input-referred µV = (`pin_mV` − median) / `divider` / `gain` × 1000.
`# stat` lines (once per second) carry the firmware's clipping and timing counters.

## CSV format (v7, v7.5)

```
elapsed_s,value
0.0,546.0
```

`elapsed_s` is seconds since the recording started, `value` is the raw 12-bit ADC reading (0-4095).
