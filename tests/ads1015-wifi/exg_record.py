#!/usr/bin/env python3
"""Record EXG-Final over USB serial, optionally with a live dashboard.

  python3 exg_record.py                       /dev/ttyUSB0 until Ctrl-C -> recordings/exg_<date>_<time>.csv
  python3 exg_record.py -t 120 --live         2 minutes with live raw / filtered / PSD / spectrogram / bands
  python3 exg_record.py /dev/ttyUSB1 --notch 60
  python3 exg_record.py --selftest

Board sends "=idx,uV,clip" at 250 Hz (460800 baud) and "# ..." status lines (echoed here).
Then: python3 exg_analyse.py recordings/exg_<...>.csv
"""
import argparse
import collections
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import exg_analyse as ea

HERE = Path(__file__).resolve().parent
BAUD = 460800
FS = 250
LIVE_S = 60


def parse(line):
    """b'=12,-3456,0\\n' -> (12, -3456, 0); anything else -> None."""
    if not line.startswith(b"="):
        return None
    try:
        i, uv, c = map(int, line[1:].split(b","))
    except ValueError:
        return None   # partial / corrupted line
    return i, uv, c


class Recorder:
    """Board index -> continuous sample numbers; counts gaps (lost lines) and board resets."""

    def __init__(self, out):
        self.f = open(out, "w")
        self.f.write("sample,time_ms,uv,clip\n")
        self.n = self.last = None
        self.gaps = self.resets = self.rows = 0
        self.live = collections.deque(maxlen=LIVE_S * FS)   # (uv, clip) for the dashboard
        self.lock = threading.Lock()

    def add(self, i, uv, c):
        if self.last is None:
            self.n = 0
        elif i == self.last + 1:
            self.n += 1
        elif i > self.last:
            self.gaps += 1
            self.n += i - self.last   # keep the time axis true across lost lines
        else:
            self.resets += 1          # board rebooted: index restarted
            self.n += 1
        self.last = i
        self.f.write(f"{self.n},{self.n * 1000 // FS},{uv},{c}\n")
        self.rows += 1
        with self.lock:
            self.live.append((uv, c))

    def close(self):
        self.f.close()


def read_serial(port, rec, stop, seconds):
    import serial
    s = serial.Serial(port, BAUD, timeout=2)
    s.reset_input_buffer()
    try:
        while not stop.is_set() and (seconds is None or rec.rows < seconds * FS):
            line = s.readline()
            if not line:
                print("no data for 2 s: board running EXG-Final? reset it?", file=sys.stderr)
                continue
            if line.startswith(b"#"):
                print(line.decode(errors="replace").rstrip(), file=sys.stderr)
                continue
            p = parse(line)
            if p:
                rec.add(*p)
                if rec.rows % (10 * FS) == 0:
                    rec.f.flush()
    finally:
        s.close()
        stop.set()


