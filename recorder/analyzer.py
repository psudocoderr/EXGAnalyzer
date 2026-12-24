#!/usr/bin/env python3
"""
analyzer.py

Plots a recorder.py CSV (nodemcu32s_eeg_serial_nofilters, values in mV):
raw signal, filtered signal (50 Hz notch + bandpass), FFT (0-60 Hz) and
spectrogram (0-60 Hz). FFT and spectrogram are of the raw signal.

Usage:
    python analyzer.py --csv recordings/session1.csv
    python analyzer.py --csv recordings/session1.csv --output plot.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import butter, filtfilt, iirnotch, sosfiltfilt, spectrogram, welch

F_MAX_HZ = 60.0
FFT_WINDOW_S = 4.0  # Welch segment: 0.25 Hz resolution
SPEC_WINDOW_S = 2.0  # spectrogram segment, 50% overlap
NOTCH_HZ = 50.0
NOTCH_Q = 30.0  # -3 dB width = 50/30 ~ 1.7 Hz
BANDPASS_HZ = (0.5, 45.0)


def load_csv(csv_path: Path) -> tuple[np.ndarray, np.ndarray]:
    a = np.loadtxt(csv_path, delimiter=",", skiprows=1, ndmin=2)
    if len(a) < 32:
        sys.exit(f"[Error] Only {len(a)} samples in {csv_path}.")
    return a[:, 0], a[:, 1]


def filter_signal(mv: np.ndarray, fs: float) -> np.ndarray:
    """Zero-phase 50 Hz notch + 4th-order Butterworth bandpass."""
    b, a = iirnotch(NOTCH_HZ, NOTCH_Q, fs=fs)
    sos = butter(4, BANDPASS_HZ, btype="bandpass", fs=fs, output="sos")  # sos: 0.5 Hz edge is unstable as (b, a)
    return sosfiltfilt(sos, filtfilt(b, a, mv - mv.mean()))


def scale_ylim(ax, y: np.ndarray) -> None:
    lo, hi = np.percentile(y, [0.1, 99.9])  # ignore the ADC's startup spike when scaling
    pad = 0.1 * (hi - lo)
    ax.set_ylim(lo - pad, hi + pad)


def analyze(csv_path: Path, output_path: Path) -> None:
    t, mv = load_csv(csv_path)
    fs = (len(t) - 1) / (t[-1] - t[0])
    print(f"Loaded {len(t)} samples ({t[-1] - t[0]:.1f} s) from {csv_path}, fs = {fs:.2f} Hz")

    fig, (ax_raw, ax_flt, ax_fft, ax_spec) = plt.subplots(4, 1, figsize=(14, 13))
    fig.canvas.manager.set_window_title("EEG Analysis")
    fig.suptitle(f"{csv_path.name}  ({fs:.1f} Hz, {t[-1] - t[0]:.0f} s)")

    ax_raw.plot(t, mv, color="#2a78d6", linewidth=0.5)
    ax_raw.set_xlim(t[0], t[-1])
    scale_ylim(ax_raw, mv)
    ax_raw.set_xlabel("time (s)")
    ax_raw.set_ylabel("mV")
    ax_raw.set_title("raw signal", loc="left")

    flt = filter_signal(mv, fs)
    ax_flt.plot(t, flt, color="#1baf7a", linewidth=0.5)
    ax_flt.set_xlim(t[0], t[-1])
    settled = (t > t[0] + 2) & (t < t[-1] - 2)  # filter rings off the startup spike; don't let it set the scale
    scale_ylim(ax_flt, flt[settled] if settled.any() else flt)
    ax_flt.set_xlabel("time (s)")
    ax_flt.set_ylabel("mV")
    ax_flt.set_title(f"filtered: {NOTCH_HZ:g} Hz notch + {BANDPASS_HZ[0]:g}-{BANDPASS_HZ[1]:g} Hz bandpass", loc="left")

    f, p = welch(mv, fs=fs, nperseg=min(len(mv), int(fs * FFT_WINDOW_S)))  # detrends each segment
    band = f <= F_MAX_HZ
    ax_fft.semilogy(f[band], p[band], color="#2a78d6", linewidth=1)
    for lo, hi, name in [(0.5, 4, "δ"), (4, 8, "θ"), (8, 13, "α"), (13, 30, "β"), (30, 45, "γ")]:
        ax_fft.axvspan(lo, hi, color="#efeee8" if name in "δαγ" else "#e2e1d8", linewidth=0, zorder=0)
        ax_fft.text((lo + hi) / 2, 1.0, name, ha="center", va="top", transform=ax_fft.get_xaxis_transform())
    ax_fft.set_xlim(0, F_MAX_HZ)
    ax_fft.set_xlabel("frequency (Hz)")
    ax_fft.set_ylabel("mV²/Hz")
    ax_fft.set_title("FFT (Welch)", loc="left")

    nper = min(len(mv), int(fs * SPEC_WINDOW_S))
    sf, st, sp = spectrogram(mv, fs=fs, nperseg=nper, noverlap=nper // 2)
    m = sf <= F_MAX_HZ
    db = 10 * np.log10(sp[m] + 1e-20)
    mesh = ax_spec.pcolormesh(st + t[0], sf[m], db, shading="auto", cmap="viridis",
                              vmin=np.percentile(db, 5), vmax=np.percentile(db, 99.5))  # clip so DC drift doesn't wash it out
    ax_spec.set_xlim(t[0], t[-1])  # same time axis as the raw chart
    ax_spec.set_xlabel("time (s)")
    ax_spec.set_ylabel("Hz")
    ax_spec.set_title("spectrogram", loc="left")
    cax = ax_spec.inset_axes([1.005, 0, 0.01, 1])  # inset so the spectrogram keeps the raw chart's width
    fig.colorbar(mesh, cax=cax, label="dB")

    for ax in (ax_raw, ax_flt, ax_fft, ax_spec):
        ax.grid(True, alpha=0.25, linewidth=0.5)

    fig.tight_layout()
    fig.savefig(output_path, dpi=130)
    print(f"Saved plot to {output_path.resolve()}")
    plt.show()


def main() -> None:
    parser = argparse.ArgumentParser(description="Plot a recorder.py CSV: raw, FFT, spectrogram")
    parser.add_argument("--csv", type=Path, required=True, help="CSV file written by recorder.py")
    parser.add_argument("--output", type=Path, default=None, help="PNG path (default: <csv>.png)")
    args = parser.parse_args()
    analyze(args.csv, args.output or args.csv.with_suffix(".png"))


if __name__ == "__main__":
    main()
