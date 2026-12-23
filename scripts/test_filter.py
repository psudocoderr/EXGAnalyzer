"""python test_filter.py -- notches must remove real hum but leave a clean signal's EEG bands alone."""
import sys
from pathlib import Path

import numpy as np
from scipy.signal import welch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from analyzer import filter_signal


def power_at(y, fs, f0, half=0.5):
    f, p = welch(y, fs=fs, nperseg=int(fs * 4))
    return p[np.abs(f - f0) <= half].sum()


rng = np.random.default_rng(0)
t = np.arange(0, 60, 1 / 256.74)
eeg = np.cumsum(rng.normal(0, 2e-6, t.size))  # broadband, 1/f-like: no peak at any mains alias

# Clean signal at 256.74 Hz: theta around the 6.74 Hz alias must NOT be notched out
assert power_at(filter_signal(eeg, 256.74, 1, 1), 256.74, 6.74) > 0.5 * power_at(eeg, 256.74, 6.74)

# Real hum at 250 Hz must still be removed
t2 = np.arange(0, 60, 1 / 250)
hum = rng.normal(0, 20e-6, t2.size) + 500e-6 * np.sin(2 * np.pi * 50 * t2)
assert power_at(filter_signal(hum, 250, 1, 1), 250, 50) < 1e-3 * power_at(hum, 250, 50)

# 160 Hz (PhysioNet): 150 Hz hum folds to 10 Hz. A sharp (~1 Hz wide) alpha rhythm there must survive...
from scipy.signal import butter, sosfiltfilt
t3 = np.arange(0, 60, 1 / 160)
alpha = sosfiltfilt(butter(4, [9.8, 10.8], "bandpass", fs=160, output="sos"), rng.normal(0, 60e-6, t3.size))
bg = np.cumsum(rng.normal(0, 2e-6, t3.size)) + alpha
assert power_at(filter_signal(bg, 160, 1, 1), 160, 10.5, 1.0) > 0.5 * power_at(bg, 160, 10.5, 1.0)
# ...but a real aliased line (150 Hz sampled at 160 Hz -> 10 Hz) must still be notched
line = bg + 100e-6 * np.sin(2 * np.pi * 150 * t3)
assert power_at(filter_signal(line, 160, 1, 1), 160, 10, 0.25) < 0.1 * power_at(line, 160, 10, 0.25)
print("ok")
