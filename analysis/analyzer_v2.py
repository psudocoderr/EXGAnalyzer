#!/usr/bin/env python3
"""
analyzer_v2.py -- offline EEG analysis for EXGAnalyzer recordings (CSV) and EDF files.

Pipeline (each step is explained where it is implemented):
  1. Load      CSV from recorder.py (elapsed_s, raw ADC value) or an EDF file.
  2. Clipping  Flag samples stuck at the ADC rails / channel extremes, on the RAW data.
  3. Mains     Find the power-line peak (50 or 60 Hz) and measure how strong it is.
  4. Filter    Zero-phase FIR: notch at mains (+ harmonics), optional extra band-stops,
               then band-pass (default 1-40 Hz). Optional average reference + ICA (EDF only).
  5. Artifacts Split into 1 s windows; flag clipping, flat line, excessive amplitude,
               and muscle (EMG) noise. Bad windows are shaded on every time plot.
  6. Spectra   Welch PSD (raw vs filtered vs artifact-free), single Hann-windowed FFT,
               spectrogram, and band powers (delta..gamma).
  7. Output    One PNG with five panels + a JSON summary next to it.

Usage:
    python analyzer_v2.py --file ../data/v7.5/eeg_session_20260908_143012.csv --fs 250
    python analyzer_v2.py --file S001R02.edf --channel O1 --reference average --ica
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib.pyplot as plt
import mne
import numpy as np
import pandas as pd
from scipy.signal import spectrogram, welch

mne.set_log_level("WARNING")

# ---------------------------------------------------------------- configuration
ADC_MAX_COUNTS = 4095          # 12-bit ADC: valid codes are 0..4095
ADC_VREF = 3.3                 # ADC full-scale voltage
CLIP_MIN_RUN = 3               # >= this many identical samples at an extreme = clipped
FLAT_MIN_SEC = 0.2             # an unchanged value for this long = disconnected / padding
ARTIFACT_WIN_SEC = 1.0         # artifact-scan window length
WELCH_SEG_SEC = 2.0            # Welch segment length -> 0.5 Hz frequency resolution
P2P_CEILING_UV = 800.0         # hard peak-to-peak ceiling for scalp EEG (uV); never brain signal
ROBUST_K = 5.0                 # robust z-score limit for relative (unitless) tests
BANDS = {                      # name: (low Hz, high Hz, colour)
    "Delta": (1.0, 4.0, "#ef4444"),
    "Theta": (4.0, 8.0, "#f97316"),
    "Alpha": (8.0, 13.0, "#22c55e"),
    "Beta": (13.0, 30.0, "#3b82f6"),
    "Gamma": (30.0, 45.0, "#8b5cf6"),
}
REASON_COLOURS = {"clip": "#dc2626", "flat": "#6b7280", "amplitude": "#f59e0b", "emg": "#a855f7"}


@dataclass
class Recording:
    raw: np.ndarray            # raw samples in native units (ADC counts or uV)
    signal: np.ndarray         # analysis signal (uV at scalp, or mV at ADC pin)
    fs: float
    unit: str                  # unit of `signal`
    raw_unit: str
    name: str
    scalp_referred: bool       # True -> absolute uV thresholds are meaningful
    clip_mask: np.ndarray
    rails: tuple[float, float] | None = None
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 1+2. loading and clipping
def long_runs(flags: np.ndarray, min_run: int) -> np.ndarray:
    """Keep only stretches of True that last at least `min_run` samples."""
    edges = np.flatnonzero(np.diff(np.r_[0, flags.astype(int), 0]))   # run starts/ends
    out = np.zeros(len(flags), bool)
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a >= min_run:
            out[a:b] = True
    return out


def clip_runs(x: np.ndarray, lo: float, hi: float, min_run: int) -> np.ndarray:
    """True where x sits at lo or hi for at least `min_run` consecutive samples."""
    return long_runs((x <= lo) | (x >= hi), min_run)


def load_csv(path: Path, fs_override: float | None, gain: float | None) -> Recording:
    df = pd.read_csv(path)
    t = df.iloc[:, 0].to_numpy(float)
    counts = df.iloc[:, 1].to_numpy(float)
    notes = []
    # Host timestamps are serial *arrival* times (bursty); the firmware samples on a timer,
    # so the samples are uniform. Use the firmware rate if given, else the average rate.
    fs = fs_override or (len(t) - 1) / (t[-1] - t[0])
    if fs_override is None:
        jitter = np.std(np.diff(t)) * fs
        notes.append(f"fs estimated from timestamps ({fs:.2f} Hz, jitter {jitter:.0%} of a sample); "
                     "pass --fs with the firmware rate for exact results")
    clip = clip_runs(counts, 0, ADC_MAX_COUNTS, 1)   # any sample on a rail is clipped
    volts = counts * ADC_VREF / ADC_MAX_COUNTS
    if gain:
        signal, unit, scalp = volts / gain * 1e6, "uV", True     # refer back to the electrodes
    else:
        signal, unit, scalp = volts * 1e3, "mV (ADC)", False     # amplifier gain unknown
        notes.append("no --gain given: amplitudes are at the ADC pin, artifact limits are relative")
    return Recording(counts, signal, fs, unit, "ADC counts", path.name, scalp, clip,
                     rails=(0, ADC_MAX_COUNTS), notes=notes)


def load_edf(path: Path, channel: str | None, reference: str, use_ica: bool) -> Recording:
    raw = mne.io.read_raw_edf(path, preload=True)
    raw.rename_channels(lambda n: n.strip(".").strip())          # EEGMMIDB pads names: 'Fp1.'
    raw.pick("eeg")
    names = {n.lower(): n for n in raw.ch_names}
    ch = names.get((channel or raw.ch_names[0]).lower())
    if ch is None:
        raise SystemExit(f"Channel {channel!r} not in file. Available: {', '.join(raw.ch_names)}")
    notes = []
    raw_uv = raw.get_data(picks=[ch])[0] * 1e6                   # MNE stores volts
    clip = clip_runs(raw_uv, raw_uv.min(), raw_uv.max(), CLIP_MIN_RUN)  # before any re-mixing

    if reference == "average" and len(raw.ch_names) >= 3:
        raw.set_eeg_reference("average", projection=False)
        notes.append("average reference applied")
    if use_ica and len(raw.ch_names) >= 3:
        notes.append(run_ica(raw))

    signal = raw.get_data(picks=[ch])[0] * 1e6
    return Recording(raw_uv, signal, raw.info["sfreq"], "uV", "uV", f"{path.name} [{ch}]",
                     True, clip, notes=notes)


def run_ica(raw: mne.io.BaseRaw) -> str:
    """Remove eye-blink/eye-movement components, using Fp1/Fp2 as the EOG proxy."""
    fit_copy = raw.copy().filter(l_freq=1.0, h_freq=None)        # ICA needs drift-free data
    n = min(15, len(raw.ch_names) - 1)
    ica = mne.preprocessing.ICA(n_components=n, method="infomax",
                                fit_params=dict(extended=True), random_state=42, max_iter="auto")
    ica.fit(fit_copy)
    eog_chs = [c for c in ("Fp1", "Fp2", "Fpz") if c in raw.ch_names]
    if not eog_chs:
        return "ICA fitted but no frontal channel to identify eye components; nothing removed"
    bad, _ = ica.find_bads_eog(raw, ch_name=eog_chs)
    ica.exclude = sorted(set(bad))
    ica.apply(raw)
    return f"ICA ({n} comps): removed eye components {ica.exclude or 'none found'}"


# ---------------------------------------------------------------- 3. mains detection
def psd(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    nper = min(len(x), int(WELCH_SEG_SEC * fs))
    return welch(x, fs, window="hann", nperseg=nper, noverlap=nper // 2, detrend="constant")


def line_stats(f: np.ndarray, p: np.ndarray, f0: float) -> dict:
    """Peak power at f0 vs the noise floor 2-6 Hz either side."""
    peak_band = np.abs(f - f0) <= 1.0
    floor_band = (np.abs(f - f0) >= 2.0) & (np.abs(f - f0) <= 6.0)
    peak, floor = p[peak_band].max(), np.median(p[floor_band])
    df = f[1] - f[0]
    excess = np.clip(p[peak_band] - floor, 0, None).sum() * df   # mains power above floor
    return {"peak": peak, "floor": floor,
            "prominence_db": 10 * np.log10(peak / floor),
            "share_of_total_pct": 100 * excess / (p.sum() * df)}


def detect_mains(x: np.ndarray, fs: float, choice: str) -> tuple[float | None, str]:
    if choice == "none":
        return None, "mains notch disabled"
    f, p = psd(x - np.mean(x), fs)
    cands = [50.0, 60.0] if choice == "auto" else [float(choice)]
    scored = [(line_stats(f, p, f0)["prominence_db"], f0) for f0 in cands if f0 + 6 < fs / 2]
    if not scored:
        return None, "mains frequency above Nyquist; no notch"
    prom, f0 = max(scored)
    if choice == "auto" and prom < 3.0:
        return 50.0, f"no clear mains peak (best {prom:.1f} dB); notching 50 Hz by default"
    return f0, f"mains {f0:.0f} Hz, {prom:.1f} dB above neighbouring floor"


# ---------------------------------------------------------------- 4. filtering
def apply_filters(x: np.ndarray, fs: float, mains: float | None, l_freq: float,
                  h_freq: float | None, bandstops: list[list[float]]) -> tuple[np.ndarray, np.ndarray]:
    """Returns (notch-only, fully filtered). All filters are zero-phase FIR (no time shift)."""
    x = x - np.median(x)                                         # remove DC offset
    notched = x
    if mains:
        harmonics = np.arange(mains, fs / 2 - 1, mains)          # 50, 100, ... below Nyquist
        notched = mne.filter.notch_filter(x, fs, harmonics, method="fir", phase="zero")
    out = notched
    for lo, hi in bandstops:                                     # l_freq > h_freq == band-stop
        out = mne.filter.filter_data(out, fs, l_freq=hi, h_freq=lo, method="fir", phase="zero")
    if h_freq is not None and h_freq >= 0.45 * fs:
        h_freq = None                                            # too close to Nyquist: high-pass only
    out = mne.filter.filter_data(out, fs, l_freq=l_freq, h_freq=h_freq, method="fir", phase="zero")
    return notched, out


# ---------------------------------------------------------------- 5. artifacts
def robust_limit(values: np.ndarray) -> float:
    med = np.median(values)
    return med + ROBUST_K * 1.4826 * np.median(np.abs(values - med))


def find_artifacts(rec: Recording, filt: np.ndarray, mains: float | None,
                   ceiling: float) -> tuple[list[dict], float]:
    w = int(ARTIFACT_WIN_SEC * rec.fs)
    starts = range(0, len(filt) - w // 2, w)        # keep a final window if >= half full
    p2p = np.array([np.ptp(filt[s:s + w]) for s in starts])
    raw_sd = np.array([np.std(rec.raw[s:s + w]) for s in starts])

    # EMG: share of power above 30 Hz (mains bins excluded) in the *raw* signal.
    freqs = np.fft.rfftfreq(w, 1 / rec.fs)
    hf = (freqs >= 30) & (freqs <= min(100, 0.9 * rec.fs / 2))
    if mains:
        for h in np.arange(mains, rec.fs / 2, mains):
            hf &= np.abs(freqs - h) > 2
    lf = (freqs >= 1) & (freqs < 30)
    ratios = []
    for s in starts:
        spec = np.abs(np.fft.rfft(rec.signal[s:s + w] - rec.signal[s:s + w].mean(), n=w)) ** 2  # n=w: the short final window still matches hf/lf
        ratios.append(np.log10(spec[hf].sum() / max(spec[lf].sum(), 1e-20)))
    ratios = np.array(ratios)

    # Amplitude: an outlier for THIS recording (robust z > 5), capped by an absolute ceiling
    # when the units are real scalp microvolts.
    amp_limit = robust_limit(p2p)
    if rec.scalp_referred:
        amp_limit = min(amp_limit, ceiling)
    emg_limit = robust_limit(ratios) if hf.any() else np.inf
    flat_limit = 0.01 * np.median(raw_sd)
    # Sample-level flat runs (value not changing at all), so a partly flat window is caught too.
    still = np.r_[False, np.diff(rec.raw) == 0]
    flat_mask = long_runs(still, int(FLAT_MIN_SEC * rec.fs))

    events = []
    for i, s in enumerate(starts):
        reasons = []
        if rec.clip_mask[s:s + w].any():
            reasons.append("clip")
        if raw_sd[i] <= flat_limit or flat_mask[s:s + w].any():
            reasons.append("flat")
        if p2p[i] > amp_limit:
            reasons.append("amplitude")
        if ratios[i] > emg_limit:
            reasons.append("emg")
        if reasons:
            events.append({"t0": s / rec.fs, "t1": min(s + w, len(filt)) / rec.fs,
                           "reasons": reasons})
    return events, amp_limit


def clean_welch(x: np.ndarray, fs: float, events: list[dict]):
    """Welch PSD over artifact-free stretches only, without gluing stretches together."""
    good = np.ones(len(x), bool)
    for e in events:
        good[int(e["t0"] * fs):int(e["t1"] * fs)] = False
    nper = int(WELCH_SEG_SEC * fs)
    total, count, f = None, 0, None
    edges = np.flatnonzero(np.diff(np.r_[0, good.astype(int), 0]))
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a < nper:
            continue
        f, p = welch(x[a:b], fs, window="hann", nperseg=nper, noverlap=nper // 2)
        n_seg = 1 + (b - a - nper) // (nper // 2)
        total = p * n_seg if total is None else total + p * n_seg
        count += n_seg
    return (f, total / count, count) if count else (None, None, 0)


# ---------------------------------------------------------------- 6. spectra + band power
def band_powers(f: np.ndarray, p: np.ndarray, h_freq: float | None) -> dict:
    top = min(h_freq or BANDS["Gamma"][1], BANDS["Gamma"][1])
    total_mask = (f >= BANDS["Delta"][0]) & (f <= top)
    total = np.trapezoid(p[total_mask], f[total_mask])
    out = {}
    for name, (lo, hi, _) in BANDS.items():
        m = (f >= lo) & (f <= min(hi, top))
        if m.sum() < 2:
            continue
        power = np.trapezoid(p[m], f[m])
        out[name] = {"power": float(power), "relative_pct": float(100 * power / total)}
    return out


def shade_artifacts(ax, events):
    for e in events:
        ax.axvspan(e["t0"], e["t1"], color=REASON_COLOURS[e["reasons"][0]], alpha=0.18, lw=0)


def make_figure(rec, filt, notched, mains, events, amp_limit, l_freq, h_freq, out_png):
    t = np.arange(len(rec.signal)) / rec.fs
    fmax = min(rec.fs / 2, 70.0)
    fig, axes = plt.subplots(5, 1, figsize=(14, 20))
    fig.suptitle(f"EEG analysis: {rec.name}  (fs = {rec.fs:.2f} Hz)", fontsize=14, y=0.995)

    # (a) raw with clipping
    ax = axes[0]
    ax.plot(t, rec.raw, color="#374151", lw=0.6)
    if rec.rails:
        for r in rec.rails:
            ax.axhline(r, color="#dc2626", ls=":", lw=1)
    if rec.clip_mask.any():
        ax.plot(t[rec.clip_mask], rec.raw[rec.clip_mask], "o", color="#dc2626", ms=2,
                label=f"clipped ({rec.clip_mask.mean():.2%} of samples)")
    shade_artifacts(ax, events)
    ax.set(title="Raw signal (clipped samples in red, artifact windows shaded)",
           xlabel="Time (s)", ylabel=rec.raw_unit, xlim=(0, t[-1]))
    handles = [plt.Rectangle((0, 0), 1, 1, color=c, alpha=0.3) for c in REASON_COLOURS.values()]
    ax.legend(handles + ax.get_legend_handles_labels()[0],
              [f"artifact: {r}" for r in REASON_COLOURS] + ax.get_legend_handles_labels()[1],
              loc="upper right", fontsize=8, ncol=5)

    # (b) filtered
    ax = axes[1]
    ax.plot(t, filt, color="#1d4ed8", lw=0.6)
    if np.isfinite(amp_limit):
        ax.axhline(amp_limit / 2, color="#f59e0b", ls="--", lw=0.8)
        ax.axhline(-amp_limit / 2, color="#f59e0b", ls="--", lw=0.8, label="amplitude limit (+/- p2p/2)")
        ax.legend(loc="upper right", fontsize=8)
    shade_artifacts(ax, events)
    band = f"{l_freq:g}-{h_freq:g} Hz" if h_freq else f">{l_freq:g} Hz"
    ax.set(title=f"Filtered: band-pass {band}" + (f" + {mains:g} Hz notch" if mains else ""),
           xlabel="Time (s)", ylabel=rec.unit, xlim=(0, t[-1]))

    # (c) Welch PSD: raw vs filtered vs clean, mains highlighted
    ax = axes[2]
    f_r, p_r = psd(rec.signal - np.median(rec.signal), rec.fs)
    f_f, p_f = psd(filt, rec.fs)
    f_c, p_c, n_seg = clean_welch(filt, rec.fs, events)
    ax.semilogy(f_r, p_r, color="#9ca3af", lw=1, label="raw")
    ax.semilogy(f_f, p_f, color="#1d4ed8", lw=1.2, label="filtered")
    if f_c is not None:
        ax.semilogy(f_c, p_c, color="#16a34a", lw=1.2, ls="--",
                    label=f"filtered, artifact-free ({n_seg} segments)")
    for name, (lo, hi, c) in BANDS.items():
        ax.axvspan(lo, hi, color=c, alpha=0.07)
        ax.text((lo + hi) / 2, 0.97, name, transform=ax.get_xaxis_transform(), ha="center",
                va="top", fontsize=8)
    mains_info = {}
    if mains:
        raw_s, notch_s, filt_s = (line_stats(f_r, p, mains) for p in
                                  (p_r, psd(notched, rec.fs)[1], p_f))
        mains_info = {
            "frequency_hz": mains,
            "raw_prominence_db": raw_s["prominence_db"],
            "raw_share_of_total_power_pct": raw_s["share_of_total_pct"],
            "attenuation_by_notch_db": 10 * np.log10(raw_s["peak"] / notch_s["peak"]),
            "attenuation_total_db": 10 * np.log10(raw_s["peak"] / filt_s["peak"]),
        }
        for h in np.arange(mains, rec.fs / 2, mains):
            ax.axvspan(h - 1, h + 1, color="#dc2626", alpha=0.25)
        ax.annotate(f"Mains {mains:g} Hz\nraw peak {raw_s['prominence_db']:.1f} dB above floor\n"
                    f"({raw_s['share_of_total_pct']:.2f}% of raw power)\n"
                    f"notch: -{mains_info['attenuation_by_notch_db']:.1f} dB\n"
                    f"notch+band-pass: -{mains_info['attenuation_total_db']:.1f} dB",
                    xy=(mains, raw_s["peak"]), xytext=(0.62, 0.62), textcoords="axes fraction",
                    fontsize=9, color="#991b1b", arrowprops=dict(arrowstyle="->", color="#991b1b"),
                    bbox=dict(boxstyle="round", fc="white", ec="#991b1b"))
    ax.set(title="Power spectral density (Welch, 2 s Hann segments, 50% overlap)",
           xlabel="Frequency (Hz)", ylabel=f"PSD ({rec.unit.split()[0]}²/Hz)", xlim=(0, fmax))
    ax.legend(loc="lower left", fontsize=8)
    ax.grid(True, which="both", alpha=0.2)

    # (d) single FFT with Hann window (amplitude spectrum)
    ax = axes[3]
    win = np.hanning(len(filt))
    amp = 2 * np.abs(np.fft.rfft(filt * win)) / win.sum()
    freqs = np.fft.rfftfreq(len(filt), 1 / rec.fs)
    ax.plot(freqs, amp, color="#111827", lw=0.7)
    for name, (lo, hi, c) in BANDS.items():
        ax.axvspan(lo, hi, color=c, alpha=0.07)
    ax.set(title="FFT amplitude spectrum of filtered signal (whole recording, Hann window)",
           xlabel="Frequency (Hz)", ylabel=f"Amplitude ({rec.unit.split()[0]})", xlim=(0, fmax))
    ax.grid(True, alpha=0.2)

    # (e) spectrogram with artifact strip
    ax = axes[4]
    nper = int(WELCH_SEG_SEC * rec.fs)
    sf, st, sp = spectrogram(filt, rec.fs, window="hann", nperseg=nper, noverlap=int(nper * 0.75))
    m = sf <= fmax
    db = 10 * np.log10(sp[m] + 1e-20)
    in_band = sf[m] <= (h_freq or fmax)                          # scale colours to the pass-band
    mesh = ax.pcolormesh(st, sf[m], db, shading="auto", cmap="magma",
                         vmin=np.percentile(db[in_band], 2), vmax=np.percentile(db[in_band], 99.5))
    fig.colorbar(mesh, ax=ax, label="Power (dB)", pad=0.01)
    for e in events:
        ax.axvspan(e["t0"], e["t1"], ymin=0.96, ymax=1.0, color=REASON_COLOURS[e["reasons"][0]])
    if mains:
        ax.axhline(mains, color="white", ls="--", lw=0.8)
    ax.set(title="Spectrogram of filtered signal (top strip = artifact windows, dashed = mains)",
           xlabel="Time (s)", ylabel="Frequency (Hz)", xlim=(0, t[-1]))

    fig.tight_layout()
    fig.savefig(out_png, dpi=150)
    return fig, mains_info, (f_c, p_c) if f_c is not None else (f_f, p_f)


# ---------------------------------------------------------------- 7. main
def main() -> None:
    ap = argparse.ArgumentParser(description="Offline EEG analysis (CSV from recorder.py, or EDF)")
    ap.add_argument("--file", type=Path, required=True, help="recording .csv or .edf")
    ap.add_argument("--channel", help="EDF channel name (default: first EEG channel)")
    ap.add_argument("--fs", type=float, help="CSV: true sampling rate from firmware (e.g. 250)")
    ap.add_argument("--gain", type=float, help="CSV: amplifier gain, to report scalp microvolts")
    ap.add_argument("--l-freq", type=float, default=1.0, help="band-pass low edge, Hz")
    ap.add_argument("--h-freq", type=float, default=40.0, help="band-pass high edge, Hz")
    ap.add_argument("--mains", choices=["auto", "50", "60", "none"], default="auto")
    ap.add_argument("--bandstop", nargs=2, type=float, action="append", default=[],
                    metavar=("LO", "HI"), help="extra band-stop, repeatable (e.g. 26 28)")
    ap.add_argument("--reference", choices=["none", "average"], default="none", help="EDF only")
    ap.add_argument("--ica", action="store_true", help="EDF only: remove eye artifacts via ICA")
    ap.add_argument("--p2p-limit", type=float, default=P2P_CEILING_UV,
                    help="hard peak-to-peak ceiling in uV (scalp units only)")
    ap.add_argument("--tmin", type=float, default=0.0)
    ap.add_argument("--tmax", type=float, default=None)
    ap.add_argument("--output", type=Path, help="PNG path (default: next to the input)")
    ap.add_argument("--no-show", action="store_true")
    args = ap.parse_args()

    if args.file.suffix.lower() == ".edf":
        rec = load_edf(args.file, args.channel, args.reference, args.ica)
    else:
        rec = load_csv(args.file, args.fs, args.gain)

    a, b = int(args.tmin * rec.fs), int(args.tmax * rec.fs) if args.tmax else len(rec.signal)
    rec.raw, rec.signal, rec.clip_mask = rec.raw[a:b], rec.signal[a:b], rec.clip_mask[a:b]

    mains, mains_msg = detect_mains(rec.signal, rec.fs, args.mains)
    notched, filt = apply_filters(rec.signal, rec.fs, mains, args.l_freq, args.h_freq, args.bandstop)
    events, amp_limit = find_artifacts(rec, filt, mains, args.p2p_limit)

    out_png = args.output or args.file.with_name(args.file.stem + "_analysis.png")
    fig, mains_info, (f_bp, p_bp) = make_figure(rec, filt, notched, mains, events, amp_limit,
                                                args.l_freq, args.h_freq, out_png)
    bands = band_powers(f_bp, p_bp, args.h_freq)

    n_win = len(range(0, len(filt) - int(ARTIFACT_WIN_SEC * rec.fs) // 2,
                      int(ARTIFACT_WIN_SEC * rec.fs)))
    summary = {
        "file": str(args.file), "channel": rec.name, "fs_hz": rec.fs,
        "duration_s": len(filt) / rec.fs, "unit": rec.unit, "notes": rec.notes,
        "mains": {"message": mains_msg, **mains_info},
        "clipping": {"samples": int(rec.clip_mask.sum()), "pct": 100 * float(rec.clip_mask.mean())},
        "artifacts": {"windows_flagged": len(events), "windows_total": n_win,
                      "amplitude_limit_p2p": float(amp_limit), "events": events},
        "band_power": bands,
    }
    out_json = out_png.with_suffix(".json")
    out_json.write_text(json.dumps(summary, indent=2, default=float))

    print(f"{rec.name}: {len(filt) / rec.fs:.1f} s at {rec.fs:.2f} Hz")
    for note in rec.notes:
        print(f"  note: {note}")
    print(f"  {mains_msg}")
    if mains_info:
        print(f"  mains attenuation: notch {mains_info['attenuation_by_notch_db']:.1f} dB, "
              f"total {mains_info['attenuation_total_db']:.1f} dB "
              f"(was {mains_info['raw_share_of_total_power_pct']:.2f}% of raw power)")
    print(f"  clipping: {summary['clipping']['samples']} samples ({summary['clipping']['pct']:.2f}%)")
    print(f"  artifacts: {len(events)}/{n_win} windows flagged "
          f"(amplitude limit {amp_limit:.1f} {rec.unit.split()[0]} p2p)")
    print("  band power (artifact-free Welch):")
    for name, v in bands.items():
        print(f"    {name:<6}{v['power']:>12.3g} {rec.unit.split()[0]}²   {v['relative_pct']:5.1f}%")
    print(f"Saved {out_png} and {out_json}")
    if not args.no_show and "agg" not in plt.get_backend().lower():
        plt.show()


if __name__ == "__main__":
    main()
