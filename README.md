# EXGAnalyzer

Low-cost biopotential (EEG / ECG / EMG / EOG) acquisition and analysis using the
[Upside Down Labs BioAmp EXG Pill](https://github.com/upsidedownlabs/BioAmp-EXG-Pill).
Firmware samples the analog front end and streams it over USB serial. Python tools
record and analyse the signal (filtering, FFT, spectrograms).

> **Experimental.** Research/educational project, not a medical device.

## Branch `simple-baseline`

The smallest working pipeline, with a reference baseline from a public EEG dataset:

| Step | File | What it does |
|---|---|---|
| 1. Read | `firmware/exg_reader/exg_reader.ino` (ESP32, ~50 lines) | Reads the BioAmp EXG Pill on GPIO35 and prints one value per line (pin millivolts) at exactly 10 × mains (500 Hz). Clipping is prevented by the wiring and gain, below. |
| 2. Record | `recorder/recorder.py` | Saves the serial stream to CSV. Prints the ADC range once per second and warns on clipping or a wrong idle level. |
| 3. Analyse | `recorder/analyzer.py` | Basic filtering (mains notch + harmonics, 0.5–45 Hz band-pass). Plots raw, filtered, FFT and band powers, and compares the band powers with the baseline. |
| Baseline | `baseline/make_baseline.py` → `baseline/eegmmidb_baseline.json` | Eyes-open / eyes-closed band-power percentiles from 109 subjects of the public EEGMMIDB dataset, computed with the same filtering code. |
| Tests | `tests/test_simple.py` | 10 tests. Includes the sketch compiled on a PC and fed real dataset EEG, and the recorder run over a virtual serial port. |
| Hardware | `docs/HARDWARE.md` | **Read before wiring**: 5 V supply, divider, gain, mains-hum checklist. |

The full-featured version (sequence numbers, status lines, live filter, wider
validation) is on branch `ccr-8a830f38-hliom6` (v8).

## Wiring that prevents clipping

```
Pill VCC → ESP32 5V        (not 3V3: the Pill's op-amps need ≥ 4.5 V)
Pill GND → ESP32 GND
Pill OUT → 10 kΩ → GPIO35 → 10 kΩ → GND
```

- The Pill idles at 2.5 V and swings 0–5 V. The divider maps that to 0–2.5 V, which
  fits the ESP32 ADC's 11 dB range, so the ADC never clips before the amplifier does.
  The idle reading should be about **1250 mV**.
- At the stock gain (≈ 11 000) the Pill only accepts **±210 µV**. Strong eyes-closed alpha
  and every blink or movement exceed that. **Solder R3 = 470 kΩ (the "BPFC_R" pad)**:
  gain ≈ 3 500, range ±650 µV. Then run the analyzer with `--gain 3500`.
- Laptop **on battery**, charger and HDMI unplugged. This keeps mains hum down, and it is
  the safety rule.

## Quick start

```bash
pip install -r requirements.txt
# flash firmware/exg_reader/exg_reader.ino (set MAINS_HZ to 50 or 60), board "ESP32 Dev Module"
python recorder/recorder.py --port /dev/ttyUSB0 --duration 60 --label eyes_open     # Windows: --port COM5
python recorder/recorder.py --port /dev/ttyUSB0 --duration 60 --label eyes_closed
python recorder/analyzer.py data/<time>_eyes_closed.csv --gain 3500                 # --mains 60 in the Americas
```

The analyzer prints, for example:

```
band     abs uV^2   rel %   baseline rel %: eyes open median [p10-p90] | eyes closed median [p10-p90]
alpha      156.44    18.8    17.0 [10.0-31.4]          |  46.9 [18.9-76.2]
alpha 18.8% is closer to the dataset's eyes open median (17.0% open / 46.9% closed, n=109 subjects)
```

## Baseline (public dataset)

EEG Motor Movement/Imagery Dataset (EEGMMIDB, Schalk et al. 2004; PhysioNet, ODC-By;
mirrored on Kaggle and OpenNeuro ds004362). Runs R01 (eyes open) and R02 (eyes closed),
channels O1/O2, 109 subjects.

| band | eyes open, median [p10–p90] % | eyes closed, median [p10–p90] % |
|---|---|---|
| delta | 36.7 [20.2–54.7] | 17.2 [6.5–39.0] |
| theta | 15.7 [9.9–21.2] | 10.2 [4.6–17.7] |
| alpha | 17.0 [10.0–31.4] | **46.9** [18.9–76.2] |
| beta | 22.3 [12.1–33.3] | 16.6 [8.6–31.2] |
| gamma | 3.3 [1.8–8.9] | 1.9 [0.7–6.4] |

- Alpha rises with eyes closed in **106/109** subjects.
- A fixed alpha threshold tells eyes open from eyes closed **80.7 %** of the time
  (each subject left out of the threshold that tests them).

![baseline](baseline/eegmmidb_baseline.png)

Rebuild it with `python baseline/make_baseline.py`. It downloads about 280 MB into `data/datasets/`.
Compare like with like: put IN+ at O1 or O2 and REF/IN− at the earlobe or mastoid.
Compare relative (%) powers, because absolute µV depends on electrodes and montage.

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
