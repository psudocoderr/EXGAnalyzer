"""
Tests for the simple pipeline:  firmware/exg_reader -> recorder.py -> analyzer.py
and the dataset baseline.            Run:  pytest -q tests/
"""

import json
import os
import subprocess
import sys
import tty
from pathlib import Path

import numpy as np
import pytest
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "recorder"))
import analyzer  # noqa: E402

FS = 500.0
CACHE = ROOT / "data" / "datasets" / "eegmmidb"


def tone(f, amp, dur=20.0, fs=FS, ph=0.0):
    return amp * np.sin(2 * np.pi * f * np.arange(int(dur * fs)) / fs + ph)


def pill_pin_mv(scalp_uv, fs_in, hum_uv=20.0, mains=50.0, gain=11000.0, wave_fs=8000):
    """Model of the analog chain: scalp uV -> Pill (gain, 2.5 V idle, 0..5 V rails)
    + mains hum -> 10k/10k divider -> ADC pin mV, sampled at 8 kHz."""
    x = resample_poly(scalp_uv, int(wave_fs), int(fs_in))
    t = np.arange(len(x)) / wave_fs
    hum = sum(hum_uv / k ** 1.5 * np.sin(2 * np.pi * k * mains * t + k) for k in range(1, 6))
    v = np.clip(2.5 + (x - x.mean() + hum) * 1e-6 * gain, 0.05, 4.95)
    return (v * 0.5 * 1000).astype("<f4")


@pytest.fixture(scope="session")
def fw(tmp_path_factory):
    exe = tmp_path_factory.mktemp("fw") / "exg_reader_sim"
    subprocess.run(["g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                    f"-I{ROOT / 'tests/firmware_host'}", "-o", str(exe),
                    str(ROOT / "tests/firmware_host/sim_main.cpp")], check=True)
    return exe


def run_fw(fw, wave, seconds, tmp, realtime_fd=None):
    wf = tmp / "wave.f32"
    wave.tofile(wf)
    out = subprocess.run([str(fw), "--wave", str(wf), "--seconds", str(seconds)],
                         check=True, capture_output=True, text=True).stdout
    csv = tmp / "rec.csv"
    csv.write_text("# fs=500 label=test\npin_mV\n" + out)
    return csv


# ------------------------------------------------------------------ filtering
@pytest.mark.parametrize("mains", [50.0, 60.0])
def test_hum_removed_signal_kept(mains):
    fs = 10 * mains
    x = tone(10, 20, fs=fs) + sum(tone(k * mains, 50 / k, fs=fs, ph=k) for k in range(1, 5))
    y = analyzer.filter_eeg(x, fs, mains)
    core = y[int(2 * fs):-int(2 * fs)]
    for k in range(1, 5):
        assert analyzer.hum_uv_rms(core, fs, k * mains) < 0.05
    assert np.sqrt(2) * core.std() == pytest.approx(20, rel=0.02)


def test_band_power_parseval():
    y = analyzer.filter_eeg(tone(10, 20) + tone(20, 5, ph=1), FS)
    bp = analyzer.band_powers(y, FS)[0]
    assert bp["alpha"][0] == pytest.approx(200, rel=0.05)     # 20^2/2
    assert bp["beta"][0] == pytest.approx(12.5, rel=0.05)


def test_clipping_flagged_and_excluded(tmp_path):
    mv = 1250 + 0.5 * 11 * tone(10, 20)          # 20 uV alpha as pin mV
    mv[3100:3400] = 2450                          # amplifier saturated
    p = tmp_path / "c.csv"
    p.write_text("# fs=500\npin_mV\n" + "\n".join(f"{v:.1f}" for v in mv))
    uv, fs, clipped = analyzer.load_csv(p)
    assert fs == 500 and clipped.sum() == 300
    y = analyzer.filter_eeg(uv, fs, 50, clipped)
    bp, _, _, used, total = analyzer.band_powers(y, fs, clipped)
    assert (used, total) == (9, 10)
    assert bp["alpha"][0] == pytest.approx(200, rel=0.05)


# ------------------------------------------------------------------ baseline
def test_baseline_file():
    b = json.loads((ROOT / "baseline/eegmmidb_baseline.json").read_text())
    assert b["n_subjects"] >= 100
    assert b["eyes_closed"]["alpha"]["p50"] > b["eyes_open"]["alpha"]["p50"] + 15
    ok, n = map(int, b["validation"]["berger_effect_subjects"].split("/"))
    assert ok / n > 0.9


