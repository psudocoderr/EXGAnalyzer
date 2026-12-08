#!/usr/bin/env python3
"""
validate_dataset.py -- validate the analysis pipeline on a public EEG dataset.

Dataset: EEG Motor Movement/Imagery Dataset (EEGMMIDB, Schalk et al. 2004,
PhysioNet; also mirrored on Kaggle and on OpenNeuro as ds004362), 64-ch,
160 Hz, uV. Runs R01 = 1 min eyes-open baseline, R02 = 1 min eyes-closed baseline.

Checks
  A. Physiology (Berger effect): relative alpha power at O1/Oz/O2 must be higher
     with eyes closed than eyes open in the large majority of subjects.
  B. Hardware chain: the real O1 signal is pushed through the BioAmp model
     (gain 11000, VCC/2 idle, rails) with 20 uV of 50 Hz hum + harmonics, the 10k/10k
     divider, ESP32 ADC noise/quantisation and the compiled v8 firmware. Band
     powers measured from the "recorded" CSV must match those from the original
     file (tolerance: 3 percentage points per band), and hum must be removed.

Usage
    python tools/validate_dataset.py                    # subjects 1-10
    python tools/validate_dataset.py --subjects 1-20 --report docs/validation
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "recorder"), str(ROOT / "tools")]
import bioamp_sim as sim  # noqa: E402
import exg_dsp as dsp  # noqa: E402

SOURCES = [
    "https://physionet.org/files/eegmmidb/1.0.0/S{s:03d}/S{s:03d}R{r:02d}.edf",
    "https://s3.amazonaws.com/openneuro.org/ds004362/sourcedata/rawdata/S{s:03d}/S{s:03d}R{r:02d}.edf",
]
CHANNELS = ["O1", "Oz", "O2"]
EDF_MAINS = 60.0          # recorded in the USA
SIM_SECONDS = 30.0
BAND_TOL_PP = 3.0
HUM_REJECT = 31.6         # >= 30 dB mains rejection required
GAIN = 11000.0


def fetch(subject: int, run: int, cache: Path) -> Path:
    dst = cache / f"S{subject:03d}R{run:02d}.edf"
    if dst.exists() and dst.stat().st_size > 100_000:
        return dst
    cache.mkdir(parents=True, exist_ok=True)
    err = None
    for tpl in SOURCES:
        url = tpl.format(s=subject, r=run)
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
            if data[:1] != b"0" or len(data) < 100_000:
                raise ValueError("not an EDF file")
            dst.write_bytes(data)
            return dst
        except Exception as e:  # noqa: BLE001
            err = e
    raise RuntimeError(f"could not download S{subject:03d}R{run:02d}: {err}")


def rel_bands(x: np.ndarray, fs: float, mains: float) -> dict[str, float]:
    y = dsp.preprocess(x, fs, mains)
    ep = dsp.good_epochs(y, fs, 2.0)
    f, p = dsp.psd_welch(y, fs, 2.0, ep if len(ep) else None)
    return {k: v["rel_pct"] for k, v in dsp.band_powers(f, p).items()}


def through_hardware(x: np.ndarray, fs: float, exe: Path, tmp: Path, tag: str) -> dsp.Recording:
    n = int(SIM_SECONDS * fs)
    wave = sim.pill_output_wave(x[:n], fs, gain=GAIN, hum_uv=20.0, mains_hz=50.0,
                                seed=sum(map(ord, tag)) % 1000)
    csv = sim.run_firmware(wave, SIM_SECONDS + 1.0, tmp / f"{tag}.csv", exe=exe)
    rec = dsp.load_csv(csv, gain=GAIN)
    k = sim.firmware_lead_in_samples(rec.fs)          # drop the pre-signal lead-in
    rec.uv, rec.clipped, rec.pin_mv = rec.uv[k:], rec.clipped[k:], rec.pin_mv[k:]
    return rec


def main() -> None:
    global GAIN
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--subjects", default="1-10", help="e.g. 1-10 or 1,4,7")
    ap.add_argument("--cache", type=Path, default=ROOT / "data" / "datasets" / "eegmmidb")
    ap.add_argument("--report", type=Path, default=ROOT / "data" / "validation")
    ap.add_argument("--gain", type=float, default=GAIN,
                    help="Pill gain to simulate (default 11000; see docs/HARDWARE.md)")
    a = ap.parse_args()
    GAIN = a.gain
    if "-" in a.subjects:
        lo, hi = map(int, a.subjects.split("-"))
        subjects = list(range(lo, hi + 1))
    else:
        subjects = [int(s) for s in a.subjects.split(",")]
    a.report.mkdir(parents=True, exist_ok=True)
    tmp = a.report / "_sim"
    tmp.mkdir(exist_ok=True)
    exe = sim.build_firmware_sim(tmp)

    rows = []
    for s in subjects:
        eo_p, ec_p = fetch(s, 1, a.cache), fetch(s, 2, a.cache)
        row = {"subject": s}
        for ch in CHANNELS:
            eo, ec = dsp.load_edf(eo_p, ch), dsp.load_edf(ec_p, ch)
            row[f"{ch}_alpha_eo"] = rel_bands(eo.uv, eo.fs, EDF_MAINS)["alpha"]
            row[f"{ch}_alpha_ec"] = rel_bands(ec.uv, ec.fs, EDF_MAINS)["alpha"]
        # hardware chain on O1, both conditions
        diffs = []
        for cond, path in (("eo", eo_p), ("ec", ec_p)):
            orig = dsp.load_edf(path, "O1")
            n = int(SIM_SECONDS * orig.fs)
            ref = rel_bands(orig.uv[:n], orig.fs, EDF_MAINS)
            rec = through_hardware(orig.uv, orig.fs, exe, tmp, f"S{s:03d}_{cond}")
            got = rel_bands(rec.uv, rec.fs, 50.0)
            diffs.append(max(abs(ref[b] - got[b]) for b in ref))
            q = dsp.quality_report(rec, 50.0)
            row[f"hw_{cond}_alpha_ref"] = ref["alpha"]
            row[f"hw_{cond}_alpha_rec"] = got["alpha"]
            row[f"hw_{cond}_hum_in_uv"] = q["mains_hum_uv_rms"]
            row[f"hw_{cond}_hum_out_uv"] = q["hum_residual_uv_rms"]
            row[f"hw_{cond}_clipped_pct"] = q["clipped_pct"]
        row["hw_max_band_err_pp"] = max(diffs)
        rows.append(row)
        print(f"S{s:03d}  alpha% O1 EO {row['O1_alpha_eo']:5.1f} -> EC {row['O1_alpha_ec']:5.1f} | "
              f"Oz {row['Oz_alpha_eo']:5.1f} -> {row['Oz_alpha_ec']:5.1f} | "
              f"O2 {row['O2_alpha_eo']:5.1f} -> {row['O2_alpha_ec']:5.1f} | "
              f"hw err {row['hw_max_band_err_pp']:.2f} pp, hum {row['hw_ec_hum_in_uv']:.1f}"
              f"->{row['hw_ec_hum_out_uv']:.3f} uV, clip {row['hw_ec_clipped_pct']:.2f}%")

    # ---- verdicts
    n = len(rows)
    berger = {ch: sum(r[f"{ch}_alpha_ec"] > r[f"{ch}_alpha_eo"] for r in rows) for ch in CHANNELS}
    any_occ = sum(any(r[f"{ch}_alpha_ec"] > r[f"{ch}_alpha_eo"] for ch in CHANNELS) for r in rows)
    hw_ok = sum(r["hw_max_band_err_pp"] <= BAND_TOL_PP for r in rows)
    hum_ok = all(r[f"hw_{c}_hum_out_uv"] < r[f"hw_{c}_hum_in_uv"] / HUM_REJECT for r in rows
                 for c in ("eo", "ec"))
    med_eo = float(np.median([r["O1_alpha_eo"] for r in rows]))
    med_ec = float(np.median([r["O1_alpha_ec"] for r in rows]))
    summary = {
        "dataset": "EEGMMIDB (PhysioNet / OpenNeuro ds004362), runs R01 eyes-open, R02 eyes-closed",
        "subjects": subjects,
        "berger_effect_subjects_per_channel": berger,
        "berger_effect_any_occipital": any_occ,
        "median_O1_alpha_pct_eyes_open": med_eo,
        "median_O1_alpha_pct_eyes_closed": med_ec,
        "hardware_chain_within_tol": hw_ok,
        "hardware_chain_tol_pp": BAND_TOL_PP,
        "hardware_chain_max_err_pp": max(r["hw_max_band_err_pp"] for r in rows),
        "hum_rejection_ge_30dB_everywhere": hum_ok,
        "simulated_gain": GAIN,
        "median_clipped_pct_eyes_closed": float(np.median([r["hw_ec_clipped_pct"] for r in rows])),
        "max_clipped_pct": max(r[f"hw_{c}_clipped_pct"] for r in rows for c in ("eo", "ec")),
        "rows": rows,
    }
    passed = (berger["O1"] >= 0.8 * n or any_occ >= 0.8 * n) and hw_ok == n and hum_ok
    summary["PASS"] = bool(passed)
    dsp.save_json(summary, a.report / "validation_eegmmidb.json")

    print(f"\nBerger effect (alpha EC > EO): O1 {berger['O1']}/{n}, Oz {berger['Oz']}/{n}, "
          f"O2 {berger['O2']}/{n}; any occipital {any_occ}/{n}")
    print(f"median O1 alpha: eyes open {med_eo:.1f}% -> eyes closed {med_ec:.1f}%")
    print(f"hardware chain: {hw_ok}/{n} subjects within {BAND_TOL_PP} pp on every band "
          f"(worst {summary['hardware_chain_max_err_pp']:.2f} pp); hum rejection >= 30 dB: {hum_ok}")
    print(f"clipping at gain {GAIN:.0f}: max {summary['max_clipped_pct']:.2f}% of samples")
    print("RESULT:", "PASS" if passed else "FAIL")
    plot(rows, a.report / "validation_eegmmidb.png")
    sys.exit(0 if passed else 1)


def plot(rows: list[dict], out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    c_eo, c_ec, ink, ink2 = "#257de0", "#f47230", "#191919", "#666666"
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6), gridspec_kw={"width_ratios": [1.6, 1]})
    x = np.arange(len(rows))
    w = 0.38
    ax = axes[0]
    ax.bar(x - w / 2 - 0.01, [r["O1_alpha_eo"] for r in rows], w, color=c_eo, label="eyes open (R01)")
    ax.bar(x + w / 2 + 0.01, [r["O1_alpha_ec"] for r in rows], w, color=c_ec, label="eyes closed (R02)")
    ax.set_xticks(x, [f"S{r['subject']:03d}" for r in rows], fontsize=8)
    ax.set_ylabel("O1 relative alpha power (%)", color=ink2)
    ax.set_title("A. Berger effect on EEGMMIDB (original files)", loc="left", color=ink, fontsize=11)
    ax.legend(frameon=False, fontsize=9)
    ax2 = axes[1]
    ref = [r[f"hw_{c}_alpha_ref"] for r in rows for c in ("eo", "ec")]
    got = [r[f"hw_{c}_alpha_rec"] for r in rows for c in ("eo", "ec")]
    lim = [0, max(ref + got) * 1.08]
    ax2.plot(lim, lim, color="#bdbdbd", linewidth=1, zorder=0)
    ax2.scatter(ref, got, s=40, color=c_eo, edgecolor="white", linewidth=1.5)
    ax2.set_xlim(lim)
    ax2.set_ylim(lim)
    ax2.set_xlabel("alpha % from original EDF", color=ink2)
    ax2.set_ylabel("alpha % after BioAmp + ESP32 + firmware model", color=ink2)
    ax2.set_title("B. Hardware chain (+20 µV mains hum) preserves band power",
                  loc="left", color=ink, fontsize=11)
    for axx in axes:
        axx.grid(True, color="#e6e6e6", linewidth=0.6)
        axx.set_axisbelow(True)
        for s in ("top", "right"):
            axx.spines[s].set_visible(False)
        axx.tick_params(colors=ink2, labelsize=8)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    print(f"saved {out}")


if __name__ == "__main__":
    main()
