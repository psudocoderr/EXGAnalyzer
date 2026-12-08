"""
exg_dsp.py -- shared loading + signal processing for the EXGAnalyzer v8 tools.

Used by recorder.py (live quality check), analyzer.py (post analysis) and
validate_dataset.py / tests (validation). Pure numpy/scipy, no hardware.

Signal chain this module models (BioAmp EXG Pill v1.0b, see docs/HARDWARE.md):

    electrodes --(x11 INA)--(x1000 bandpass)--> Pill OUT (centred on VCC/2)
               --(resistor divider)--> ESP32 ADC pin --(firmware)--> pin_mV

So the input-referred (scalp) voltage is

    uV = (pin_mV - baseline_mV) / divider_ratio / gain * 1000
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.signal import butter, iirnotch, sosfiltfilt, tf2sos, welch, spectrogram

# ---------------------------------------------------------------------------
# Defaults (overridable from the recording header / command line)
# ---------------------------------------------------------------------------
_trapz = getattr(np, "trapezoid", None) or np.trapz  # numpy 1.x / 2.x

DEFAULT_GAIN = 11_000.0          # INA 11 x bandpass stage 1000 (schematic v1.0b)
DEFAULT_DIVIDER = 0.5            # 10k/10k divider between Pill OUT and ADC pin
DEFAULT_MAINS_HZ = 50.0
DEFAULT_BAND = (0.5, 45.0)       # analysis band-pass, Hz

EEG_BANDS: list[tuple[str, float, float]] = [
    ("delta", 0.5, 4.0),
    ("theta", 4.0, 8.0),
    ("alpha", 8.0, 13.0),
    ("beta", 13.0, 30.0),
    ("gamma", 30.0, 45.0),
]


# ---------------------------------------------------------------------------
# Data container
# ---------------------------------------------------------------------------
@dataclass
class Recording:
    """One single-channel recording in input-referred microvolts."""

    uv: np.ndarray                     # input-referred signal, µV (mean removed)
    fs: float                          # sampling rate, Hz
    source: str = ""
    meta: dict = field(default_factory=dict)
    clipped: np.ndarray | None = None  # bool mask, True where the ADC/amp saturated
    pin_mv: np.ndarray | None = None   # raw ADC pin voltage (v8 recordings only)
    dropped: int = 0                   # samples lost on the serial link (seq gaps)

    @property
    def duration_s(self) -> float:
        return len(self.uv) / self.fs

    @property
    def t(self) -> np.ndarray:
        return np.arange(len(self.uv)) / self.fs


# ---------------------------------------------------------------------------
# Conversion / clipping
# ---------------------------------------------------------------------------
def pin_mv_to_uv(pin_mv: np.ndarray, gain: float, divider: float,
                 baseline_mv: float | None = None) -> np.ndarray:
    """ADC pin millivolts -> input-referred microvolts (baseline removed)."""
    pin_mv = np.asarray(pin_mv, dtype=np.float64)
    if baseline_mv is None:
        baseline_mv = float(np.median(pin_mv))
    return (pin_mv - baseline_mv) / divider / gain * 1000.0


def clip_mask(pin_mv: np.ndarray, lo_mv: float, hi_mv: float, dilate: int = 2) -> np.ndarray:
    """True where the pin voltage is at/over a rail (+ `dilate` neighbours)."""
    pin_mv = np.asarray(pin_mv)
    m = (pin_mv <= lo_mv) | (pin_mv >= hi_mv)
    if dilate and m.any():
        k = np.ones(2 * dilate + 1, dtype=bool)
        m = np.convolve(m, k, mode="same") > 0
    return m


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------
def _parse_header_line(line: str, meta: dict) -> None:
    body = line.lstrip("#").strip()
    for tok in body.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            try:
                meta[k] = float(v)
            except ValueError:
                meta[k] = v


def load_csv(path: Path, gain: float | None = None, divider: float | None = None,
             fs: float | None = None) -> Recording:
    """Load a v8 recorder CSV (seq,host_s,pin_mV,live_uV with '# k=v' header)
    or a legacy v7/v7.5 CSV (elapsed_s,value with raw 12-bit ADC counts)."""
    path = Path(path)
    meta: dict = {}
    rows: list[list[str]] = []
    header: list[str] | None = None
    with open(path, newline="") as f:
        for line in f:
            if line.startswith("#"):
                _parse_header_line(line, meta)
                continue
            if header is None:
                header = [h.strip() for h in line.strip().split(",")]
                continue
            parts = line.strip().split(",")
            if len(parts) >= 2:
                rows.append(parts)
    if header is None or not rows:
        raise ValueError(f"{path}: no samples")

    if "pin_mV" in header:  # ---- v8 format
        i_seq, i_pin = header.index("seq"), header.index("pin_mV")
        seq = np.array([int(r[i_seq]) for r in rows], dtype=np.int64)
        pin = np.array([float(r[i_pin]) for r in rows], dtype=np.float64)
        fs = fs or float(meta.get("fs", 500.0))
        gain = gain or float(meta.get("gain", DEFAULT_GAIN))
        divider = divider or float(meta.get("divider", DEFAULT_DIVIDER))
        gaps = np.diff(seq) - 1
        dropped = int(gaps[gaps > 0].sum()) if len(seq) > 1 else 0
        if dropped:
            # Re-insert lost samples (hold last value) so the time axis stays exact.
            full = np.arange(seq[0], seq[-1] + 1)
            idx = np.searchsorted(seq, full, side="right") - 1
            pin = pin[idx]
        lo = float(meta.get("clip_lo_mV", 100.0))
        hi = float(meta.get("clip_hi_mV", 2400.0))
        clipped = clip_mask(pin, lo, hi)
        uv = pin_mv_to_uv(pin, gain, divider)
        meta.update(gain=gain, divider=divider, fs=fs, format="v8")
        return Recording(uv=uv, fs=fs, source=str(path), meta=meta, clipped=clipped,
                         pin_mv=pin, dropped=dropped)

    # ---- legacy v7/v7.5: elapsed_s,value (raw ADC counts, 3.3 V full scale)
    t = np.array([float(r[0]) for r in rows])
    counts = np.array([float(r[1]) for r in rows])
    fs = fs or (len(t) - 1) / (t[-1] - t[0])
    pin = counts / 4095.0 * 3300.0
    gain = gain or DEFAULT_GAIN
    divider = divider or 1.0
    clipped = clip_mask(counts, 5, 4090)
    meta.update(gain=gain, divider=divider, fs=fs, format="legacy-v7",
                note="fs estimated from host timestamps; legacy loop timing is not exact")
    return Recording(uv=pin_mv_to_uv(pin, gain, divider), fs=fs, source=str(path),
                     meta=meta, clipped=clipped, pin_mv=pin)


def read_edf(path: Path) -> tuple[list[str], list[float], list[np.ndarray]]:
    """Minimal EDF/EDF+ reader (no extra dependency). Returns labels, fs, physical signals."""
    path = Path(path)
    with open(path, "rb") as f:
        hdr = f.read(256)
        n_sig = int(hdr[252:256])
        n_rec = int(hdr[236:244])
        rec_dur = float(hdr[244:252])
        sh = f.read(256 * n_sig)

        def field_(offset: int, width: int) -> list[str]:
            base = offset * n_sig
            return [sh[base + i * width: base + (i + 1) * width].decode("latin-1").strip()
                    for i in range(n_sig)]

        labels = field_(0, 16)
        pmin = np.array(field_(104, 8), float)
        pmax = np.array(field_(112, 8), float)
        dmin = np.array(field_(120, 8), float)
        dmax = np.array(field_(128, 8), float)
        nsamp = np.array(field_(216, 8), int)
        raw = np.frombuffer(f.read(), dtype="<i2")
    rec_len = int(nsamp.sum())
    n_rec = min(n_rec if n_rec > 0 else len(raw) // rec_len, len(raw) // rec_len)
    data = raw[: n_rec * rec_len].reshape(n_rec, rec_len)
    scale = (pmax - pmin) / (dmax - dmin)
    sigs, fss, start = [], [], 0
    for i in range(n_sig):
        d = data[:, start:start + nsamp[i]].reshape(-1).astype(np.float64)
        sigs.append((d - dmin[i]) * scale[i] + pmin[i])
        fss.append(nsamp[i] / rec_dur)
        start += nsamp[i]
    return labels, fss, sigs


def load_edf(path: Path, channel: str) -> Recording:
    """Load one channel of an EDF file as a Recording (assumes physical unit µV)."""
    labels, fss, sigs = read_edf(path)
    norm = [lab.strip(".").upper() for lab in labels]
    want = channel.strip(".").upper()
    if want not in norm:
        raise KeyError(f"channel {channel!r} not in {labels}")
    i = norm.index(want)
    x = sigs[i] - np.mean(sigs[i])
    return Recording(uv=x, fs=fss[i], source=f"{path}:{labels[i]}",
                     meta={"format": "edf", "channel": labels[i]},
                     clipped=np.zeros(len(x), bool))


def load_any(path: Path, channel: str | None = None, **kw) -> Recording:
    path = Path(path)
    if path.suffix.lower() == ".edf":
        return load_edf(path, channel or "O1")
    return load_csv(path, **kw)


# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------
def notch_sos(fs: float, mains_hz: float = DEFAULT_MAINS_HZ, q: float = 25.0,
              harmonics: bool = True) -> np.ndarray | None:
    """Cascade of IIR notches at mains and its harmonics below Nyquist."""
    secs = []
    k = 1
    while k * mains_hz < fs / 2 - 1.0:
        b, a = iirnotch(k * mains_hz, q * k, fs=fs)   # constant ~2 Hz width per harmonic
        secs.append(tf2sos(b, a))
        if not harmonics:
            break
        k += 1
    return np.vstack(secs) if secs else None


def bandpass_sos(fs: float, lo: float, hi: float, order: int = 4) -> np.ndarray:
    hi = min(hi, 0.45 * fs)
    return butter(order, [lo, hi], btype="bandpass", fs=fs, output="sos")


def bridge_clipped(x: np.ndarray, clipped: np.ndarray | None) -> np.ndarray:
    """Linearly interpolate across clipped samples so filters don't smear the
    saturation step into neighbouring clean data. (Clipped epochs are still
    excluded from spectra by good_epochs.)"""
    x = np.asarray(x, float)
    if clipped is None or not clipped.any() or clipped.all():
        return x
    y = x.copy()
    idx = np.arange(len(x))
    y[clipped] = np.interp(idx[clipped], idx[~clipped], x[~clipped])
    return y


def preprocess(x: np.ndarray, fs: float, mains_hz: float | None = DEFAULT_MAINS_HZ,
               band: tuple[float, float] = DEFAULT_BAND) -> np.ndarray:
    """Zero-phase: remove mean, notch mains (+harmonics), band-pass."""
    y = np.asarray(x, float) - np.mean(x)
    if mains_hz:
        sos = notch_sos(fs, mains_hz)
        if sos is not None:
            y = sosfiltfilt(sos, y)
    return sosfiltfilt(bandpass_sos(fs, *band), y)


# ---------------------------------------------------------------------------
# Spectra / band powers
# ---------------------------------------------------------------------------
def amplitude_spectrum(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    """Single-sided Hann-windowed FFT amplitude spectrum (µV peak for a sine)."""
    x = np.asarray(x, float) - np.mean(x)
    w = np.hanning(len(x))
    spec = np.abs(np.fft.rfft(x * w)) * 2.0 / w.sum()
    return np.fft.rfftfreq(len(x), 1.0 / fs), spec


def good_epochs(x: np.ndarray, fs: float, epoch_s: float = 2.0,
                clipped: np.ndarray | None = None, ptp_max_uv: float | None = 500.0,
                rel_factor: float = 4.0) -> np.ndarray:
    """Indices of non-overlapping epochs free of clipping and gross artifacts.

    An epoch is rejected if it contains a clipped sample, if its peak-to-peak
    exceeds `ptp_max_uv` (hard cap), or if it exceeds `rel_factor` x the median
    epoch peak-to-peak (robust, adapts to each person's signal amplitude).
    """
    n = int(epoch_s * fs)
    n_ep = len(x) // n
    if n_ep == 0:
        return np.array([], dtype=int)
    segs = np.asarray(x[: n_ep * n]).reshape(n_ep, n)
    ptp = np.ptp(segs, axis=1)
    ok = ptp <= rel_factor * np.median(ptp)
    if ptp_max_uv is not None:
        ok &= ptp <= ptp_max_uv
    if clipped is not None:
        ok &= ~np.asarray(clipped[: n_ep * n]).reshape(n_ep, n).any(axis=1)
    return np.flatnonzero(ok)


def psd_welch(x: np.ndarray, fs: float, epoch_s: float = 2.0,
              epochs: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Welch PSD (µV²/Hz). If `epochs` is given, average only those epochs."""
    nper = int(epoch_s * fs)
    if epochs is None:
        nper = min(nper, len(x))
        return welch(x, fs=fs, nperseg=nper, noverlap=nper // 2, detrend="constant")
    if len(epochs) == 0:
        raise ValueError("no clean epochs to compute a spectrum from")
    psds = []
    for e in epochs:
        f, p = welch(x[e * nper:(e + 1) * nper], fs=fs, nperseg=nper // 2,
                     noverlap=nper // 4, detrend="constant")
        psds.append(p)
    return f, np.mean(psds, axis=0)


def band_powers(f: np.ndarray, psd: np.ndarray,
                bands: list[tuple[str, float, float]] = EEG_BANDS) -> dict[str, dict[str, float]]:
    """Absolute (µV²) and relative (% of the summed bands) power per band."""
    out: dict[str, dict[str, float]] = {}
    for name, lo, hi in bands:
        m = (f >= lo) & (f < hi)
        out[name] = {"abs_uv2": float(_trapz(psd[m], f[m])) if m.sum() > 1 else 0.0}
    total = sum(v["abs_uv2"] for v in out.values()) or 1.0
    for v in out.values():
        v["rel_pct"] = 100.0 * v["abs_uv2"] / total
    for name, lo, hi in bands:
        out[name]["range_hz"] = [lo, hi]
    return out


def line_amplitude_uv(x: np.ndarray, fs: float, f0: float, half_bw: float = 1.0) -> float:
    """RMS amplitude (µV) of the component within f0 ± half_bw (e.g. mains hum)."""
    if f0 >= fs / 2:
        return 0.0
    nper = min(len(x), int(4 * fs))
    f, p = welch(x, fs=fs, nperseg=nper, detrend="constant")
    m = (f >= f0 - half_bw) & (f <= f0 + half_bw)
    return float(np.sqrt(_trapz(p[m], f[m]))) if m.sum() > 1 else 0.0


def quality_report(rec: Recording, mains_hz: float = DEFAULT_MAINS_HZ) -> dict:
    """Numbers that tell you whether a recording is usable."""
    x = rec.uv
    filt = preprocess(x, rec.fs, mains_hz)
    hum = line_amplitude_uv(x, rec.fs, mains_hz)
    rep = {
        "samples": int(len(x)),
        "duration_s": round(rec.duration_s, 2),
        "fs_hz": rec.fs,
        "dropped_samples": rec.dropped,
        "clipped_pct": round(100.0 * float(rec.clipped.mean()), 3) if rec.clipped is not None else 0.0,
        "mains_hum_uv_rms": round(hum, 3),
        "raw_rms_uv": round(float(np.std(x)), 3),
        "filtered_rms_uv": round(float(np.std(filt)), 3),
        "hum_residual_uv_rms": round(line_amplitude_uv(filt, rec.fs, mains_hz), 4),
    }
    if rec.pin_mv is not None:
        lo = float(rec.meta.get("clip_lo_mV", 100.0))
        hi = float(rec.meta.get("clip_hi_mV", 2400.0))
        rep["pin_min_mV"] = round(float(rec.pin_mv.min()), 1)
        rep["pin_max_mV"] = round(float(rec.pin_mv.max()), 1)
        rep["pin_median_mV"] = round(float(np.median(rec.pin_mv)), 1)
        span = hi - lo
        used = (rec.pin_mv.max() - rec.pin_mv.min()) / span if span > 0 else 0
        rep["adc_range_used_pct"] = round(100.0 * used, 1)
    return rep


def spectrogram_db(x: np.ndarray, fs: float, win_s: float = 2.0):
    nper = min(len(x), int(win_s * fs))
    f, t, s = spectrogram(x, fs=fs, nperseg=nper, noverlap=int(nper * 0.75))
    return f, t, 10 * np.log10(s + 1e-12)


def save_json(obj: dict, path: Path) -> None:
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)


def quality_hints(rep: dict, mid_expect_mv: float = 1250.0) -> list[str]:
    """Plain-language advice from a quality_report() dict."""
    hints: list[str] = []
    if rep.get("clipped_pct", 0) > 0:
        hints.append(f"CLIPPING in {rep['clipped_pct']}% of samples: re-seat electrodes / re-gel, "
                     "wait for the signal to settle, or lower the Pill gain (docs/HARDWARE.md section 3).")
    med = rep.get("pin_median_mV")
    if med is not None and abs(med - mid_expect_mv) > 250:
        hints.append(f"Idle level {med:.0f} mV is far from the expected {mid_expect_mv:.0f} mV: "
                     "power the Pill from 5V (not 3V3) and check the 10k/10k divider.")
    if rep.get("adc_range_used_pct", 0) > 80:
        hints.append("Signal uses >80% of the ADC range: close to clipping (movement? loose electrode?).")
    hum = rep.get("mains_hum_uv_rms", 0)
    if hum > 10:
        hints.append(f"Mains hum {hum:.1f} uV rms is high: unplug the laptop charger, HDMI/Ethernet and "
                     "USB hubs; check the REF electrode; twist/shorten the electrode leads.")
    elif hum > 2:
        hints.append(f"Mains hum {hum:.1f} uV rms: acceptable (the notch removes it), lower is better.")
    if rep.get("dropped_samples", 0) > 0:
        hints.append(f"{rep['dropped_samples']} samples lost on USB: use a direct port / shorter cable, "
                     "close other serial programs.")
    if rep.get("filtered_rms_uv", 0) > 100:
        hints.append("Filtered signal >100 uV rms: likely artifacts (movement, jaw clench, bad contact).")
    if rep.get("filtered_rms_uv", 1) < 0.5:
        hints.append("Filtered signal <0.5 uV rms: electrodes disconnected or input shorted?")
    if not hints:
        hints.append("Signal quality OK.")
    return hints