@pytest.mark.skipif(not (CACHE / "S001R02.edf").exists(), reason="dataset not downloaded")
def test_baseline_reproducible_from_edf():
    b = json.loads((ROOT / "baseline/eegmmidb_baseline.json").read_text())
    row = next(r for r in b["per_subject"] if r["subject"] == 1 and r["channel"] == "O1")
    uv, fs, cl = analyzer.load_edf(CACHE / "S001R02.edf", "O1")
    bp = analyzer.band_powers(analyzer.filter_eeg(uv, fs, 60.0, cl), fs, cl)[0]
    assert bp["alpha"][1] == pytest.approx(row["eyes_closed"]["alpha"], abs=1e-6)


# ------------------------------------------------------------------ firmware
def test_firmware_exact_rate_and_idle(fw, tmp_path):
    csv = run_fw(fw, pill_pin_mv(np.zeros(10 * 500), 500, hum_uv=0), 10.0, tmp_path)
    mv = np.loadtxt(csv, comments="#", skiprows=2)
    assert len(mv) == pytest.approx(5000, abs=2)                 # exactly 500 Hz
    assert np.median(mv) == pytest.approx(1250, abs=5)


def _s001_eyes_closed(seconds=40):
    uv, fs, _ = analyzer.load_edf(CACHE / "S001R02.edf", "O1")
    return uv[: int(seconds * fs)], fs


@pytest.mark.skipif(not (CACHE / "S001R02.edf").exists(), reason="dataset not downloaded")
def test_default_gain_clips_on_strong_alpha_and_is_flagged(fw, tmp_path):
    """Subject 1's eyes-closed alpha reaches ~300 uV: at the stock gain of 11000 the
    Pill saturates (+-210 uV range). The pipeline must detect it, not hide it."""
    uv, fs = _s001_eyes_closed()
    csv = run_fw(fw, pill_pin_mv(uv, fs, gain=11000), 40.0, tmp_path)
    u2, fs2, cl2 = analyzer.load_csv(csv, gain=11000)
    assert cl2.sum() > 0
    _, _, _, used, total = analyzer.band_powers(analyzer.filter_eeg(u2, fs2, 50.0, cl2), fs2, cl2)
    assert used < total


@pytest.mark.skipif(not (CACHE / "S001R02.edf").exists(), reason="dataset not downloaded")
def test_dataset_eeg_through_hardware_model_reduced_gain(fw, tmp_path):
    """Recommended setup (R3 = 470k -> gain ~3500): real eyes-closed EEG + 20 uV of
    mains hum + one electrode pop -> Pill model -> firmware -> analyzer gives the
    same band powers as the original file; only the pop is flagged as clipping."""
    uv, fs = _s001_eyes_closed()
    ref = analyzer.band_powers(analyzer.filter_eeg(uv, fs, 60.0), fs)[0]
    pop = uv.copy()
    pop[int(20 * fs):int(20.5 * fs)] += 1500.0    # 1.5 mV step -> saturates even at 3500
    csv = run_fw(fw, pill_pin_mv(pop, fs, gain=3500), 40.0, tmp_path)
    u2, fs2, cl2 = analyzer.load_csv(csv, gain=3500)
    clipped_s = np.flatnonzero(cl2) / fs2
    assert clipped_s.min() >= 19.9 and clipped_s.max() <= 20.6   # only the pop
    y = analyzer.filter_eeg(u2, fs2, 50.0, cl2)
    got, _, _, used, total = analyzer.band_powers(y, fs2, cl2)
    assert total - used <= 2                                     # pop epoch(s) excluded
    for b in ref:
        assert got[b][1] == pytest.approx(ref[b][1], abs=3.0), b
    assert analyzer.hum_uv_rms(y, fs2, 50.0) < 0.5


def test_recorder_end_to_end_over_serial(fw, tmp_path):
    wave = pill_pin_mv(tone(10, 25, dur=15), 500)
    wf = tmp_path / "w.f32"
    wave.tofile(wf)
    master, slave = os.openpty()
    tty.setraw(slave)
    proc = subprocess.Popen([str(fw), "--wave", str(wf), "--seconds", "14", "--realtime",
                             "--fd", str(master)], pass_fds=(master,))
    out = tmp_path / "e2e.csv"
    try:
        r = subprocess.run([sys.executable, str(ROOT / "recorder/recorder.py"),
                            "--port", os.ttyname(slave), "--duration", "6", "--out", str(out)],
                           capture_output=True, text=True, timeout=40)
    finally:
        proc.kill()
        os.close(master)
        os.close(slave)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "samples/s" in r.stdout and "WARNING" not in r.stdout
    a = subprocess.run([sys.executable, str(ROOT / "recorder/analyzer.py"), str(out)],
                       capture_output=True, text=True, timeout=120)
    assert a.returncode == 0, a.stderr
    assert "eyes closed median" in a.stdout and out.with_suffix(".png").exists()
