#!/usr/bin/env python3
"""
analyzer.py -- basic post-analysis of a recording, compared with a public-dataset baseline.

Steps
  1. load the CSV from recorder.py (pin mV) and convert to input-referred microvolts
  2. flag clipped samples (ADC/amplifier at its limit)
  3. filter: notch at mains + harmonics, band-pass 0.5-45 Hz (zero-phase)
  4. FFT and Welch power spectrum; band powers (delta, theta, alpha, beta, gamma),
     using only 2-s epochs without clipping or large artifacts
  5. print the band powers next to the EEGMMIDB baseline (eyes open / eyes closed)
  6. save one figure: raw, filtered, FFT, band powers vs baseline

    python recorder/analyzer.py data/20261209_101500_eyes_closed.csv
    python recorder/analyzer.py data/run.csv --mains 60 --gain 3500
    python recorder/analyzer.py S001R02.edf --channel O1        # a dataset file
"""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.signal import butter, iirnotch, sosfiltfilt, tf2sos, welch

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "baseline" / "eegmmidb_baseline.json"

GAIN = 11000.0          # BioAmp EXG Pill v1.0b: INA x11, second stage x1000
DIVIDER = 0.5           # 10k/10k between Pill OUT and the ADC pin
CLIP_LO_MV, CLIP_HI_MV = 100.0, 2400.0
BANDS = [("delta", 0.5, 4), ("theta", 4, 8), ("alpha", 8, 13), ("beta", 13, 30), ("gamma", 30, 45)]
EPOCH_S = 2.0


# ----------------------------------------------------------------------------- loading
def load_csv(path, gain=GAIN, divider=DIVIDER):
    """recorder.py CSV -> (uV, fs, clipped mask)."""
    fs = 500.0
    with open(path) as f:
        first = f.readline()
    if first.startswith("#") and "fs=" in first:
        fs = float(first.split("fs=")[1].split()[0])
    mv = np.loadtxt(path, comments="#", skiprows=2 if first.startswith("#") else 1)
    clipped = (mv <= CLIP_LO_MV) | (mv >= CLIP_HI_MV)
    uv = (mv - np.median(mv)) / divider / gain * 1000.0
    return uv, fs, clipped


