# Hardware guide: BioAmp EXG Pill + ESP32, hum-free and clip-free

This is the practical companion to `firmware/BioSignal-Recorder-v8`. Numbers come
from the BioAmp EXG Pill **v1.0b schematic** (Upside Down Labs, KiCad, 2021-08-06)
and from the simulations in `tools/` and `tests/`.

## 1. The signal chain in numbers

```
electrodes ─► INA (2-op-amp, TL074H) ─► band-pass stage (TL074H) ─► OUT ─► 10k/10k ─► ESP32 GPIO35
              G1 = 1 + R5/R9 + 2·R5/RG     G2 = R11/R12                        ÷2
                 = 1 + 10k/1k  (RG open)      = 1M/1k
                 = 11                         = 1000          total ≈ 11 000
```

| Item | Value | Consequence |
|---|---|---|
| Amplifier supply | TL074H needs **≥ 4.5 V** | Power the Pill from **5 V** (ESP32 `5V`/`VIN`), not `3V3`. At 3.3 V the op-amps are out of spec and the output idles at the wrong level and clips early. The firmware warns (`# warn idle_mV=...`) when the idle level is off. |
| Output idle level | VCC/2 = 2.5 V (`ampRef` = R13/R15 10k/10k divider) | Through the 10k/10k divider: **1250 mV at the pin**. |
| Output swing | ≈ 0…5 V | ESP32 pins are **not 5 V tolerant** → the divider is mandatory. |
| ESP32 ADC span | attenuation 11 dB (IDF: 12 dB), usable ≈ 0.1…2.45 V | Matches the 0…2.5 V the divider delivers. The firmware calls this clipping below 100 mV and above 2400 mV. |
| Input range at default gain | ±2.3 V / 11 000 ≈ **±210 µV** | Enough for occipital EEG (alpha is 10–100 µV) but **blinks, jaw clenches, cable movement and electrode pops exceed it → clipping**. |
| ADC resolution (input-referred) | 1 mV/LSB ÷ 0.5 ÷ 11 000 ≈ 0.18 µV | Not a limitation. ESP32 ADC noise (≈2 mV rms, halved by 4× oversampling) is ≈0.2 µV rms input-referred. |

> About the filter corners: the schematic labels (C6 = 47 µF with R12 = 1 k, C3 = 47 nF
> across R11 = 1 M) would put **both** corners near 3.4 Hz. That can't be the assembled
> part's real response, because the board records EMG. So this repo does not rely on
> hardware corner frequencies. All band limiting is done in software. If you need
> calibrated delta-band amplitudes, measure the board's response with a known input
> (section 6).

## 2. Wiring (3-electrode mode)

| Pill | ESP32 |
|---|---|
| VCC | 5V / VIN |
| GND | GND |
| OUT | 10 kΩ → **GPIO35** → 10 kΩ → GND (optional 100 nF GPIO35→GND) |

Electrodes for an eyes-open / eyes-closed alpha test: **IN+ = O1 or O2** (back of the
head, 2–3 cm above the inion and 2–3 cm off-centre), **IN− = the other occipital site,
or Fz**, **REF (DRL) = mastoid or earlobe** (bony and electrically quiet). Use gel
Ag/AgCl electrodes and clean the skin with alcohol.

Keep GPIO35 (ADC1). ADC2 pins are unusable when WiFi is on. Keep WiFi and BT off,
which is the sketch's default since it never starts the radio.

## 3. Gain tuning (the "PGA" knobs)

The Pill has **no programmable-gain amplifier**. Its gain is set by parts on the board, and
the only programmable gain in the chain is the ESP32 ADC attenuation. Your options:

| Knob | Effect | Use it? |
|---|---|---|
| **R3 / "BPFC_R"** (0603 on the back, in parallel with R11 = 1 M) | Lowers stage-2 gain: G2 = (1 M ∥ R3)/1 k | **Yes. This is the right way to stop clipping.** |
| R1 / "RG" (INA gain resistor; the datasheet text calls it R6) | Raises the INA gain only: G1 = 11 + 20 k/RG | **No** for EEG. The INA is DC-coupled, so electrode DC offsets (tens of mV) get multiplied too and saturate the first stage. |
| C8 / "BPFC_C" (in parallel with R11) | Adds low-pass filtering in stage 2 | Optional, not needed (the software filters). |
| ESP32 attenuation (`analogSetPinAttenuation`) | Changes the ADC input span | Leave it at 11 dB. That span matches the 10k/10k divider. Don't use 0/2.5/6 dB: the 0–2.5 V signal would clip. |
| Divider ratio | Maps Pill OUT to the ADC span | 0.5 (10k/10k). If you change it, change `DIVIDER` in the sketch. The recorder reads it from the header. |

