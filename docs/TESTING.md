# Testing roadmap

Goal: find where the signal chain falls short -- timing, noise floor, mains hum,
electrode contact, physiology -- one layer at a time. **Don't start a stage until
the one before it passes**: a task recording (reading, arithmetic) means nothing
while the hardware is still 90% hum.

Every recording is scored with:

```bash
python tests/analysis/qc.py data/v8/<test-id>/*.csv            # timing, clipping, hum, rms, channel corr
python tests/analysis/qc.py data/v8/T3a/*.csv --blocks 30      # + alpha eyes-closed/open ratio
```

## Rules for every recording

- Firmware: `BioSignal-Recorder-v8` (fixed 250 Hz). Record which version in the log.
- Laptop **on battery, charger unplugged**. Nothing else plugged into the laptop.
- Change **one variable per test**. Two changes at once = no idea which one helped.
- Sit still, head supported. Wait 30 s after attaching electrodes before recording.
- Save to `data/v8/<test-id>/` and add a line to `data/v8/log.csv`:

```
test_id,file,date,firmware,subject,ch1_site,ch2_site,ref_site,power,wiring,condition,qc_result,notes
T2a,eeg_session_20261002_101500.csv,2026-10-02,v8,S1,O1,Fp1,left mastoid,battery,twisted,eyes open,hum 22% PASS,
```

## Pass criteria (from `qc.py`)

| Metric | Pass | What a fail points at |
|---|---|---|
| fs | 250 ± 0.5 Hz | firmware timing / serial too slow |
| max gap | ≤ 20 ms | USB/serial stalls, recorder dropping lines |
| rail (0 or 4095) | 0% | DC offset, electrode off, gain too high |
| hum (raw) | ≤ 30% | contact impedance, reference, wiring, mains-powered gear |
| channel corr | ≤ 0.5 | shared/floating reference, cross-talk |
| alpha closed/open | ≥ 1.5 (O1) | placement, or not recording EEG at all |

These are starting points. Tighten them once T0 gives you a real noise floor.

---

## Stage T0: Bench (no person)

Verifies the electronics and firmware alone.

| Test | Setup | Record | Pass |
|---|---|---|---|
| T0a timing | Flash v8, inputs shorted together (IN+, IN−, REF tied) | 2 min | fs 250 ± 0.5, max gap ≤ 20 ms |
| T0b noise floor | Same, laptop on battery | 2 min | rail 0%. Note the **rms counts**: this is the floor every later test is compared to |
| T0c floor + charger | Same, charger plugged in | 2 min | Compare hum/rms with T0b: how much the charger alone adds |
| T0d cable pickup | Inputs shorted at the **electrode end** of the cables | 2 min | hum within a few % of T0b. If much higher: cables pick up mains → shorten, twist, shield |

**Shortfall check:** if T0a fails, nothing downstream can be trusted. If T0b hum is
already high, the problem is the board/power/USB, not electrodes.

## Stage T1: Electrode contact (person, eyes open, resting)

One recording per variation, 2 min each, everything else identical to T1a.

| Test | Variable | Expect |
|---|---|---|
| T1a baseline | Current setup as-is | Reference point for T1b-T1f |
| T1b skin prep | Alcohol wipe + fresh gel electrodes | hum drops |
| T1c reference site | REF on mastoid (bone behind ear) instead of earlobe | hum and channel corr drop |
| T1d shared reference | Both Pills' REF on the **same** spot, grounds tied | channel corr ≤ 0.5 |
| T1e wiring | Each channel's leads twisted, short, away from charger/power strips | hum drops |
| T1f hair | O1: hair parted down to scalp under the electrode | ch1 hum drops |

Keep whatever improved things and carry it forward. **Pass:** hum ≤ 30%, rail 0%,
corr ≤ 0.5, rms clearly above the T0b floor (≥ 3×).

## Stage T2: Artifact recognition

Proves the chain responds to known, large signals. Note the second each one starts.

| Test | Protocol (2 min) | Expect |
|---|---|---|
| T2a blinks | 10 deliberate blinks, 5 s apart | Large spikes on Fp1, much smaller on O1 |
| T2b eye movement | Look left/right 10× | Slow square-ish steps on Fp1 |
| T2c jaw clench | Clench 3 s, relax 7 s, ×10 | Broadband 20-45 Hz bursts on both channels |
| T2d still | 2 min completely still | Lowest rms of T2: this is your "clean" baseline |

**Shortfall check:** no blink spikes on Fp1 = Fp1 isn't connected to the forehead.
Clench bursts that dominate everything = expect EMG contamination in every task recording.

## Stage T3: Physiological validation (the real EEG test)

| Test | Protocol | Pass |
|---|---|---|
| T3a alpha reactivity | 4 min: eyes **open** 30 s / **closed** 30 s, alternating, start open. `--blocks 30` | O1 alpha closed/open ≥ 1.5, peak 8-12 Hz |
| T3b repeat | T3a again after removing and re-attaching all electrodes | Ratio within ±30% of T3a |
| T3c long rest | 10 min eyes closed | hum stays ≤ 30% for the whole run (electrodes drying out?) |

Alpha that rises with eyes closed at O1 and barely changes at Fp1 is the clearest
evidence that the system records EEG and not noise.

## Stage T4: Repeatability

T3a on **3 separate days** (and a second person if possible). Pass: alpha ratio ≥ 1.5
every time, ratio varies < 30% between days. This is what separates "worked once"
from "works".

## Stage T5: Tasks

Only once T0-T4 pass: eyes-open rest, reading, mental arithmetic (3 min each, same
session, same electrodes). Compare band power between tasks. Earlier task recordings
(`images/`) were dominated by fixed interference lines, so redo them here.

---

## Known shortfalls going in

- No anti-alias filter before the ESP32 ADC: harmonics fold into the EEG band unless
  fs is an exact multiple of 50 Hz. Keep v8 at 250 Hz.
- ESP32 ADC is noisy and non-linear near 0 V and 3.3 V. Keep the signal mid-range (≈1800 counts).
- Recorder timestamps are PC arrival times, so per-sample jitter is USB jitter. fs over the
  whole run is still accurate.
- `analyzer.py` only plots the first channel; use `qc.py` for multi-channel scoring.
