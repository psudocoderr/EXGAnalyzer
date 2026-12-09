#!/usr/bin/env python3
"""
make_baseline.py -- build the eyes-open / eyes-closed band-power baseline from a
public EEG dataset, using exactly the same filtering as recorder/analyzer.py.

Dataset: EEG Motor Movement/Imagery Dataset (EEGMMIDB), Schalk et al. 2004,
PhysioNet (ODC-By 1.0); the same files are mirrored on Kaggle and on OpenNeuro
(ds004362). 109 subjects, 160 Hz, microvolts.
Runs used: R01 = 1 min resting, eyes open; R02 = 1 min resting, eyes closed.
Channels used: O1 and O2 (occipital -- where a single BioAmp channel sees alpha best).

Output (committed): baseline/eegmmidb_baseline.json, baseline/eegmmidb_baseline.png

    python baseline/make_baseline.py                 # all 109 subjects
    python baseline/make_baseline.py --subjects 20   # first 20
"""

import argparse
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "recorder"))
import analyzer  # noqa: E402  (same filters / band powers as for your recordings)

URLS = [
    "https://physionet.org/files/eegmmidb/1.0.0/S{s:03d}/S{s:03d}R{r:02d}.edf",
    "https://s3.amazonaws.com/openneuro.org/ds004362/sourcedata/rawdata/S{s:03d}/S{s:03d}R{r:02d}.edf",
]
CHANNELS = ["O1", "O2"]
MAINS = 60.0                      # dataset recorded in the USA


def fetch(s, r, cache):
    dst = cache / f"S{s:03d}R{r:02d}.edf"
    if dst.exists() and dst.stat().st_size > 100_000:
        return dst
    cache.mkdir(parents=True, exist_ok=True)
    for u in URLS:
        try:
            data = urllib.request.urlopen(u.format(s=s, r=r), timeout=60).read()
            if data[:1] == b"0" and len(data) > 100_000:
                dst.write_bytes(data)
                return dst
        except Exception:  # noqa: BLE001 -- try the next mirror
            pass
    return None


def rel_powers(path, ch):
    uv, fs, clipped = analyzer.load_edf(path, ch)
    filt = analyzer.filter_eeg(uv, fs, MAINS, clipped)
    bp = analyzer.band_powers(filt, fs, clipped)[0]
    return {b: v[1] for b, v in bp.items()}


def stats(values):
    v = np.asarray(values)
    return {"p10": float(np.percentile(v, 10)), "p25": float(np.percentile(v, 25)),
            "p50": float(np.median(v)), "p75": float(np.percentile(v, 75)),
            "p90": float(np.percentile(v, 90)), "mean": float(v.mean())}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--subjects", type=int, default=109)
    p.add_argument("--cache", type=Path, default=ROOT / "data" / "datasets" / "eegmmidb")
    a = p.parse_args()

    rows, skipped = [], []
    for s in range(1, a.subjects + 1):
        eo, ec = fetch(s, 1, a.cache), fetch(s, 2, a.cache)
        if not (eo and ec):
            skipped.append(s)
            continue
        for ch in CHANNELS:
            rows.append({"subject": s, "channel": ch,
                         "eyes_open": rel_powers(eo, ch), "eyes_closed": rel_powers(ec, ch)})
        r = rows[-2]
        print(f"S{s:03d} O1 alpha: open {r['eyes_open']['alpha']:5.1f}%  closed {r['eyes_closed']['alpha']:5.1f}%")

    bands = [b for b, _, _ in analyzer.BANDS]
    base = {"source": "EEGMMIDB (PhysioNet; mirrors: Kaggle, OpenNeuro ds004362), runs R01/R02",
            "channels": CHANNELS, "n_subjects": len({r["subject"] for r in rows}),
            "skipped_subjects": skipped,
            "units": "relative band power, % of 0.5-45 Hz power",
            "filters": "notch mains+harmonics, 0.5-45 Hz Butterworth band-pass, zero-phase; 2-s clean epochs"}
    for cond in ("eyes_open", "eyes_closed"):
        base[cond] = {b: stats([r[cond][b] for r in rows]) for b in bands}

    # --- validation of the baseline itself
    subj = sorted({r["subject"] for r in rows})
    per = {s: [r for r in rows if r["subject"] == s] for s in subj}
    eo_a = {s: np.mean([r["eyes_open"]["alpha"] for r in per[s]]) for s in subj}
    ec_a = {s: np.mean([r["eyes_closed"]["alpha"] for r in per[s]]) for s in subj}
    berger = sum(ec_a[s] > eo_a[s] for s in subj)
    # leave-one-subject-out: threshold = midpoint of the other subjects' medians
    correct = 0
    for s in subj:
        others = [x for x in subj if x != s]
        thr = (np.median([eo_a[x] for x in others]) + np.median([ec_a[x] for x in others])) / 2
        correct += int(eo_a[s] < thr) + int(ec_a[s] >= thr)
    base["validation"] = {
        "berger_effect_subjects": f"{berger}/{len(subj)}",
        "alpha_threshold_eyes_state_accuracy_loso": round(correct / (2 * len(subj)), 3),
    }
    base["per_subject"] = rows
    (HERE / "eegmmidb_baseline.json").write_text(json.dumps(base, indent=1))

    print(f"\n{base['n_subjects']} subjects (skipped {skipped or 'none'})")
    print(f"Berger effect (alpha higher with eyes closed): {berger}/{len(subj)} subjects")
    print(f"Eyes open/closed from alpha alone (leave-one-subject-out): "
          f"{100 * base['validation']['alpha_threshold_eyes_state_accuracy_loso']:.1f}% correct")
    print(f"{'band':<7}{'eyes open p50 [p10-p90]':>28}{'eyes closed p50 [p10-p90]':>30}")
    for b in bands:
        o, c = base["eyes_open"][b], base["eyes_closed"][b]
        print(f"{b:<7}{o['p50']:15.1f} [{o['p10']:4.1f}-{o['p90']:4.1f}]"
              f"{c['p50']:17.1f} [{c['p10']:4.1f}-{c['p90']:4.1f}]")
    plot(rows, bands)


def plot(rows, bands):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    c_eo, c_ec = "#f47230", "#00b894"
    fig, ax = plt.subplots(figsize=(10, 4.5))
    x = np.arange(len(bands))
    for off, cond, col, lab in ((-0.18, "eyes_open", c_eo, "eyes open (R01)"),
                                (0.18, "eyes_closed", c_ec, "eyes closed (R02)")):
        data = [[r[cond][b] for r in rows] for b in bands]
        bp = ax.boxplot(data, positions=x + off, widths=0.3, patch_artist=True, showfliers=False,
                        medianprops={"color": "#191919"})
        for box in bp["boxes"]:
            box.set(facecolor=col, edgecolor=col)
        ax.plot([], [], "s", color=col, label=lab)
    n = len({r["subject"] for r in rows})
    ax.set_xticks(x, bands)
    ax.set_ylabel("% of 0.5-45 Hz power", color="#666666")
    ax.set_title(f"EEGMMIDB baseline: relative band power at O1/O2, {n} subjects",
                 loc="left", fontsize=11)
    ax.legend(frameon=False)
    ax.grid(True, axis="y", color="#e6e6e6")
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(HERE / "eegmmidb_baseline.png", dpi=130)


if __name__ == "__main__":
    main()