Stage-2 options (ADC noise assumes ≈1 mV rms at the pin after oversampling):

| R3 (BPFC_R) | Total gain | Input range before clipping | ADC noise, input-referred | When |
|---|---|---|---|---|
| none (default) | 11 000 | ±210 µV | ≈0.18 µV | quiet occipital EEG, subject still |
| 1 MΩ | 5 500 | ±420 µV | ≈0.36 µV | EEG with occasional artifacts |
| **470 kΩ** | **≈3 500** | **±650 µV** | **≈0.57 µV** | **recommended for EEG**: blinks/movement no longer clip |
| 220 kΩ | ≈2 000 | ±1.15 mV | ≈1 µV | EOG, ECG near the heart |

After changing the gain, set `GAIN` in the sketch to match (or pass `--gain` to
`analyzer.py`), otherwise µV values are scaled wrong. Relative band powers don't
depend on the gain.

**Evidence** (`tools/validate_dataset.py`, real EEG from 20 subjects pushed through
the chain model, the compiled firmware and 20 µV of mains hum):

| Gain | Max clipped samples | Worst band-power error vs original |
|---|---|---|
| 11 000 | 3.2 % | 2.0 percentage points |
| 3 500 | **0.0 %** | 1.9 percentage points |

## 4. Mains hum checklist (laptop)

The DRL circuit and the 3-electrode mode do most of the work. Hum comes in through
the laptop's connection to mains and through unequal electrode impedances.

1. **Unplug the laptop charger.** Run on battery. This is also the safety rule.
2. Unplug HDMI/DisplayPort monitors, Ethernet, docks and powered USB hubs. Each one
   connects the laptop's ground to mains earth.
3. Use **3-electrode mode** (default). Never bridge JP1 for EEG.
4. Put REF on a bony spot (mastoid/earlobe). Make sure all three electrodes are gelled and pressed on.
   A dry or loose electrode is the most common cause of large hum.
5. Twist the IN+/IN− leads together and keep them short. Route them away from the
   laptop power brick and from mains cables.
6. Don't touch the laptop or the ESP32 during a recording. Sit ≥ 1 m from mains cables.
7. Check with `python recorder/recorder.py --check`. It prints `hum=… uV` every 2 s.
   Below 2 µV rms is good. 2–10 µV is fine, because the software notch removes it (the
   tests show > 30 dB rejection). Above 10 µV, go back to step 1.

Software defences (already in place):
- **fs is exactly 10 × mains** (500 Hz for 50 Hz, 600 Hz for 60 Hz). Every mains harmonic
  then aliases onto a multiple of the mains frequency, where the notch removes it, and
  never into the EEG bands. The v7.5 loop actually ran near 230 Hz instead of 250, which put the
  250 Hz harmonic at ≈ 20 Hz. That is the likely cause of the "21 Hz oscillation with
  the input shorted" noted in v7.5.
- 4× oversampling + averaging before decimation.
- Zero-phase notch at mains and every harmonic below Nyquist (≈2 Hz wide), then a
  0.5–45 Hz band-pass in `analyzer.py`.
- Set `MAINS_HZ` in the sketch for your country (50 Hz: Europe, India, most of Asia/Africa;
  60 Hz: the Americas, parts of Japan).

## 5. Clipping: what it looks like and what to do

The recorder prints `clip=x%` live. The analyzer marks clipped samples in red on the
raw plot and **excludes clipped epochs** from the spectrum and band powers.

| Symptom | Cause | Fix |
|---|---|---|
| Idle level ≠ ~1250 mV (`# warn idle_mV`) | Pill on 3.3 V, or wrong divider | 5 V supply, 10k/10k |
| Clipping for a few seconds after electrodes go on | the 47 µF coupling cap is settling | wait 10–20 s before starting |
| Clipping on every blink / movement | 11 000 gain is too high for artifacts | R3 = 470 k (section 3) |
| Continuous clipping | an electrode is off, or IN+/IN− are swapped with REF | re-seat electrodes, check the cable |

## 6. Optional: calibrating the gain

Feed a known signal and compare. For example, generate a 10 Hz, 1 V peak-to-peak sine (a signal
generator or a second MCU's DAC), divide it 10 000:1 (100 kΩ + 10 Ω) into IN+/IN−,
with REF tied to IN−. The input is then 100 µV p-p. Record it and read the 10 Hz
peak in the analyzer's FFT plot: measured/expected = gain correction. Pass the
corrected gain with `--gain` or set `GAIN` in the sketch.