def load_edf(path, channel="O1"):
    """One channel of an EDF file (e.g. EEGMMIDB) -> (uV, fs, clipped mask)."""
    raw = Path(path).read_bytes()
    ns = int(raw[252:256])
    nrec, dur = int(raw[236:244]), float(raw[244:252])
    h = raw[256:256 + 256 * ns]

    def col(off, w):
        return [h[off * ns + i * w: off * ns + (i + 1) * w].decode("latin-1").strip() for i in range(ns)]

    labels = [x.strip(".").upper() for x in col(0, 16)]
    pmin, pmax, dmin, dmax = (np.array(col(o, 8), float) for o in (104, 112, 120, 128))
    nsamp = np.array(col(216, 8), int)
    data = np.frombuffer(raw[256 + 256 * ns:], "<i2")
    nrec = min(nrec, len(data) // nsamp.sum())
    data = data[: nrec * nsamp.sum()].reshape(nrec, -1)
    i = labels.index(channel.strip(".").upper())
    start = nsamp[:i].sum()
    d = data[:, start:start + nsamp[i]].ravel().astype(float)
    uv = (d - dmin[i]) * (pmax[i] - pmin[i]) / (dmax[i] - dmin[i]) + pmin[i]
    return uv - uv.mean(), nsamp[i] / dur, np.zeros(len(uv), bool)


def load(path, channel="O1", gain=GAIN, divider=DIVIDER):
    if str(path).lower().endswith(".edf"):
        return load_edf(path, channel)
    return load_csv(path, gain, divider)


# ---------------------------------------------------------------------------- filtering
def filter_eeg(uv, fs, mains=50.0, clipped=None, band=(0.5, 45.0)):
    """Notch mains + harmonics, then band-pass. Clipped samples are bridged first
    so the filter does not smear the saturation into clean data."""
    x = np.asarray(uv, float).copy()
    if clipped is not None and clipped.any() and not clipped.all():
        idx = np.arange(len(x))
        x[clipped] = np.interp(idx[clipped], idx[~clipped], x[~clipped])
    x -= x.mean()
    k = 1
    while k * mains < fs / 2 - 1:
        b, a = iirnotch(k * mains, k * mains / 2.0, fs=fs)      # 2 Hz wide
        x = sosfiltfilt(tf2sos(b, a), x)
        k += 1
    sos = butter(4, [band[0], min(band[1], 0.45 * fs)], "bandpass", fs=fs, output="sos")
    return sosfiltfilt(sos, x)


def clean_epochs(x, fs, clipped=None):
    """2-s epochs without clipping and with peak-to-peak < 4x median and < 500 uV."""
    n = int(EPOCH_S * fs)
    m = len(x) // n
    seg = x[: m * n].reshape(m, n)
    ptp = np.ptp(seg, axis=1)
    ok = (ptp <= 4 * np.median(ptp)) & (ptp <= 500)
    if clipped is not None:
        ok &= ~clipped[: m * n].reshape(m, n).any(axis=1)
    return seg[ok], m


def band_powers(x, fs, clipped=None):
    """Mean Welch PSD over clean epochs -> {band: (abs uV^2, rel %)}, freqs, psd, used, total."""
    good, total = clean_epochs(x, fs, clipped)
    if len(good) == 0:                       # nothing clean: use everything, but say so
        good, _ = clean_epochs(x, fs, None)
        print("WARNING: no clean epochs; band powers include artifacts/clipping.")
    f, p = welch(good, fs=fs, nperseg=len(good[0]) // 2, axis=-1)
    psd = p.mean(axis=0)
    trapz = getattr(np, "trapezoid", None) or np.trapz
    absp = {name: float(trapz(psd[(f >= lo) & (f < hi)], f[(f >= lo) & (f < hi)]))
            for name, lo, hi in BANDS}
    tot = sum(absp.values()) or 1.0
    return {k: (v, 100 * v / tot) for k, v in absp.items()}, f, psd, len(good), total


# ----------------------------------------------------------------------------- report
def load_baseline():
    return json.loads(BASELINE.read_text()) if BASELINE.exists() else None


def report(name, bp, used, total, clip_pct, hum_uv, base):
    print(f"\n{name}\nclean epochs {used}/{total}, clipped {clip_pct:.2f}% of samples, "
          f"mains hum before filtering {hum_uv:.2f} uV rms")
    hdr = f"{'band':<7}{'abs uV^2':>10}{'rel %':>8}"
    if base:
        hdr += "   baseline rel %: eyes open median [p10-p90] | eyes closed median [p10-p90]"
    print(hdr)
    for b, (absv, rel) in bp.items():
        line = f"{b:<7}{absv:10.2f}{rel:8.1f}"
        if base:
            eo, ec = base["eyes_open"][b], base["eyes_closed"][b]
            line += (f"   {eo['p50']:5.1f} [{eo['p10']:4.1f}-{eo['p90']:4.1f}]"
                     f"          | {ec['p50']:5.1f} [{ec['p10']:4.1f}-{ec['p90']:4.1f}]")
        print(line)
    if base:
        a = bp["alpha"][1]
        eo, ec = base["eyes_open"]["alpha"]["p50"], base["eyes_closed"]["alpha"]["p50"]
        closer = "eyes closed" if abs(a - ec) < abs(a - eo) else "eyes open"
        print(f"alpha {a:.1f}% is closer to the dataset's {closer} median "
              f"({eo:.1f}% open / {ec:.1f}% closed, n={base['n_subjects']} subjects)")
    if clip_pct > 0:
        print("Clipping found: re-seat electrodes, let the signal settle, or lower the Pill gain "
              "(docs/HARDWARE.md, section 3). Clipped epochs were left out.")
    if hum_uv > 10:
        print("High mains hum: unplug the laptop charger/HDMI, check the REF electrode.")


def hum_uv_rms(uv, fs, mains):
    f, p = welch(uv - np.mean(uv), fs=fs, nperseg=min(len(uv), int(4 * fs)))
    m = (f >= mains - 1) & (f <= mains + 1)
    return float(np.sqrt(np.sum(p[m]) * (f[1] - f[0]))) if mains < fs / 2 else 0.0


def plot(path, uv, filt, fs, clipped, bp, used, total, base, mains, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    blue, grey, red, ink2 = "#257de0", "#9c9c9c", "#dc3c3d", "#666666"
    c_eo, c_ec = "#f47230", "#00b894"
    t = np.arange(len(uv)) / fs
    fig, ax = plt.subplots(4, 1, figsize=(12, 13), gridspec_kw={"hspace": 0.5})
    fig.subplots_adjust(top=0.95)
    fig.suptitle(f"EXG analysis - {Path(path).name}", x=0.06, y=0.985, ha="left", fontsize=13)

    ax[0].plot(t, uv, color=grey, lw=0.6)
    if clipped.any():
        ax[0].plot(t[clipped], uv[clipped], ".", color=red, ms=3, label=f"clipped {100 * clipped.mean():.2f}%")
        ax[0].legend(frameon=False, fontsize=8, loc="upper right")
    ax[0].set(title="Raw (input-referred)", xlabel="time (s)", ylabel="µV")

    ax[1].plot(t, filt, color=blue, lw=0.6)
    lim = np.percentile(np.abs(filt), 99.5) * 1.3 + 1e-9
    ax[1].set_ylim(-lim, lim)
    ax[1].set(title=f"Filtered: {mains:g} Hz notch + harmonics, 0.5-45 Hz band-pass",
              xlabel="time (s)", ylabel="µV")

    for sig, col, lab in ((uv, grey, "raw"), (filt, blue, "filtered")):
        w = np.hanning(len(sig))
        amp = np.abs(np.fft.rfft((sig - sig.mean()) * w)) * 2 / w.sum()
        fr = np.fft.rfftfreq(len(sig), 1 / fs)
        ax[2].semilogy(fr[1:], amp[1:] + 1e-6, color=col, lw=0.6, label=lab)
    ax[2].set_xlim(0, min(fs / 2, 100))
    ax[2].set_ylim(bottom=1e-3)
    ax[2].legend(frameon=False, fontsize=8, loc="upper right")
    ax[2].set(title="FFT amplitude spectrum", xlabel="frequency (Hz)", ylabel="µV (peak)")

    names = list(bp)
    x = np.arange(len(names))
    ax[3].bar(x, [bp[n][1] for n in names], 0.5, color=blue, label="this recording")
    for i, n in enumerate(names):
        ax[3].text(i, bp[n][1] + 1.5, f"{bp[n][1]:.1f}%", ha="center", fontsize=8)
    if base:
        for off, key, col, lab in ((-0.33, "eyes_open", c_eo, "dataset eyes open"),
                                   (0.33, "eyes_closed", c_ec, "dataset eyes closed")):
            med = [base[key][n]["p50"] for n in names]
            lo = [base[key][n]["p50"] - base[key][n]["p10"] for n in names]
            hi = [base[key][n]["p90"] - base[key][n]["p50"] for n in names]
            ax[3].errorbar(x + off, med, yerr=[lo, hi], fmt="o", color=col, ms=6, capsize=3,
                           label=f"{lab} (median, p10-p90)")
    ax[3].set_xticks(x, names)
    ax[3].set(title=f"Relative band power ({used}/{total} clean epochs) vs EEGMMIDB baseline",
              ylabel="% of 0.5-45 Hz power")
    ax[3].legend(frameon=False, fontsize=8, loc="upper right")
    for a in ax:
        a.grid(True, color="#e6e6e6", lw=0.6)
        a.set_axisbelow(True)
        title = a.get_title()
        a.set_title("")
        a.set_title(title, loc="left", fontsize=10)
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
        a.tick_params(colors=ink2, labelsize=8)
    fig.savefig(out, dpi=120, bbox_inches="tight")
    print(f"figure: {out}")


def main():
    p = argparse.ArgumentParser(description="Filter, FFT and band powers vs dataset baseline")
    p.add_argument("file", type=Path, help="recorder.py CSV or an EDF file")
    p.add_argument("--channel", default="O1", help="EDF channel")
    p.add_argument("--mains", type=float, default=50.0)
    p.add_argument("--gain", type=float, default=GAIN)
    p.add_argument("--divider", type=float, default=DIVIDER)
    p.add_argument("--out", type=Path, help="figure path (default <file>.png)")
    a = p.parse_args()

    uv, fs, clipped = load(a.file, a.channel, a.gain, a.divider)
    filt = filter_eeg(uv, fs, a.mains, clipped)
    bp, f, psd, used, total = band_powers(filt, fs, clipped)
    base = load_baseline()
    report(str(a.file), bp, used, total, 100 * clipped.mean(), hum_uv_rms(uv, fs, a.mains), base)
    plot(a.file, uv, filt, fs, clipped, bp, used, total, base, a.mains,
         a.out or a.file.with_suffix(".png"))


if __name__ == "__main__":
    main()
