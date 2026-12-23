#!/usr/bin/env python3
"""
analyzer.py

Replays a CSV recorded by recorder.py and runs the filtering + FFT
analysis on it post hoc -- no hardware or live connection needed.

Usage:
    python analyzer.py --csv eeg_session_20260908_143012.csv
    python analyzer.py --csv session.csv --output session_plot.png
    python analyzer.py --csv tv.csv --fs 256.74      # idx,uV CSV (no timestamps, already in µV)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import butter, filtfilt, sosfiltfilt, spectrogram, welch

# --- DSP configuration (matches Live_EEG_viewer.py's filter design) ---
MAINS_HZ = 50.0
MAINS_HARMONICS = 10  # ponytail: assumes the Pill passes little above 500 Hz; raise if lines remain
BANDSTOP_HALF_WIDTH_HZ = 2.0  # mains drifts ~±0.1 Hz, so high harmonics need some width
HUM_PEAK_RATIO = 3.0  # notch a mains alias only if its PSD is this far above the neighbouring bins
LINE_SHOULDER_RATIO = 6.0  # ...and this far above the bins 2 away (line vs alpha); lower if drifting hum survives
BANDPASS_LOW_HZ = 0.5  # Upside Down Labs' EEG Filter sketch uses 0.5 (with a 29.5 Hz top); we keep 45
BANDPASS_HIGH_HZ = 45.0
ADC_MAX_COUNTS = 4095.0  # default (12-bit, 3.3 V) when a CSV has no .cfg sidecar
ADC_REF_VOLTAGE = 3.3
# <source> field of the v9 "S:CFG:<source>:<nch>:<fs>" header -> (max counts, reference volts).
# The header carries the bit depth but not the reference, so the reference lives here.
ADC_SOURCES = {
    "adc12": (4095.0, 3.3),
    "adc14": (16383.0, 5.0),  # UNO R4 WiFi RA4M1, 5 V reference
}
CHANNEL_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]  # fixed order: ch1..ch4


def adc_scale(csv_path: Path) -> tuple[float, float]:
    """(max counts, reference volts) from the recorder's <csv>.cfg sidecar, else the 12-bit/3.3 V default."""
    cfg = csv_path.with_suffix(".cfg")
    if cfg.exists():
        source = cfg.read_text().strip().split(":")[2]
        if source in ADC_SOURCES:
            return ADC_SOURCES[source]
        print(f"[Warn] Unknown ADC source '{source}' in {cfg}, assuming {ADC_MAX_COUNTS:g} counts / {ADC_REF_VOLTAGE} V")
    return ADC_MAX_COUNTS, ADC_REF_VOLTAGE


