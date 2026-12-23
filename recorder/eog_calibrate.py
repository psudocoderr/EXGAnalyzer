"""EOG eye-tracking calibration: follow the dot with your eyes, keep your head still.

The dot hops center -> target -> center ... Each target's level is measured
relative to the center holds either side of it, which cancels slow electrode drift.

Usage:  python eog_calibrate.py [/dev/ttyUSB0]
        python eog_calibrate.py eog_calib_XXXXXX.csv    # re-analyze a saved run
Output: eog_calib_<time>.csv (t, value, target) + a per-target table and horizontal fit.
Single channel: only one axis (whichever your electrode pair spans) will separate well.
"""
import sys
import threading
import time

import matplotlib.pyplot as plt
import numpy as np
import serial
from scipy.signal import butter, filtfilt

PORT = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"  # or a saved .csv to re-analyze
BAUD_RATE = 115200
HOLD_S = 2.5          # seconds per dot position
# BioAmp EXG Pill is AC-coupled: a held gaze decays back to baseline within ~1 s,
# so measure the step right after each jump vs. right before it, not the hold level.
PRE_S = (-0.4, 0.0)   # baseline window relative to jump
POST_S = (0.25, 0.7)  # after reaction time (~0.2 s), before AC decay
LOWPASS_HZ = 8.0      # EOG lives below ~10 Hz; also removes 50 Hz hum
REPEATS = 2
POS = {"center": (0, 0), "left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1)}
TARGETS = ["left", "right", "up", "down"]

# center, then (target, center) pairs -> every target is bracketed by centers
SEQUENCE = ["center"] + [p for _ in range(REPEATS) for t in TARGETS for p in (t, "center")]

samples = []  # (time, value)
stop = threading.Event()


def reader(ser):
    while not stop.is_set():
        try:
            samples.append((time.time(), float(ser.readline().decode(errors="ignore").strip())))
        except ValueError:
            pass


def analyze(t, x, marks):
    """marks: list of (start_time, label). Returns {target: [levels rel. to center]}."""
    fs = (len(t) - 1) / (t[-1] - t[0])
    y = filtfilt(*butter(2, LOWPASS_HZ / (fs / 2)), x)
    step = lambda s: (np.median(y[(t >= s + POST_S[0]) & (t < s + POST_S[1])])
                      - np.median(y[(t >= s + PRE_S[0]) & (t < s + PRE_S[1])]))
    out = {}
    for i, (s, lab) in enumerate(marks):
        if lab != "center":  # outbound step minus return step (return is opposite sign) -> 2x signal
            out.setdefault(lab, []).append((step(s) - step(marks[i + 1][0])) / 2)
    return out


def report(res):
    print(f"\n{'target':>7} {'mean':>8} {'trials'}")
    for k in TARGETS:
        print(f"{k:>7} {np.mean(res[k]):8.0f}  {np.round(res[k]).astype(int).tolist()}")
    h = [(POS[k][0], v) for k in ("left", "right") for v in res[k]] + [(0, 0)]
    xs, vs = np.array(h).T
    gain = np.polyfit(xs, vs, 1)[0]
    noise = np.std([v for k in TARGETS for v in np.array(res[k]) - np.mean(res[k])])
    print(f"\nhorizontal gain: {gain:.0f} counts per half-screen  (right is {'+' if gain > 0 else '-'})")
    print(f"trial-to-trial spread: {noise:.0f} counts -> separation/noise = {abs(gain) / max(noise, 1):.1f} "
          f"({'usable' if abs(gain) > 3 * noise else 'too noisy'}; want > 3)")


def reanalyze(path):
    d = np.genfromtxt(path, delimiter=",", names=True, dtype=None, encoding=None)
    t, x, lab = d["t"], d["value"].astype(float), d["target"]
    marks = [(t[i], lab[i]) for i in range(len(t)) if i == 0 or lab[i] != lab[i - 1]]
    print(f"{path}: {len(x)} samples")
    report(analyze(t, x, marks))


def main():
    ser = serial.Serial(PORT, BAUD_RATE, timeout=1)
    time.sleep(2)                                   # ESP32 resets on open
    ser.reset_input_buffer()
    end = time.time() + 0.5
    while time.time() < end:                       # drain USB adapter backlog
        ser.readline()
    threading.Thread(target=reader, args=(ser,), daemon=True).start()

    fig, ax = plt.subplots(facecolor="black")
    ax.set_facecolor("black"); ax.set_xlim(-1.15, 1.15); ax.set_ylim(-1.15, 1.15); ax.axis("off")
    try:
        fig.canvas.manager.full_screen_toggle()
    except Exception:
        pass
    dot, = ax.plot([0], [0], "o", color="red", ms=28)
    txt = ax.text(0, -0.3, "Follow the dot. Head still. Blink between jumps only.",
                  color="gray", ha="center", fontsize=14)
    marks = []

    for lab in SEQUENCE:
        if not plt.fignum_exists(fig.number):
            break
        dot.set_data([POS[lab][0]], [POS[lab][1]])
        txt.set_visible(lab == "center" and not marks)
        marks.append((time.time(), lab))
        plt.pause(HOLD_S * 3 if len(marks) == 1 else HOLD_S)  # long first hold: amp settles after board reset
    stop.set()
    plt.close(fig)

    if len(marks) < len(SEQUENCE):
        sys.exit("Window closed early, nothing analyzed.")
    t, x = np.array(samples).T
    fname = time.strftime("eog_calib_%H%M%S.csv")
    lab_at = np.searchsorted([m[0] for m in marks], t, side="right") - 1
    with open(fname, "w") as f:
        f.write("t,value,target\n")
        for ti, xi, li in zip(t - t[0], x, lab_at):
            f.write(f"{ti:.4f},{xi:.0f},{marks[max(li, 0)][1]}\n")
    clip = 100 * np.mean((x <= 0) | (x >= 4095))
    print(f"saved {fname}: {len(x)} samples, {len(x) / (t[-1] - t[0]):.0f}/s, {clip:.1f}% clipped")
    report(analyze(t, x, marks))


def _selfcheck():
    # synthetic: right = +300, left = -300, drift + 50 Hz hum -> analyze must recover levels
    fs, marks, t0 = 240, [], 0.0
    for lab in SEQUENCE:
        marks.append((t0, lab)); t0 += HOLD_S
    t = np.arange(0, t0, 1 / fs)
    lab = [marks[i][1] for i in np.searchsorted([m[0] for m in marks], t, side="right") - 1]
    x = 2000 + 300 * np.array([POS[l][0] for l in lab]) + 20 * t + 500 * np.sin(2 * np.pi * 50 * t)
    r = analyze(t, x, marks)
    assert all(abs(v - 300) < 20 for v in r["right"]) and all(abs(v + 300) < 20 for v in r["left"]), r
    assert all(abs(v) < 20 for v in r["up"]), r


if __name__ == "__main__":
    _selfcheck()
    reanalyze(PORT) if PORT.endswith(".csv") else main()
