# analysis/

Offline analysers and live viewers. Recording is done by `recorder/recorder.py`.

| Script | Use it for |
|---|---|
| `simple_analyser.py` | A quick look: prints every raw value and the FFT, saves a two-panel PNG |
| `analyzer.py` (v1) | Filtered trace, power spectrum and spectrogram for every channel |
| `analyzer_v2.py` (v2) | One channel in depth: clipping, artifact windows, band powers, JSON summary. Also reads EDF |
| `Live_EEG_viewer.py` (v1) | Live trace and FFT from an ESP32 at 115200 baud |
| `Live_EEG_viewer_v2.py` (v2) | v1 plus a rolling spectrogram |
| `Live_EEG_viewer_v3.py` (v3) | v2 for the Arduino UNO R4 (5 V reference, `/dev/ttyACM0`) |
| `qc.py` | PASS/FAIL scores against [docs/TESTING.md](../docs/TESTING.md) |
| `eog_app.py` | Live eye-movement and blink detection with per-person training |
| `baseline.py` | Runs v1 and v2 over the public datasets in `data/EEG_Dataset` |
| `test_filter.py`, `test_simple_analyser.py` | Filter checks; each prints `ok` |

`qc.py`, `eog_app.py` and `test_filter.py` import `analyzer.py`, so keep them in this folder.

## Simple analyser

```bash
python analysis/simple_analyser.py data/v7.5/session.csv
python analysis/simple_analyser.py data/v7.5/session.csv --channel 2 --no-plot
python analysis/simple_analyser.py R0001/data.csv --fs 250    # SD recording that was paused
```

It applies a 0.5 Hz high-pass, which removes DC and electrode drift, and a 48-52 Hz band-stop,
which removes mains. The printed raw values are unfiltered. Unreadable lines, which a power cut
can leave in an SD recording, are skipped and counted.

## The other analysers

```bash
python analysis/analyzer.py --csv data/v7.5/session.csv
python analysis/analyzer_v2.py --file data/v7.5/session.csv --fs 250
python analysis/qc.py data/v8/T0a/*.csv
```

- `analyzer.py` and `qc.py` read the ADC scale from the `.cfg` file next to the CSV. Without one
  they assume 12 bit and 3.3 V.
- `analyzer_v2.py` always assumes 12 bit and 3.3 V for CSV files, so its voltages are wrong for UNO R4 data.
- Neither `analyzer.py` nor `qc.py` can load a CSV with corrupted lines.
- The viewers have the serial port and scaling as constants at the top of the file.
- The viewers read one value per line, so they do not work with v8 or v9 output.
- `Live_EEG_viewer_v3.py` still assumes 12 bit. The R4 sketch now sends 14 bit, so set `ADC_MAX = 16383.0`
  there or its voltages read about 4 times too high.

## Dependencies

`requirements.txt` covers everything except `mne` (`analyzer_v2.py`, `baseline.py`),
`pyarrow` (`baseline.py`) and `PyQt5` (`eog_app.py`).
