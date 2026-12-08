#!/usr/bin/env python3
"""
analyzer.py -- offline analysis of a recording (or of a public EEG dataset file).

Prints a quality report and the EEG band powers, and saves one figure with:
  1. raw signal (input-referred uV, clipped samples marked)
  2. filtered signal (mains notch + harmonics, 0.5-45 Hz band-pass, zero-phase)
  3. FFT amplitude spectrum, raw vs filtered
  4. Welch power spectral density, raw vs filtered, with the EEG bands
  5. relative band power (delta/theta/alpha/beta/gamma)
  6. spectrogram of the filtered signal

Usage:
    python recorder/analyzer.py data/v8/20261208_101500_eyes_closed.csv
    python recorder/analyzer.py data/v8/run.csv --mains 60 --no-show
    python recorder/analyzer.py S001R02.edf --channel O1 --mains 60     # EDF datasets
    python recorder/analyzer.py old_v75_session.csv --divider 1         # legacy CSV
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exg_dsp as dsp  # noqa: E402

# Palette (dataviz reference palette): identity by job, not by taste.
C_FILT = "#257de0"     # filtered signal (series 1)
C_RAW = "#9c9c9c"      # raw signal (recessive)
C_CLIP = "#dc3c3d"     # status: critical
C_INK = "#191919"
C_INK2 = "#666666"
C_GRID = "#e6e6e6"


def analyze(rec: dsp.Recording, mains: float, band: tuple[float, float],
            epoch_s: float, ptp_max: float | None) -> dict:
    filt = dsp.preprocess(dsp.bridge_clipped(rec.uv, rec.clipped), rec.fs, mains, band)
    epochs = dsp.good_epochs(filt, rec.fs, epoch_s, rec.clipped, ptp_max)
    n_ep = int(len(filt) // int(epoch_s * rec.fs))
    if len(epochs) == 0:
        print(f"[warn] all {n_ep} epochs rejected (clipping or >{ptp_max} uV p-p); "
              "using the whole recording for the spectrum.")
        f, psd = dsp.psd_welch(filt, rec.fs, epoch_s)
    else:
        f, psd = dsp.psd_welch(filt, rec.fs, epoch_s, epochs)
    bp = dsp.band_powers(f, psd)
    q = dsp.quality_report(rec, mains)
    peak_mask = (f >= 7) & (f <= 14)
    return {
        "source": rec.source,
        "quality": q,
        "epochs_total": n_ep,
        "epochs_used": int(len(epochs)),
        "band_powers": bp,
        "alpha_peak_hz": float(f[peak_mask][np.argmax(psd[peak_mask])]) if peak_mask.any() else None,
        "_filt": filt, "_f": f, "_psd": psd,
    }


def print_report(res: dict, mains: float) -> None:
    q = res["quality"]
    print(f"\n=== {res['source']}")
    print(f"duration {q['duration_s']} s @ {q['fs_hz']:.1f} Hz, lost samples {q['dropped_samples']}, "
          f"clipped {q['clipped_pct']}%")
    if "pin_median_mV" in q:
        print(f"ADC pin: median {q['pin_median_mV']} mV, range {q['pin_min_mV']}-{q['pin_max_mV']} mV "
              f"({q['adc_range_used_pct']}% of usable span)")
    print(f"mains {mains:.0f} Hz hum: {q['mains_hum_uv_rms']} uV rms raw -> "
          f"{q['hum_residual_uv_rms']} uV rms after filtering")
    print(f"rms: raw {q['raw_rms_uv']} uV, filtered {q['filtered_rms_uv']} uV; "
          f"clean epochs {res['epochs_used']}/{res['epochs_total']}")
    print("\nband      range (Hz)    abs (uV^2)   rel (%)")
    for name, v in res["band_powers"].items():
        lo, hi = v["range_hz"]
        print(f"{name:<8} {lo:5.1f}-{hi:<5.1f}  {v['abs_uv2']:12.3f}  {v['rel_pct']:7.1f}")
    if res["alpha_peak_hz"]:
        print(f"peak frequency in 7-14 Hz: {res['alpha_peak_hz']:.2f} Hz")
    print("\nadvice:")
    for h in dsp.quality_hints(q, float(res.get("mid_expect_mv", 1250.0))):
        print("  - " + h)


def _style(ax, title: str, xlabel: str, ylabel: str) -> None:
    ax.set_title(title, loc="left", fontsize=10, color=C_INK)
    ax.set_xlabel(xlabel, fontsize=9, color=C_INK2)
    ax.set_ylabel(ylabel, fontsize=9, color=C_INK2)
    ax.tick_params(colors=C_INK2, labelsize=8)
    ax.grid(True, color=C_GRID, linewidth=0.6)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color("#bdbdbd")


def plot(rec: dsp.Recording, res: dict, mains: float, band: tuple[float, float],
         out_png: Path, show: bool) -> None:
    import matplotlib
    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    filt, f, psd = res["_filt"], res["_f"], res["_psd"]
    t = rec.t
    fig = plt.figure(figsize=(14, 13))
    gs = fig.add_gridspec(4, 2, height_ratios=[1, 1, 1.1, 1.1], hspace=0.55, wspace=0.22,
                          top=0.95, bottom=0.04)
    fig.suptitle(f"EXG analysis - {Path(rec.source).name}", x=0.06, y=0.99, ha="left",
                 fontsize=13, color=C_INK)

    # 1. raw
    ax = fig.add_subplot(gs[0, :])
    ax.plot(t, rec.uv, color=C_RAW, linewidth=0.6)
    if rec.clipped is not None and rec.clipped.any():
        ax.plot(t[rec.clipped], rec.uv[rec.clipped], ".", color=C_CLIP, markersize=3,
                label=f"clipped ({100 * rec.clipped.mean():.2f}%)")
        ax.legend(loc="upper right", fontsize=8, frameon=False)
    _style(ax, "Raw signal (input-referred, mean removed)", "time (s)", "µV")

    # 2. filtered
    ax = fig.add_subplot(gs[1, :])
    ax.plot(t, filt, color=C_FILT, linewidth=0.6)
    lim = np.percentile(np.abs(filt), 99.5) * 1.3 + 1e-9
    ax.set_ylim(-lim, lim)
    _style(ax, f"Filtered: {mains:.0f} Hz notch + harmonics, {band[0]}-{band[1]} Hz band-pass "
               "(zero-phase)", "time (s)", "µV")

    # 3. FFT amplitude spectrum
    ax = fig.add_subplot(gs[2, 0])
    fr, ar = dsp.amplitude_spectrum(rec.uv, rec.fs)
    ff, af = dsp.amplitude_spectrum(filt, rec.fs)
    ax.semilogy(fr[1:], ar[1:] + 1e-6, color=C_RAW, linewidth=0.6, label="raw")
    ax.semilogy(ff[1:], af[1:] + 1e-6, color=C_FILT, linewidth=0.6, label="filtered")
    k = 1
    while k * mains < rec.fs / 2:
        ax.axvline(k * mains, color=C_INK2, linestyle=":", linewidth=0.8)
        k += 1
    ax.set_xlim(0, rec.fs / 2)
    ax.set_ylim(bottom=max(1e-4, af[1:].max() * 1e-5))
    ax.legend(loc="upper right", fontsize=8, frameon=False)
    _style(ax, "FFT amplitude spectrum (dotted: mains harmonics)", "frequency (Hz)", "µV (peak)")

    # 4. Welch PSD
    ax = fig.add_subplot(gs[2, 1])
    nper = min(len(rec.uv), int(2 * rec.fs))
    from scipy.signal import welch
    fw, pw = welch(rec.uv, fs=rec.fs, nperseg=nper)
    ax.semilogy(fw, pw + 1e-9, color=C_RAW, linewidth=1.0, label="raw")
    ax.semilogy(f, psd + 1e-9, color=C_FILT, linewidth=1.5, label="filtered (clean epochs)")
    for i, (name, lo, hi) in enumerate(dsp.EEG_BANDS):
        if i % 2 == 0:
            ax.axvspan(lo, hi, color="#f2f2f2", zorder=0)
        ax.text((lo + hi) / 2, 1.005, name[0].upper() + name[1:3], transform=ax.get_xaxis_transform(),
                ha="center", va="bottom", fontsize=7, color=C_INK2)
    ax.set_xlim(0, min(60, rec.fs / 2))
    m = f <= 60
    ax.set_ylim(max(psd[m].min() * 0.3, 1e-6), max(pw[fw <= 60].max(), psd[m].max()) * 3)
    ax.legend(loc="upper right", fontsize=8, frameon=False)
    _style(ax, "Power spectral density (Welch)", "frequency (Hz)", "µV²/Hz")
    ax.set_title(ax.get_title(loc="left"), loc="left", fontsize=10, color=C_INK, pad=16)

    # 5. band powers
    ax = fig.add_subplot(gs[3, 0])
    names = list(res["band_powers"])
    rel = [res["band_powers"][n]["rel_pct"] for n in names]
    absv = [res["band_powers"][n]["abs_uv2"] for n in names]
    bars = ax.bar(names, rel, color=C_FILT, width=0.6)
    for b, r, a in zip(bars, rel, absv):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{r:.1f}%\n{a:.1f} µV²",
                ha="center", va="bottom", fontsize=8, color=C_INK)
    ax.set_ylim(0, max(rel) * 1.3 + 5)
    _style(ax, f"Relative band power ({res['epochs_used']}/{res['epochs_total']} clean epochs)",
           "", "% of 0.5-45 Hz power")
    ax.grid(axis="x", visible=False)
    ax.set_axisbelow(True)

    # 6. spectrogram
    ax = fig.add_subplot(gs[3, 1])
    sf, st, sdb = dsp.spectrogram_db(filt, rec.fs)
    sm = sf <= 50
    vmax = np.percentile(sdb[sm], 99)
    mesh = ax.pcolormesh(st, sf[sm], sdb[sm], shading="auto", cmap="Blues",
                         vmin=vmax - 40, vmax=vmax)
    cb = fig.colorbar(mesh, ax=ax, pad=0.01)
    cb.set_label("dB (µV²/Hz)", fontsize=8, color=C_INK2)
    cb.ax.tick_params(labelsize=7, colors=C_INK2)
    _style(ax, "Spectrogram (filtered)", "time (s)", "frequency (Hz)")
    ax.grid(False)

    fig.savefig(out_png, dpi=130, bbox_inches="tight")
    print(f"\nSaved figure {out_png.resolve()}")
    if show:
        plt.show()
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description="Post-analysis: raw, filtered, FFT, PSD, band powers")
    p.add_argument("file", type=Path, help="recorder CSV (v8 or legacy v7.5) or EDF file")
    p.add_argument("--channel", default="O1", help="EDF channel (default O1)")
    p.add_argument("--mains", type=float, default=None, help="mains Hz (default: from file, else 50)")
    p.add_argument("--band", type=float, nargs=2, default=dsp.DEFAULT_BAND, metavar=("LO", "HI"))
    p.add_argument("--gain", type=float, help="override amplifier gain (default from file / 11000)")
    p.add_argument("--divider", type=float, help="override divider ratio (default from file / 0.5)")
    p.add_argument("--epoch", type=float, default=2.0, help="epoch length for PSD / rejection (s)")
    p.add_argument("--ptp-max", type=float, default=500.0,
                   help="hard cap: reject epochs with filtered peak-to-peak above this (uV); 0 = off.\n"
                        "Epochs > 4x the median peak-to-peak are rejected as well.")
    p.add_argument("--out", type=Path, help="figure path (default: <file>.png)")
    p.add_argument("--no-show", action="store_true", help="save the figure without opening a window")
    a = p.parse_args()

    if a.file.suffix.lower() == ".edf":
        rec = dsp.load_edf(a.file, a.channel)
    else:
        rec = dsp.load_csv(a.file, gain=a.gain, divider=a.divider)
    mains = a.mains or float(rec.meta.get("mains", dsp.DEFAULT_MAINS_HZ))
    band = (float(a.band[0]), float(a.band[1]))
    res = analyze(rec, mains, band, a.epoch, a.ptp_max or None)
    res["mid_expect_mv"] = 2500.0 * float(rec.meta.get("divider", dsp.DEFAULT_DIVIDER))
    print_report(res, mains)

    stem = a.file.with_suffix("") if a.file.suffix.lower() != ".edf" else \
        a.file.with_name(f"{a.file.stem}_{a.channel}")
    out_png = a.out or stem.with_suffix(".png")
    summary = {k: v for k, v in res.items() if not k.startswith("_")}
    dsp.save_json(summary, out_png.with_suffix(".json"))
    plot(rec, res, mains, band, out_png, show=not a.no_show)


if __name__ == "__main__":
    main()
