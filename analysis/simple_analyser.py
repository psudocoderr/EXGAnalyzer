#!/usr/bin/env python3
"""
simple_analyser.py -- raw values and FFT of one recording, nothing else.

Filters: 0.5 Hz high-pass (removes DC and electrode drift) + 48-52 Hz band-stop (mains).

    python simple_analyser.py recording.csv
    python simple_analyser.py recording.csv --channel 2 --fs 250 --no-plot

Reads recorder.py and SD-card CSVs: first column elapsed_s, then one column per channel.
Prints every raw sample, then the FFT in 1 Hz steps, and saves <recording>_simple.png.
"""
import argparse
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

HIGHPASS_HZ = 0.5
BANDSTOP_HZ = (48.0, 52.0)


def filter_signal(x, fs):
    x = x - x.mean()
    for sos in (butter(2, HIGHPASS_HZ, "highpass", fs=fs, output="sos"),
                butter(4, BANDSTOP_HZ, "bandstop", fs=fs, output="sos")):
        x = sosfiltfilt(sos, x)
    return x


def fft(x, fs):
    """Amplitude spectrum: a sine of amplitude A on a bin centre reads A."""
    win = np.hanning(len(x))
    return np.fft.rfftfreq(len(x), 1 / fs), 2 * np.abs(np.fft.rfft(x * win)) / win.sum()


def main():
    p = argparse.ArgumentParser(description="Raw values and FFT of one recording")
    p.add_argument("csv", type=Path)
    p.add_argument("--channel", type=int, default=1, help="1 = first value column")
    p.add_argument("--fs", type=float, help="sample rate in Hz (default: samples / elapsed time)")
    p.add_argument("--no-plot", action="store_true", help="print only")
    args = p.parse_args()

    # A power cut can leave garbage lines in an SD recording: they parse as nan, drop and count them
    data = np.genfromtxt(args.csv, delimiter=",", skip_header=1, invalid_raise=False, ndmin=2)
    good = np.isfinite(data).all(axis=1)
    skipped, data = int((~good).sum()), data[good]
    if not 1 <= args.channel < data.shape[1]:
        p.error(f"--channel must be 1..{data.shape[1] - 1}")
    if len(data) < 250:
        p.error(f"only {len(data)} samples, need at least 250")
    t, raw = data[:, 0], data[:, args.channel]
    # ponytail: average rate; an SD recording that was paused has a gap in elapsed_s, pass --fs 250 for it
    fs = args.fs or (len(t) - 1) / (t[-1] - t[0])
    if fs <= 2 * BANDSTOP_HZ[1]:
        p.error(f"sample rate {fs:.1f} Hz is too low for the 50 Hz band-stop; pass --fs if that is wrong")

    freqs, amp = fft(filter_signal(raw, fs), fs)

    print("elapsed_s,raw")
    for ti, v in zip(t, raw):
        print(f"{ti:.4f},{v:g}")
    print("\nfreq_hz,peak_amplitude")
    for hz in range(int(fs / 2)):
        print(f"{hz}-{hz + 1},{amp[(freqs >= hz) & (freqs < hz + 1)].max():.4g}")
    print(f"\n{len(raw)} samples at {fs:.2f} Hz, raw {raw.min():g}..{raw.max():g}, mean {raw.mean():.1f}, "
          f"strongest {freqs[amp.argmax()]:.2f} Hz")
    if skipped:
        print(f"Skipped {skipped} unreadable lines")

    if args.no_plot:
        return
    import matplotlib.pyplot as plt
    fig, (a, b) = plt.subplots(2, 1, figsize=(12, 7))
    a.plot(t, raw, lw=0.6)
    a.set(title=f"{args.csv.name}: raw", xlabel="time (s)", ylabel="raw value")
    b.plot(freqs, amp, lw=0.8)
    b.set(title="FFT (0.5 Hz high-pass, 48-52 Hz band-stop)", xlabel="frequency (Hz)",
          ylabel="amplitude", xlim=(0, fs / 2))
    fig.tight_layout()
    out = args.csv.with_name(args.csv.stem + "_simple.png")
    fig.savefig(out, dpi=130)
    print(f"Saved {out}")
    plt.show()


if __name__ == "__main__":
    main()
