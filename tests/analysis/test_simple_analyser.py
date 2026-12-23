"""python test_simple_analyser.py -- drift and 50 Hz must go, a 10 Hz rhythm must stay."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analysis"))
from simple_analyser import fft, filter_signal

fs = 250
t = np.arange(0, 60, 1 / fs)


def amp_at(hz, x):
    f, a = fft(filter_signal(x, fs), fs)
    return a[np.abs(f - hz) < 0.1].max()


sine = lambda hz, a: a * np.sin(2 * np.pi * hz * t)
x = 2000 + sine(0.05, 300) + sine(10, 20) + sine(50, 200)
assert abs(amp_at(10, x) - 20) < 1
assert amp_at(50, x) < 0.5
assert amp_at(0.05, x) < 5
print("ok")
