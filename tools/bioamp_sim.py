"""
bioamp_sim.py -- software model of the analog chain + the compiled v8 firmware.

Used by tests/ and tools/validate_dataset.py to push *known* signals (synthetic
or real EEG from public datasets) through exactly what the hardware does:

    scalp uV --x gain--> Pill OUT (idles at VCC/2, saturates at the rails)
             + mains hum --divider--> ADC pin --> firmware (host build) --> CSV

The firmware is the unmodified .ino compiled against tests/firmware_host mocks.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
HOST_DIR = ROOT / "tests" / "firmware_host"
WAVE_FS = 8000.0


def build_firmware_sim(out_dir: Path | None = None) -> Path:
    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="exg_sim_"))
    exe = out_dir / "exg_fw_sim"
    srcs = [HOST_DIR / "sim_main.cpp", HOST_DIR / "Arduino.h", HOST_DIR / "esp_timer.h",
            ROOT / "firmware" / "BioSignal-Recorder-v8" / "BioSignal-Recorder-v8.ino",
            ROOT / "firmware" / "BioSignal-Recorder-v8" / "exg_filters.h"]
    if exe.exists() and exe.stat().st_mtime > max(s.stat().st_mtime for s in srcs):
        return exe
    subprocess.run(["g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{HOST_DIR}",
                    "-o", str(exe), str(HOST_DIR / "sim_main.cpp")], check=True)
    return exe


def pill_output_wave(scalp_uv: np.ndarray, fs_in: float, *, gain: float = 11000.0,
                     vcc: float = 5.0, rail_margin_v: float = 0.05, divider: float = 0.5,
                     hum_uv: float = 0.0, mains_hz: float = 50.0, hum_harmonics: int = 5,
                     lead_in_s: float = 1.0, seed: int = 0) -> np.ndarray:
    """Return the ADC pin voltage in mV, sampled at WAVE_FS (8 kHz)."""
    up = int(WAVE_FS // fs_in) if float(WAVE_FS / fs_in).is_integer() else None
    if up:
        x = resample_poly(scalp_uv, up, 1)
    else:
        x = resample_poly(scalp_uv, int(WAVE_FS), int(round(fs_in)))
    # firmware spends ~0.5 s in setup(); prepend a quiet lead-in so the
    # recording lines up with the start of the input signal after trimming.
    x = np.concatenate([np.zeros(int(lead_in_s * WAVE_FS)), x - np.mean(x)])
    t = np.arange(len(x)) / WAVE_FS
    rng = np.random.default_rng(seed)
    hum = np.zeros_like(x)
    for k in range(1, hum_harmonics + 1):
        hum += (hum_uv / k ** 1.5) * np.sin(2 * np.pi * k * mains_hz * t + rng.uniform(0, 2 * np.pi))
    v_out = vcc / 2 + (x + hum) * 1e-6 * gain
    v_out = np.clip(v_out, rail_margin_v, vcc - rail_margin_v)
    return (v_out * divider * 1000.0).astype(np.float32)


def run_firmware(wave_mv: np.ndarray, seconds: float, csv_out: Path, *,
                 noise_mv: float = 2.0, exe: Path | None = None, seed: int = 1) -> Path:
    """Run the firmware (virtual clock) on a pin waveform; write a recorder-format CSV."""
    exe = exe or build_firmware_sim()
    with tempfile.TemporaryDirectory() as td:
        wf = Path(td) / "wave.f32"
        wave_mv.astype("<f4").tofile(wf)
        res = subprocess.run([str(exe), "--wave", str(wf), "--wave-fs", str(WAVE_FS),
                              "--seconds", str(seconds), "--noise-mv", str(noise_mv),
                              "--seed", str(seed)],
                             check=True, capture_output=True, text=True)
    lines = res.stdout.splitlines()
    header = [ln for ln in lines if ln.startswith("# exg")]
    fs = float(header[0].split("fs=")[1].split()[0])
    with open(csv_out, "w") as f:
        f.write("# exg v8 recorder csv (firmware host simulation)\n")
        f.write(header[0] + "\n")
        f.write("seq,host_s,pin_mV,live_uV\n")
        for ln in lines:
            if ln.startswith("#"):
                f.write(ln + "\n")
                continue
            s, pin, live = ln.split(",")
            f.write(f"{s},{int(s) / fs:.4f},{pin},{live}\n")
    return Path(csv_out)


def firmware_lead_in_samples(fs: float, lead_in_s: float = 1.0) -> int:
    """Samples recorded before the injected signal starts (setup takes ~0.513 s)."""
    return int(round((lead_in_s - 0.5138) * fs))
