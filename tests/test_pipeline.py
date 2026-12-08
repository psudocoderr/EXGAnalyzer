"""
Pipeline tests: DSP correctness, firmware (host build) behaviour, clipping,
lost-sample handling, and a real-time end-to-end run through a pseudo-terminal
using the actual recorder.py.

    pytest -q tests/
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tty
from pathlib import Path

import numpy as np
import pytest
from scipy.signal import sosfreqz

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "recorder"), str(ROOT / "tools")]
import bioamp_sim as sim  # noqa: E402
import exg_dsp as dsp  # noqa: E402

FS = 500.0


def tone(f, amp, dur=20.0, fs=FS, phase=0.0):
    t = np.arange(int(dur * fs)) / fs
    return amp * np.sin(2 * np.pi * f * t + phase)


@pytest.fixture(scope="session")
def fw(tmp_path_factory):
    return sim.build_firmware_sim(tmp_path_factory.mktemp("fw"))


# --------------------------------------------------------------------------- DSP
def test_band_power_matches_parseval():
    """A 20 uV-peak 10 Hz sine has 200 uV^2 power; it must land in alpha."""
    x = tone(10, 20) + tone(20, 5, phase=1) + 15.0
    y = dsp.preprocess(x, FS, 50)
    f, p = dsp.psd_welch(y, FS)
    bp = dsp.band_powers(f, p)
    assert bp["alpha"]["abs_uv2"] == pytest.approx(200, rel=0.05)
    assert bp["beta"]["abs_uv2"] == pytest.approx(12.5, rel=0.05)
    assert bp["alpha"]["rel_pct"] > 90


@pytest.mark.parametrize("mains", [50.0, 60.0])
def test_mains_and_harmonics_removed(mains):
    fs = 10 * mains
    sig = tone(10, 20, fs=fs)
    hum = sum(tone(k * mains, 50 / k, fs=fs, phase=k) for k in range(1, 5))
    y = dsp.preprocess(sig + hum, fs, mains)
    for k in range(1, 5):
        assert dsp.line_amplitude_uv(y, fs, k * mains) < 0.05
    core = slice(int(2 * fs), int(-2 * fs))
    assert np.sqrt(2) * np.std(y[core]) == pytest.approx(20, rel=0.02)


def test_amplitude_spectrum_scaling():
    f, a = dsp.amplitude_spectrum(tone(10, 7), FS)
    assert a[np.argmin(abs(f - 10))] == pytest.approx(7, rel=0.02)


def test_clip_mask_and_epoch_rejection():
    pin = 1250 + 200 * np.sin(np.linspace(0, 40 * np.pi, 10_000))
    pin[3100:3150] = 2450          # saturated high
    m = dsp.clip_mask(pin, 100, 2400)
    assert m[3100:3150].all() and m.sum() < 80
    uv = dsp.pin_mv_to_uv(pin, 11000, 0.5)
    ep = dsp.good_epochs(uv, FS, 2.0, m)
    assert 3 not in ep and len(ep) == 9   # samples 3100-3149 -> epoch 3 rejected


def test_csv_loader_restores_lost_samples(tmp_path):
    p = tmp_path / "gap.csv"
    lines = ["# exg v8 fs=500 os=4 mains=50 divider=0.500 gain=11000 clip_lo_mV=100 clip_hi_mV=2400",
             "seq,host_s,pin_mV,live_uV"]
    seqs = [s for s in range(1000) if not 400 <= s < 410]
    lines += [f"{s},{s / 500:.4f},1250.0,0.0" for s in seqs]
    p.write_text("\n".join(lines) + "\n")
    r = dsp.load_csv(p)
    assert r.dropped == 10 and len(r.uv) == 1000 and r.fs == 500


def test_legacy_csv_loads(tmp_path):
    p = tmp_path / "old.csv"
    t = np.arange(2500) / 250.0
    v = 2048 + 100 * np.sin(2 * np.pi * 10 * t)
    p.write_text("elapsed_s,value\n" + "\n".join(f"{a:.4f},{b:.1f}" for a, b in zip(t, v)))
    r = dsp.load_csv(p)
    assert r.fs == pytest.approx(250, rel=0.01) and r.meta["format"] == "legacy-v7"


# ---------------------------------------------------------------- firmware filter
def _header_sos(mains: int) -> np.ndarray:
    txt = (ROOT / "firmware/BioSignal-Recorder-v8/exg_filters.h").read_text()
    block = txt.split(f"#if MAINS_HZ == {mains}" if mains == 50 else f"#elif MAINS_HZ == {mains}")[1]
    block = block.split("};")[0]
    rows = re.findall(r"\{([^{}]+)\}", block)
    sos = []
    for r in rows:
        b0, b1, b2, a1, a2 = [float(v.strip().rstrip("f")) for v in r.split(",") if v.strip()]
        sos.append([b0, b1, b2, 1.0, a1, a2])
    return np.array(sos)


@pytest.mark.parametrize("mains", [50, 60])
def test_firmware_filter_response(mains):
    fs = 10 * mains
    sos = _header_sos(mains)
    w, h = sosfreqz(sos, worN=[10.0, 20.0, mains, 2 * mains], fs=fs)
    db = 20 * np.log10(np.abs(h))
    assert abs(db[0]) < 0.5 and abs(db[1]) < 0.5      # passband flat
    assert db[2] < -60 and db[3] < -60                  # mains + 2x mains gone


def test_firmware_header_is_current(tmp_path):
    """exg_filters.h must equal what the design script generates."""
    hdr = ROOT / "firmware/BioSignal-Recorder-v8/exg_filters.h"
    before = hdr.read_text()
    subprocess.run([sys.executable, str(ROOT / "tools/design_firmware_filters.py")], check=True,
                   capture_output=True)
    assert hdr.read_text() == before


# ------------------------------------------------------- firmware (host build)
def test_firmware_rate_scaling_and_live_filter(fw, tmp_path):
    scalp = tone(10, 20, dur=12) + tone(6, 8, dur=12, phase=0.3)
    wave = sim.pill_output_wave(scalp, FS, hum_uv=40, mains_hz=50)
    csv = sim.run_firmware(wave, 13.0, tmp_path / "fw.csv", exe=fw)
    rec = dsp.load_csv(csv)
    assert rec.fs == 500 and rec.dropped == 0
    assert len(rec.uv) == pytest.approx(12.49 * 500, abs=3)  # exact clock
    assert rec.clipped.sum() == 0
    # raw column -> uV is correctly scaled (gain/divider), hum removed by post filter
    y = dsp.preprocess(rec.uv, rec.fs, 50)
    f, p = dsp.psd_welch(y[1000:], rec.fs)
    bp = dsp.band_powers(f, p)
    assert bp["alpha"]["abs_uv2"] == pytest.approx(200, rel=0.08)
    assert bp["theta"]["abs_uv2"] == pytest.approx(32, rel=0.10)
    # firmware's own live column: hum removed in real time
    live = np.loadtxt(csv, delimiter=",", comments="#", skiprows=3, usecols=3)
    assert dsp.line_amplitude_uv(live[1500:], 500, 50) < 0.5
    assert np.sqrt(2) * np.std(dsp.preprocess(live[1500:], 500, None, (8, 12))[500:-500]) == \
        pytest.approx(20, rel=0.08)


def test_firmware_flags_clipping(fw, tmp_path):
    scalp = tone(10, 20, dur=8)
    scalp[2000:2400] += 400.0      # electrode pop: 400 uV x 11000 = 4.4 V -> rail
    wave = sim.pill_output_wave(scalp, FS)
    csv = sim.run_firmware(wave, 9.0, tmp_path / "clip.csv", exe=fw)
    rec = dsp.load_csv(csv)
    assert rec.clipped.sum() >= 350
    stats = [ln for ln in csv.read_text().splitlines() if ln.startswith("# stat")]
    assert any(int(re.search(r"clip=(\d+)", s).group(1)) > 0 for s in stats)


def test_firmware_warns_when_pill_on_3v3(fw, tmp_path):
    wave = sim.pill_output_wave(tone(10, 20, dur=3), FS, vcc=3.3)
    csv = sim.run_firmware(wave, 3.0, tmp_path / "w.csv", exe=fw)
    rec = dsp.load_csv(csv)
    rep = dsp.quality_report(rec, 50)
    assert any("5V" in h for h in dsp.quality_hints(rep))


# ------------------------------------------------- real-time E2E via pty + recorder
def test_end_to_end_recorder_over_pty(fw, tmp_path):
    scalp = tone(10, 25, dur=15)
    wave = sim.pill_output_wave(scalp, FS, hum_uv=20)
    wf = tmp_path / "w.f32"
    wave.astype("<f4").tofile(wf)
    master, slave = os.openpty()
    tty.setraw(slave)
    port = os.ttyname(slave)
    fw_proc = subprocess.Popen([str(fw), "--wave", str(wf), "--seconds", "14", "--realtime",
                                "--fd", str(master)], pass_fds=(master,))
    out = tmp_path / "e2e.csv"
    try:
        r = subprocess.run([sys.executable, str(ROOT / "recorder/recorder.py"), "--port", port,
                            "--duration", "8", "--out", str(out), "--label", "e2e"],
                           capture_output=True, text=True, timeout=40)
    finally:
        fw_proc.kill()
        os.close(master)
        os.close(slave)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "hum=" in r.stdout          # live quality lines printed
    rec = dsp.load_csv(out)
    # Nothing may be lost between firmware and CSV. The only allowed gaps are
    # ones the firmware itself reported (host scheduler hiccup -> "skipped=").
    fw_skipped = sum(int(m) for m in re.findall(r"skipped=(\d+)", out.read_text()))
    assert rec.dropped <= fw_skipped
    assert len(rec.uv) > 7 * 500 * 0.9
    host_t = np.loadtxt(out, delimiter=",", comments="#", skiprows=4, usecols=1)
    measured_fs = (len(host_t) - 1) / (host_t[-1] - host_t[0])
    assert measured_fs == pytest.approx(500, rel=0.03)
    y = dsp.preprocess(rec.uv, rec.fs, 50)
    assert dsp.line_amplitude_uv(y, 500, 50) < 0.1
    a = subprocess.run([sys.executable, str(ROOT / "recorder/analyzer.py"), str(out), "--no-show"],
                       capture_output=True, text=True, timeout=120)
    assert a.returncode == 0, a.stderr
    assert out.with_suffix(".png").exists() and out.with_suffix(".json").exists()
    assert "alpha" in a.stdout
