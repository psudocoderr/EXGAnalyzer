#!/usr/bin/env python3
"""EEG report for EXG-Final recordings (exg_record.py or the phone's Export CSV).

  python3 exg_analyse.py recordings/exg_x.csv              -> images/exg_x.png
  python3 exg_analyse.py recordings/*.csv --notch 60 --band 1 40 --show
  python3 exg_analyse.py --selftest

CSV: sample,time_ms,uv,clip   (uv = microvolts at the ADS1015, AIN0-AIN1; clip = 1 near a Pill rail)
Pipeline: gaps + clipping check -> DC removal -> zero-phase notch (mains + 2nd harmonic) + Butterworth-4
bandpass -> raw / filtered (clip + artifact shading) / spectrogram / FFT / Welch PSD with peaks / band power.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
from scipy.signal import butter, find_peaks, iirnotch, sosfiltfilt, spectrogram, tf2sos
from scipy.signal.windows import tukey

HERE = Path(__file__).resolve().parent
IMAGES = HERE / "images"

# Calibration knob: BioAmp EXG Pill gain (~1211, check your Pill's configuration) x 2.2k/3.2k divider.
# electrode uV = ADC uV / GAIN
GAIN = 1211 * 2.2 / 3.2
# Must match the firmware: Pill on 5 V via the divider, 1.65 V reference, 100 mV margin
CLIP_HI_UV, CLIP_LO_UV = 1_687_500, -1_550_000
ART_UV = 100          # filtered |x| above this at the electrode = artifact (blink, movement, EMG burst)
BANDS = {"Delta": (0.5, 4), "Theta": (4, 8), "Alpha": (8, 13), "Beta": (13, 30), "Gamma": (30, 45)}
BAND_COLORS = ["#ede9fe", "#e0f2fe", "#dcfce7", "#fef9c3", "#ffe4e6"]


def load(path):
    """-> (sample index, time s, uV at ADC, clip bool)."""
    with open(path) as f:
        header = f.readline().strip().split(",")
    if header != ["sample", "time_ms", "uv", "clip"]:
        sys.exit(f"{path}: expected header sample,time_ms,uv,clip, got {header}")
    d = np.loadtxt(path, delimiter=",", skiprows=1, ndmin=2)
    if len(d) < 500:
        sys.exit(f"{path}: only {len(d)} samples, need at least 2 s")
    return d[:, 0].astype(int), d[:, 1] / 1000, d[:, 2], d[:, 3] > 0


def clip_mask(uv, flag):
    """Firmware flag OR beyond the rail thresholds (covers files recorded with other thresholds)."""
    return flag | (uv >= CLIP_HI_UV) | (uv <= CLIP_LO_UV)


def longest_run(mask):
    if not mask.any():
        return 0
    d = np.diff(np.r_[0, mask.astype(int), 0])
    return int((np.flatnonzero(d == -1) - np.flatnonzero(d == 1)).max())


def filter_eeg(x, fs, notch_hz, band):
    lo, hi = band
    if not 0 < lo < hi < fs / 2:
        sys.exit(f"bandpass {lo}-{hi} Hz must fit inside 0-{fs / 2:.0f} Hz")
    # Ease the ends to zero so the 0.5 Hz high-pass doesn't ring on the edge step
    x = (x - x.mean()) * tukey(len(x), min(1.0, 4 * fs / len(x)))
    for f0 in (notch_hz, 2 * notch_hz):
        if f0 < fs / 2:
            x = sosfiltfilt(tf2sos(*iirnotch(f0, Q=30, fs=fs)), x)
    return sosfiltfilt(butter(4, [lo, hi], btype="bandpass", fs=fs, output="sos"), x)


def psd_welch(y, fs, bad=None):
    """Welch: 4 s Hann segments, 50 % overlap (0.25 Hz bins, stable enough for theta/alpha).
    Segments touching a bad sample (clipped / artifact) are left out: one rail hit otherwise
    smears more power across the spectrum than minutes of EEG. Returns (f, psd, segments used, total)."""
    nper = min(len(y), int(4 * fs))
    hop = nper // 2
    f, _, sxx = spectrogram(y, fs=fs, window="hann", nperseg=nper, noverlap=nper - hop, detrend="constant")
    starts = np.arange(sxx.shape[1]) * hop
    ok = np.ones(len(starts), bool) if bad is None else np.array([not bad[s:s + nper].any() for s in starts])
    if not ok.any():   # nothing clean: use everything rather than nothing
        ok[:] = True
    return f, sxx[:, ok].mean(axis=1), int(ok.sum()), len(ok)


def band_powers(f, psd):
    return {n: float(np.trapezoid(psd[(f >= lo) & (f < hi)], f[(f >= lo) & (f < hi)]))
            for n, (lo, hi) in BANDS.items()}


def top_peaks(f, psd, band, n=3):
    """Strongest local maxima of the log PSD inside the band, by prominence: [(Hz, uV^2/Hz)]."""
    keep = (f >= max(band[0], 1)) & (f <= min(band[1], 45))   # EEG bands only, clear of the mains notch
    ff, pp = f[keep], psd[keep]
    idx, props = find_peaks(np.log10(pp + 1e-30), prominence=0.3)
    best = idx[np.argsort(props["prominences"])[::-1][:n]]
    return [(float(ff[i]), float(pp[i])) for i in sorted(best)]


def analyse(sample, t, uv, flag, notch_hz=50, band=(0.5, 70), gain=GAIN):
    fs = (sample[-1] - sample[0]) / (t[-1] - t[0]) if t[-1] > t[0] else 250.0
    clipped = clip_mask(uv, flag)
    y = filter_eeg(uv / gain, fs, notch_hz, band)
    artifact = np.abs(y) > ART_UV
    # Filter ringing spreads a clip/artifact ~0.5 s each way: widen the mask before picking clean segments
    pad = int(0.5 * fs)
    bad = np.convolve((clipped | artifact).astype(int), np.ones(2 * pad + 1), "same") > 0
    f, psd, used, nseg = psd_welch(y, fs, bad)
    powers = band_powers(f, psd)
    total = sum(powers.values()) or 1.0
    noise = psd[(f >= 35) & (f <= 45)]
    alpha = (f >= 7) & (f <= 13)
    return {
        "fs": fs, "duration": len(uv) / fs, "gaps": int(np.count_nonzero(np.diff(sample) != 1)),
        "clipped": clipped, "clip_pct": 100 * clipped.mean(), "clip_longest_s": longest_run(clipped) / fs,
        "y": y, "artifact": artifact, "f": f, "psd": psd, "segs": (used, nseg),
        "powers": powers, "rel": {k: 100 * v / total for k, v in powers.items()},
        "peaks": top_peaks(f, psd, band), "alpha_peak": float(f[alpha][np.argmax(psd[alpha])]),
        "noise_floor": float(np.median(noise)) if noise.size else float("nan"),
    }


def shade(ax, t, mask, color):
    ax.fill_between(t, 0, 1, where=mask, step="post", transform=ax.get_xaxis_transform(),
                    color=color, alpha=0.3, lw=0)


def report(path, out, notch_hz, band, gain, show):
    import matplotlib
    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sample, t, uv, flag = load(path)
    r = analyse(sample, t, uv, flag, notch_hz, band, gain)
    fs, y = r["fs"], r["y"]

    fig = plt.figure(figsize=(17, 13), layout="constrained")
    g = fig.add_gridspec(4, 3, height_ratios=[1, 1, 1, 1.2])
    ax_raw = fig.add_subplot(g[0, :])
    ax_f = fig.add_subplot(g[1, :], sharex=ax_raw)
    ax_s = fig.add_subplot(g[2, :], sharex=ax_raw)
    ax_fft, ax_psd, ax_bar = (fig.add_subplot(g[3, i]) for i in range(3))

    # 1. raw at the ADC, with the Pill rails and clipping
    ax_raw.plot(t, uv / 1000, color="#4b5563", lw=0.5)
    for lim in (CLIP_HI_UV, CLIP_LO_UV):
        ax_raw.axhline(lim / 1000, color="#b91c1c", ls="--", lw=0.8)
    ax_raw.set_ylim(-2100, 2100)
    shade(ax_raw, t, r["clipped"], "#ef4444")
    ax_raw.set_xlim(t[0], t[-1])
    ax_raw.set_ylabel("mV at ADC")
    ax_raw.set_title(f"Raw (AIN0-AIN1, ±2048 mV full scale, dashed = Pill rails)  ·  clipped {r['clip_pct']:.1f}%"
                     f" (red), longest {r['clip_longest_s']:.2f} s", loc="left",
                     color="#b91c1c" if r["clip_pct"] > 1 else "black")

    # 2. filtered at the electrode, clip + artifact shading
    ax_f.plot(t, y, color="#111827", lw=0.5)
    shade(ax_f, t, r["artifact"] & ~r["clipped"], "#f59e0b")
    shade(ax_f, t, r["clipped"], "#ef4444")
    good = y[~(r["clipped"] | r["artifact"])]
    lim = np.percentile(np.abs(good if good.size > fs else y), 99.5) * 1.3 or 1
    ax_f.set_ylim(-lim, lim)
    ax_f.set_ylabel("µV at electrode")
    ax_f.set_title(f"Filtered: notch {notch_hz:g}+{2 * notch_hz:g} Hz, bandpass {band[0]:g}-{band[1]:g} Hz (zero-phase)"
                   f"  ·  artifacts >{ART_UV} µV {100 * r['artifact'].mean():.1f}% (orange)", loc="left")

    # 3. spectrogram (2 s windows, 87.5 % overlap)
    nper = min(len(y), int(2 * fs))
    sf, st, sxx = spectrogram(y, fs=fs, nperseg=nper, noverlap=nper * 7 // 8)
    k = sf <= band[1] + 5
    db = 10 * np.log10(sxx[k] + 1e-12)
    m = ax_s.pcolormesh(st + t[0], sf[k], db, shading="auto", cmap="viridis",
                        vmin=np.percentile(db, 5), vmax=np.percentile(db, 99.5))
    fig.colorbar(m, ax=ax_s, label="dB µV²/Hz", pad=0.005)
    ax_s.set_ylabel("Hz")
    ax_s.set_xlabel("time (s)")
    ax_s.set_title("Spectrogram", loc="left")

    def bands_bg(ax):
        for (name, (lo, hi)), c in zip(BANDS.items(), BAND_COLORS):
            ax.axvspan(lo, hi, color=c, lw=0)
            ax.text((lo + hi) / 2, 0.98, name, transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=7)

    # 4a. FFT amplitude of the whole record
    win = np.hanning(len(y))
    ff = np.fft.rfftfreq(len(y), 1 / fs)
    amp = 2 * np.abs(np.fft.rfft(y * win)) / win.sum()
    s = ff <= band[1] + 5
    bands_bg(ax_fft)
    ax_fft.plot(ff[s], amp[s], color="#2563eb", lw=0.6)
    ax_fft.set_xlim(0, band[1] + 5)
    ax_fft.set_title("FFT amplitude (whole record)", loc="left")
    ax_fft.set_xlabel("Hz")
    ax_fft.set_ylabel("µV")

    # 4b. Welch PSD, log, peaks labelled
    f, psd = r["f"], r["psd"]
    s = f <= band[1] + 5
    bands_bg(ax_psd)
    ax_psd.semilogy(f[s], psd[s], color="#059669", lw=1)
    for hz, p in r["peaks"]:
        ax_psd.plot(hz, p, "v", color="#b91c1c")
        ax_psd.annotate(f"{hz:.1f}", (hz, p), textcoords="offset points", xytext=(0, 6), ha="center", fontsize=8)
    ax_psd.set_xlim(0, band[1] + 5)
    ax_psd.set_title(f"Welch PSD (4 s, {r['segs'][0]}/{r['segs'][1]} clean segs)\nalpha peak {r['alpha_peak']:.2f} Hz  ·  35-45 Hz floor "
                     f"{r['noise_floor']:.2g} µV²/Hz", loc="left", fontsize=9)
    ax_psd.set_xlabel("Hz")
    ax_psd.set_ylabel("µV²/Hz")

    # 4c. band power, absolute + relative
    names = list(r["powers"])
    bars = ax_bar.bar(names, [r["powers"][n] for n in names], color=BAND_COLORS, edgecolor="#6b7280")
    ax_bar.bar_label(bars, labels=[f"{r['powers'][n]:.2g} µV²\n{r['rel'][n]:.0f}%" for n in names], fontsize=7)
    ax_bar.set_yscale("log")
    p = r["powers"]
    ax_bar.set_title(f"Band power  ·  θ/α {p['Theta'] / p['Alpha']:.2f}  β/α {p['Beta'] / p['Alpha']:.2f}",
                     loc="left")

    fig.suptitle(f"{Path(path).name}  ·  {r['duration']:.1f} s at {fs:.2f} Hz  ·  gaps {r['gaps']}  ·  "
                 f"gain {gain:g}", fontsize=13, fontweight="bold")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=120)

    print(f"{Path(path).name}: {r['duration']:.1f} s, fs {fs:.2f} Hz, gaps {r['gaps']}, "
          f"clipped {r['clip_pct']:.1f}% (longest {r['clip_longest_s']:.2f} s), artifacts {100 * r['artifact'].mean():.1f}%")
    print("  band power µV² (%): " + ", ".join(f"{n} {p[n]:.3g} ({r['rel'][n]:.0f}%)" for n in names))
    print(f"  spectrum from {r['segs'][0]}/{r['segs'][1]} clean 4 s segments")
    print("  peaks: " + ", ".join(f"{hz:.1f} Hz" for hz, _ in r["peaks"]) + f"; alpha peak {r['alpha_peak']:.2f} Hz")
    if r["clip_pct"] > 1:
        print("  warning: >1% clipped -- electrode off/loose, or movement driving the Pill into its rails")
    if r["gaps"]:
        print(f"  warning: {r['gaps']} gaps -- serial lost data, recording not continuous")
    print(f"  -> {out}")
    if show:
        plt.show()
    plt.close(fig)
    return r


def synth(fs=250, seconds=60, seed=0):
    """10 Hz alpha 10 µV + 20 Hz beta 3 µV + 40 Hz gamma 2 µV + 50 Hz mains + drift + noise,
    in ADC µV as the firmware sends it, with a 1 s rail-clipped burst at 30 s."""
    rng = np.random.default_rng(seed)
    t = np.arange(fs * seconds) / fs
    eeg = (10 * np.sin(2 * np.pi * 10 * t) + 3 * np.sin(2 * np.pi * 20 * t) + 2 * np.sin(2 * np.pi * 40 * t)
           + 0.5 * rng.standard_normal(t.size))
    uv = eeg * GAIN + 200_000 * np.sin(2 * np.pi * 50 * t) + 300_000 * np.sin(2 * np.pi * 0.05 * t) + 70_000
    burst = (t >= 30) & (t < 31)
    uv[burst] = CLIP_HI_UV + 50_000
    return np.arange(t.size), np.round(t * 1000), np.round(uv), burst.astype(int)


def selftest():
    import tempfile
    sample, tms, uv, clip = synth()
    with tempfile.TemporaryDirectory() as d:
        csv = Path(d) / "s.csv"
        np.savetxt(csv, np.c_[sample, tms, uv, clip], fmt="%d", delimiter=",",
                   header="sample,time_ms,uv,clip", comments="")
        png = Path(d) / "s.png"
        r = report(csv, png, 50, (0.5, 70), GAIN, show=False)
        assert png.stat().st_size > 50_000
    hz = [p[0] for p in r["peaks"]]
    for want in (10, 20, 40):
        assert any(abs(h - want) < 0.5 for h in hz), (want, hz)
    assert abs(r["alpha_peak"] - 10) < 0.3, r["alpha_peak"]
    assert abs(r["clip_pct"] - 100 / 60) < 0.1, r["clip_pct"]
    assert abs(r["clip_longest_s"] - 1) < 0.01 and r["gaps"] == 0
    f, psd = r["f"], r["psd"]
    assert psd[np.argmin(abs(f - 50))] < 1e-2 * psd[np.argmin(abs(f - 10))], "mains not removed"   # 240 µV mains -> >50 dB down
    # 10 µV sine -> 50 µV² in alpha (band edges and the Tukey taper cost a little)
    assert 40 < r["powers"]["Alpha"] < 55, r["powers"]["Alpha"]
    assert 4 < r["powers"]["Beta"] < 5 and 1.7 < r["powers"]["Gamma"] < 2.2, r["powers"]   # 3 µV -> 4.5, 2 µV -> 2
    assert max(r["rel"], key=r["rel"].get) == "Alpha"
    print("selftest ok")


def main():
    p = argparse.ArgumentParser(description="EEG report image for an EXG-Final CSV.")
    p.add_argument("csv", nargs="*", type=Path)
    p.add_argument("--notch", type=float, default=50, help="mains Hz (50 or 60); its 2nd harmonic is notched too")
    p.add_argument("--band", type=float, nargs=2, default=(0.5, 70), metavar=("LO", "HI"),
                   help="bandpass Hz (default 0.5 70: keeps 30-45 Hz gamma flat; mains notched separately)")
    p.add_argument("--gain", type=float, default=GAIN, help=f"ADC uV per electrode uV (default {GAIN:g})")
    p.add_argument("--out", type=Path, help="output PNG (single input; default images/<name>.png)")
    p.add_argument("--show", action="store_true")
    p.add_argument("--selftest", action="store_true")
    a = p.parse_args()
    if a.selftest:
        return selftest()
    if not a.csv:
        p.error("give a CSV (or --selftest)")
    if a.out and len(a.csv) > 1:
        p.error("--out needs a single CSV")
    for path in a.csv:
        report(path, a.out or IMAGES / (path.stem + ".png"), a.notch, tuple(a.band), a.gain, a.show)


if __name__ == "__main__":
    main()
