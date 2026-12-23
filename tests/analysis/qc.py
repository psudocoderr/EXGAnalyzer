#!/usr/bin/env python3
"""
qc.py

Scores recordings against the pass criteria in docs/TESTING.md.
Works on any recorder.py CSV (1-4 channels). ADC scaling comes from <csv>.cfg if present.

Usage:
    python tests/analysis/qc.py data/v8/T0/*.csv
    python tests/analysis/qc.py session.csv --blocks 30     # eyes open/closed alternating every 30 s, starting open
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from scipy.signal import welch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analysis"))
from analyzer import adc_scale, filter_signal, mains_alias_freqs

# Pass thresholds -- starting points, tighten once the noise floor (T0) is known.
FS_TOL_HZ = 0.5
TARGET_FS_HZ = 250.0
MAX_GAP_MS = 20.0
MAX_RAIL_PCT = 0.0
MAX_HUM_PCT = 30.0
MAX_CHANNEL_CORR = 0.5
MIN_ALPHA_RATIO = 1.5


def band_power(x: np.ndarray, fs: float, lo: float, hi: float) -> float:
    f, p = welch(x, fs=fs, nperseg=min(len(x), int(fs * 4)))
    return float(p[(f >= lo) & (f < hi)].sum())


def hum_pct(raw: np.ndarray, fs: float) -> float:
    """Share of raw (unfiltered) power sitting on mains lines, incl. aliased harmonics."""
    f, p = welch(raw - raw.mean(), fs=fs, nperseg=min(len(raw), int(fs * 4)))
    lines = np.zeros_like(f, dtype=bool)
    for f0 in mains_alias_freqs(fs):
        lines |= np.abs(f - f0) <= 1.0
    total = p[f >= 0.5].sum()
    return float(100 * p[lines].sum() / total) if total > 0 else 0.0


def mark(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def qc(path: Path, blocks: float | None) -> None:
    a = np.loadtxt(path, delimiter=",", skiprows=1, ndmin=2)
    t, chans = a[:, 0], a[:, 1:]
    fs = (len(t) - 1) / (t[-1] - t[0])
    max_counts, vref = adc_scale(path)
    gap_ms = np.diff(t).max() * 1000
    print(f"\n{path}  ({t[-1]:.0f} s, {chans.shape[1]} ch)")
    print(f"  fs        {fs:7.2f} Hz   {mark(abs(fs - TARGET_FS_HZ) <= FS_TOL_HZ)}")
    print(f"  max gap   {gap_ms:7.0f} ms   {mark(gap_ms <= MAX_GAP_MS)}")

    filtered = []
    for i in range(chans.shape[1]):
        raw = chans[:, i]
        rail = 100 * np.mean((raw <= 5) | (raw >= max_counts - 5))
        if raw.std() < 1:
            print(f"  ch{i + 1}: FLAT at {raw.mean():.0f} -- not connected / saturated   FAIL")
            continue
        hum = hum_pct(raw, fs)
        y = filter_signal(raw, fs, max_counts, vref)
        filtered.append(y)
        rms_counts = y.std() / vref * max_counts
        f, p = welch(y, fs=fs, nperseg=int(fs * 4))
        win = (f >= 7) & (f <= 14)
        alpha_pk = f[win][np.argmax(p[win])]
        print(f"  ch{i + 1}: rail {rail:5.1f}% {mark(rail <= MAX_RAIL_PCT)} | hum {hum:5.1f}% {mark(hum <= MAX_HUM_PCT)}"
              f" | rms {rms_counts:6.1f} counts | 7-14 Hz peak {alpha_pk:4.1f} Hz")

        if blocks:
            n = int(blocks * fs)
            segs = [y[k:k + n] for k in range(0, len(y) - n + 1, n)]
            alpha = [band_power(s, fs, 8, 13) for s in segs]
            eo, ec = np.mean(alpha[0::2]), np.mean(alpha[1::2])
            ratio = ec / eo if eo > 0 else 0.0
            print(f"        alpha closed/open = {ratio:4.2f}   {mark(ratio >= MIN_ALPHA_RATIO)}  ({len(segs)} blocks)")

    if len(filtered) > 1:
        c = np.corrcoef(filtered)
        worst = np.max(np.abs(c[np.triu_indices_from(c, 1)]))
        print(f"  channel corr (max) {worst:4.2f}   {mark(worst <= MAX_CHANNEL_CORR)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Score recordings against docs/TESTING.md criteria")
    parser.add_argument("csv", type=Path, nargs="+")
    parser.add_argument("--blocks", type=float, default=None,
                        help="Block length (s) for eyes-open/closed alternation, starting eyes open")
    args = parser.parse_args()
    for path in args.csv:
        qc(path, args.blocks)


if __name__ == "__main__":
    main()
