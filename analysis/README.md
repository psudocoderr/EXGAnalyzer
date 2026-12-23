# Analysis

Three ways to look at a recording, from quickest to most detailed.

| Script | Shows | Best for |
|---|---|---|
| [`simple_analyser.py`](simple_analyser.py) | Raw values and FFT | A quick check |
| [`analyzer.py`](analyzer.py) | Filtered signal, power spectrum, spectrogram | Everyday use, all channels |
| [`analyzer_v2.py`](analyzer_v2.py) | The above plus clipping, artifacts, mains and band powers | One channel in depth |

## Setup

```bash
pip install -r requirements.txt
pip install mne          # analyzer_v2.py only
```

Run the commands below from the top of the repo. Each script saves a PNG next to the recording and
opens it in a window.

## Simple analyser

```bash
python analysis/simple_analyser.py recording.csv
```

Prints every raw value, then the FFT in 1 Hz steps.

- **Filters:** 0.5 Hz high-pass (removes drift) and 48-52 Hz band-stop (removes mains). They apply to the FFT only.
- **Options:** `--channel 2`, `--fs 250`, `--no-plot`
- For an SD recording that was paused, pass `--fs 250`. Lines damaged by a power cut are skipped and counted.

![Simple analyser output](../images/example_simple_analyser.png)

## Analyser

```bash
python analysis/analyzer.py --csv recording.csv
```

- **Filters:** 0.5-45 Hz band-pass, plus a notch wherever mains hum is actually found.
- **Options:** `--output plot.png`, and `--fs` for files with a sample index instead of time
- Voltages use the `.cfg` file that `recorder.py --adc` saves with the recording. Without one, it assumes 12 bit and 3.3 V.

![Analyser output](../images/example_analyzer.png)

## Analyser v2

```bash
python analysis/analyzer_v2.py --file recording.csv --fs 250
python analysis/analyzer_v2.py --file recording.edf --channel Oz
```

Also saves a JSON summary with the band powers and every artifact it found.

- **Filters:** 1-40 Hz band-pass (`--l-freq`, `--h-freq`) and a 50 or 60 Hz notch, chosen automatically.
- **Options:** `--gain` for microvolts at the electrode, `--tmin` / `--tmax` for part of a recording, `--no-show`
- CSV files are always read as 12 bit and 3.3 V, so voltages are wrong for UNO R4 recordings.

![Analyser v2 output](../images/example_analyzer_v2.png)

## Comparing the two analysers

```bash
python analysis/baseline.py
```

Runs `analyzer.py` and `analyzer_v2.py` over the public datasets in `data/EEG_Dataset` and saves the plots and a
summary table there. The datasets are not in the repo. Needs `mne` and `pyarrow`.

## About the examples

All three plots show the same minute of eyes-closed EEG (electrode Oz), with the expected alpha peak near
10 Hz. The data is subject S001, run R02 of the public
[EEG Motor Movement/Imagery Dataset](https://physionet.org/content/eegmmidb/1.0.0/) on PhysioNet, not a
recording from this hardware.