def load_csv(csv_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Returns (elapsed_s, channels) with channels shaped (n_samples, n_channels)."""
    a = np.loadtxt(csv_path, delimiter=",", skiprows=1, ndmin=2)
    if len(a) < 32:
        print(f"[Error] Only {len(a)} samples in {csv_path} -- need at least 32 to filter.")
        sys.exit(1)
    return a[:, 0], a[:, 1:]


def estimate_fs(elapsed_s: np.ndarray) -> float:
    duration = elapsed_s[-1] - elapsed_s[0]
    return (len(elapsed_s) - 1) / duration


def mains_alias_freqs(fs: float) -> list[float]:
    """Where each mains harmonic lands after sampling at fs (folded into 0..fs/2).

    The ADC has no anti-alias filter, so e.g. 200 Hz at fs=228 Hz shows up at 28 Hz.
    At an exact multiple of 50 Hz (250, 500) everything folds back onto 50/100 Hz.
    """
    edge = BANDSTOP_HALF_WIDTH_HZ + 0.5
    freqs = set()
    for k in range(1, MAINS_HARMONICS + 1):
        f = (k * MAINS_HZ) % fs
        f = min(f, fs - f)
        if edge < f < fs / 2 - edge:
            freqs.add(round(f, 1))
    return sorted(freqs)


def filter_signal(raw: np.ndarray, fs: float,
                  max_counts: float = ADC_MAX_COUNTS, vref: float = ADC_REF_VOLTAGE) -> np.ndarray:
    volts = (raw / max_counts) * vref
    centered = volts - np.mean(volts)

    notched = centered
    # Notch only where hum actually shows up. At fs != 250 the aliases land inside the EEG
    # bands (6.7/13.5/43.3 Hz at 256.7 Hz), and notching a clean signal there deletes real EEG.
    f, p = welch(centered, fs=fs, nperseg=min(len(centered), int(fs * 4)))
    for f0 in mains_alias_freqs(fs):
        near = (np.abs(f - f0) > BANDSTOP_HALF_WIDTH_HZ + 1) & (np.abs(f - f0) < BANDSTOP_HALF_WIDTH_HZ + 4)
        win = np.flatnonzero(np.abs(f - f0) <= 0.5)
        pk = win[np.argmax(p[win])]
        if p[pk] < HUM_PEAK_RATIO * np.median(p[near]):
            continue
        # Hum is a line: under Welch's Hann window it spans ±1 bin, so 2 bins out it is >25x down.
        # Alpha is ~1-2 Hz wide (only ~2x down there). At 160 Hz the 150 Hz harmonic folds to 10 Hz
        # and a strong alpha peak passes the test above, so also require that sharp drop-off.
        df = f[1] - f[0]
        if p[pk] < LINE_SHOULDER_RATIO * np.interp([f[pk] - 2 * df, f[pk] + 2 * df], f, p).max():
            continue
        b_notch, a_notch = butter(2, [f0 - BANDSTOP_HALF_WIDTH_HZ, f0 + BANDSTOP_HALF_WIDTH_HZ],
                                  btype="bandstop", fs=fs)
        notched = filtfilt(b_notch, a_notch, notched)

    # Second-order sections: a 0.5 Hz edge at 250 Hz is numerically unstable in single (b, a) form
    sos = butter(6, [BANDPASS_LOW_HZ, BANDPASS_HIGH_HZ], btype="bandpass", fs=fs, output="sos")
    return sosfiltfilt(sos, notched)


def analyze(csv_path: Path, output_path: Path, idx_fs: float = 250.0) -> None:
    elapsed_s, chans = load_csv(csv_path)
    if csv_path.open().readline().lower().startswith("idx"):  # idx,uV schema: index -> seconds, values already µV
        elapsed_s = (elapsed_s - elapsed_s[0]) / idx_fs
        max_counts, vref = 1e6, 1.0  # value / 1e6 * 1 V = volts
    else:
        max_counts, vref = adc_scale(csv_path)
    fs = estimate_fs(elapsed_s)
    nch = chans.shape[1]
    print(f"Loaded {len(elapsed_s)} samples x {nch} ch from {csv_path}, estimated fs = {fs:.2f} Hz, "
          f"scale {max_counts:g} counts = {vref} V")

    # One column per channel, stacked: filtered signal / power spectrum (raw vs filtered) / spectrogram
    fig, axes = plt.subplots(3, nch, figsize=(12 * nch, 11), squeeze=False)
    fig.canvas.manager.set_window_title("EEG Post-Collection Analysis")
    fig.suptitle(f"{csv_path.name}  ({fs:.0f} Hz, {max_counts:g} counts = {vref} V)")
    edge = elapsed_s[0] + 1.0, elapsed_s[-1] - 1.0  # hide filtfilt start/end transients

    for i in range(nch):
        raw = chans[:, i]
        color = CHANNEL_COLORS[i % len(CHANNEL_COLORS)]
        ax_t, ax_f, ax_s = axes[:, i]
        label = f"ch{i + 1}"
        if raw.std() < 1:
            ax_t.text(0.5, 0.5, f"{label}: flat at {raw.mean():.0f} counts", ha="center", transform=ax_t.transAxes)
            for ax in (ax_f, ax_s):
                ax.set_axis_off()
            continue
        filtered = filter_signal(raw, fs, max_counts, vref)
        uv = filtered * 1e6

        keep = (elapsed_s >= edge[0]) & (elapsed_s <= edge[1])
        ax_t.plot(elapsed_s[keep], uv[keep], color=color, linewidth=0.6)
        lim = np.percentile(np.abs(uv[keep]), 99.5) * 1.2
        ax_t.set_ylim(-lim, lim)
        ax_t.set_ylabel(f"{label}\nµV at Pill output")
        ax_t.set_title(f"{label}: filtered ({BANDPASS_LOW_HZ:g}-{BANDPASS_HIGH_HZ:g} Hz + mains notch)", loc="left")

        nperseg = min(len(raw), int(fs * 4))
        f, p_raw = welch((raw - raw.mean()) / max_counts * vref, fs=fs, nperseg=nperseg)
        _, p_flt = welch(filtered, fs=fs, nperseg=nperseg)
        ax_f.semilogy(f, p_raw, color="#9a9890", linewidth=1, label="raw")
        ax_f.semilogy(f, p_flt, color=color, linewidth=1.5, label="filtered")
        for lo, hi, name, shade in [(0.5, 4, "δ", "#e6e5dd"), (4, 8, "θ", "#f2f1eb"), (8, 13, "α", "#d6d5cc"),
                                    (13, 30, "β", "#efeee8"), (30, 45, "γ", "#e0dfd6")]:
            ax_f.axvspan(lo, hi, color=shade, linewidth=0, zorder=0)
            ax_f.text((lo + hi) / 2, 1.0, name, ha="center", va="top", transform=ax_f.get_xaxis_transform())
        ax_f.set_xlim(0, fs / 2)
        band = (f >= 1) & (f <= BANDPASS_HIGH_HZ)
        ax_f.set_ylim(min(p_raw[band].min(), p_flt[band].min()) / 30, p_raw.max() * 3)  # skip the filter's roll-off floor
        ax_f.set_ylabel("V²/Hz")
        ax_f.set_title("power spectrum", loc="left")
        if i == 0:
            ax_f.legend(loc="upper right", frameon=False)

        sf, st, sp = spectrogram(filtered, fs=fs, nperseg=int(fs * 2), noverlap=int(fs))
        m = sf <= 50
        mesh = ax_s.pcolormesh(st, sf[m], 10 * np.log10(sp[m] + 1e-20), shading="gouraud", cmap="viridis")
        ax_s.set_ylabel("Hz")
        ax_s.set_title("spectrogram (filtered)", loc="left")
        fig.colorbar(mesh, ax=ax_s, label="dB")

    for ax in axes.flat:
        ax.grid(True, alpha=0.25, linewidth=0.5)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    for ax_t, ax_f, ax_s in axes.T:
        ax_t.set_xlabel("time (s)")
        ax_f.set_xlabel("frequency (Hz)")
        ax_s.set_xlabel("time (s)")

    fig.tight_layout()
    fig.savefig(output_path, dpi=130)
    print(f"Saved plot to {output_path.resolve()}")
    plt.show()


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay a recorder.py CSV and analyze it")
    parser.add_argument("--csv", type=Path, required=True, help="CSV file written by recorder.py")
    parser.add_argument("--output", type=Path, default=None,
                         help="Path to save the analysis plot PNG (default: <csv name>.png)")
    parser.add_argument("--fs", type=float, default=250.0,
                        help="Sample rate for idx,uV CSVs, which carry no timestamps (default 250)")
    args = parser.parse_args()

    output_path = args.output or args.csv.with_suffix(".png")
    analyze(args.csv, output_path, args.fs)


if __name__ == "__main__":
    main()