def live(rec, stop, notch, gain):
    """Matplotlib dashboard, refreshed twice a second. Filtering is causal (sosfilt with state), like the phone."""
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation
    from scipy.signal import butter, iirnotch, sosfilt, sosfilt_zi, spectrogram, tf2sos

    sos = np.vstack([tf2sos(*iirnotch(notch, 30, fs=FS)), tf2sos(*iirnotch(2 * notch, 30, fs=FS)),
                     butter(4, [0.5, 70], btype="bandpass", fs=FS, output="sos")])
    st = {"zi": None, "seen": 0, "filt": collections.deque(maxlen=LIVE_S * FS)}

    fig = plt.figure(figsize=(14, 9), layout="constrained")
    g = fig.add_gridspec(3, 2)
    ax_raw, ax_f = fig.add_subplot(g[0, :]), fig.add_subplot(g[1, :])
    ax_psd, ax_spec = fig.add_subplot(g[2, 0]), fig.add_subplot(g[2, 1])
    fig.canvas.mpl_connect("close_event", lambda _: stop.set())

    def update(_):
        with rec.lock:
            data = np.array(rec.live) if rec.live else np.zeros((0, 2))
            total = rec.rows
        if len(data) < 2 * FS:
            return
        new = min(total - st["seen"], len(data))
        st["seen"] = total
        x = data[-new:, 0] / gain
        if st["zi"] is None:
            st["zi"] = sosfilt_zi(sos) * x[0]
        y, st["zi"] = sosfilt(sos, x, zi=st["zi"])
        st["filt"].extend(y)
        filt = np.array(st["filt"])
        n8 = min(8 * FS, len(filt))
        t = np.arange(-n8, 0) / FS
        uv, clip = data[-n8:, 0], data[-n8:, 1] > 0
        clip = ea.clip_mask(uv, clip)
        y8 = filt[-n8:]

        ax_raw.cla()
        ax_raw.plot(t, uv / 1000, color="#4b5563", lw=0.6)
        ax_raw.scatter(t[clip], uv[clip] / 1000, s=4, color="#ef4444")
        for lim in (ea.CLIP_HI_UV, ea.CLIP_LO_UV):
            ax_raw.axhline(lim / 1000, color="#b91c1c", ls="--", lw=0.8)
        ax_raw.set_ylim(-2100, 2100)
        c4 = 100 * clip[-4 * FS:].mean()
        ax_raw.set_title(f"Raw mV at ADC  ·  clipped (last 4 s) {c4:.1f}%  ·  gaps {rec.gaps}  ·  "
                         f"{total / FS:.0f} s recorded", loc="left", color="#b91c1c" if c4 > 1 else "black")

        ax_f.cla()
        ax_f.plot(t, y8, color="#111827", lw=0.6)
        art = np.abs(y8) > ea.ART_UV
        ax_f.fill_between(t, 0, 1, where=art | clip, transform=ax_f.get_xaxis_transform(), color="#f59e0b", alpha=0.3)
        lim = max(20, np.percentile(np.abs(y8), 99) * 1.3)
        ax_f.set_ylim(-lim, lim)
        ax_f.set_title(f"Filtered µV at electrode (notch {notch:g}/{2 * notch:g}, 0.5-70 Hz, causal)  ·  "
                       f"orange = clip / >{ea.ART_UV} µV", loc="left")

        if len(filt) >= 8 * FS:
            bad = np.abs(y8) > ea.ART_UV
            f, psd, used, nseg = ea.psd_welch(y8, FS, bad | clip)
            p = ea.band_powers(f, psd)
            tot = sum(p.values()) or 1
            k = f <= 60
            ax_psd.cla()
            for (name, (lo, hi)), col in zip(ea.BANDS.items(), ea.BAND_COLORS):
                ax_psd.axvspan(lo, hi, color=col, lw=0)
                ax_psd.text((lo + hi) / 2, 0.98, f"{name}\n{p[name]:.2g}\n{100 * p[name] / tot:.0f}%",
                            transform=ax_psd.get_xaxis_transform(), ha="center", va="top", fontsize=7)
            ax_psd.semilogy(f[k], psd[k], color="#059669")
            for hz, pv in ea.top_peaks(f, psd, (0.5, 45)):
                ax_psd.plot(hz, pv, "v", color="#b91c1c")
                ax_psd.annotate(f"{hz:.1f}", (hz, pv), textcoords="offset points", xytext=(0, 5), ha="center", fontsize=8)
            ax_psd.set_xlim(0, 60)
            ax_psd.set_title(f"Welch PSD µV²/Hz, last 8 s ({used}/{nseg} clean)  ·  band µV² / %", loc="left", fontsize=9)

            nper = 2 * FS
            sf, stt, sxx = spectrogram(filt, fs=FS, nperseg=nper, noverlap=nper * 3 // 4)
            k = sf <= 60
            db = 10 * np.log10(sxx[k] + 1e-12)
            ax_spec.cla()
            ax_spec.pcolormesh(stt - stt[-1], sf[k], db, shading="auto", cmap="viridis",
                               vmin=np.percentile(db, 5), vmax=np.percentile(db, 99.5))
            ax_spec.set_title(f"Spectrogram (last {len(filt) / FS:.0f} s)", loc="left")
            ax_spec.set_ylabel("Hz")

    anim = FuncAnimation(fig, update, interval=500, cache_frame_data=False)  # noqa: F841 (keep a reference)
    plt.show()


def selftest():
    import tempfile
    assert parse(b"=12,-3456,1\r\n") == (12, -3456, 1)
    assert parse(b"# fs=250 late=0\n") is None and parse(b"=12,-34") is None and parse(b"=1,x,0\n") is None
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "r.csv"
        rec = Recorder(out)
        for i in [100, 101, 102, 105, 106, 0, 1]:   # 3 lost lines, then a board reset
            rec.add(i, i * 10, 0)
        rec.close()
        rows = np.loadtxt(out, delimiter=",", skiprows=1, dtype=int)
        assert list(rows[:, 0]) == [0, 1, 2, 5, 6, 7, 8], rows[:, 0]
        assert list(rows[:, 1]) == [0, 4, 8, 20, 24, 28, 32]
        assert rec.gaps == 1 and rec.resets == 1
        # a recorded CSV must load straight into the analyser
        out2 = Path(d) / "r2.csv"
        rec = Recorder(out2)
        for i in range(600):
            rec.add(i, 1000 * i, int(i == 7))
        rec.close()
        sample, t, uv, clip = ea.load(out2)
        assert sample[-1] == 599 and abs(t[-1] - 599 / FS) < 0.005 and uv[3] == 3000 and clip.sum() == 1
    print("selftest ok")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("port", nargs="?", default="/dev/ttyUSB0")
    p.add_argument("-t", "--time", type=float, help="seconds to record (default: until Ctrl-C / window closed)")
    p.add_argument("--live", action="store_true", help="show the live dashboard while recording")
    p.add_argument("--notch", type=float, default=50, help="mains Hz for the live view")
    p.add_argument("--gain", type=float, default=ea.GAIN, help="ADC uV per electrode uV")
    p.add_argument("--selftest", action="store_true")
    a = p.parse_args()
    if a.selftest:
        return selftest()

    out = HERE / "recordings" / f"exg_{datetime.now():%Y-%m-%d_%H-%M-%S}.csv"
    out.parent.mkdir(exist_ok=True)
    rec, stop = Recorder(out), threading.Event()
    th = threading.Thread(target=read_serial, args=(a.port, rec, stop, a.time), daemon=True)
    th.start()
    print(f"recording {a.port} -> {out}  ({'%g s' % a.time if a.time else 'Ctrl-C to stop'})", file=sys.stderr)
    try:
        if a.live:
            live(rec, stop, a.notch, a.gain)
        else:
            while not stop.is_set():
                time.sleep(1)
                print(f"\r{rec.rows / FS:.0f} s  gaps {rec.gaps}", end="", file=sys.stderr)
    except KeyboardInterrupt:
        pass
    stop.set()
    th.join(timeout=3)
    rec.close()
    print(f"\nsaved {out}: {rec.rows} samples, {rec.rows / FS:.1f} s, {rec.gaps} gaps, {rec.resets} board resets",
          file=sys.stderr)
    if rec.rows >= 500:
        print(f"analyse: python3 {HERE / 'exg_analyse.py'} {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
