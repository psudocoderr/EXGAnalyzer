#!/usr/bin/env python3
"""
recorder.py

Dumb capture: connects to the board's serial stream and writes every
sample straight to a CSV, with no filtering or plotting. Accepts one value
per line, or "idx,mv" lines (nodemcu32s_eeg_serial_nofilters: ADS1015,
~253.8 Hz); with an index the timeline comes from the device's sample
counter, and dropped lines show up as gaps. Pair with analyzer.py, which replays the CSV afterward and
does the actual filtering/FFT analysis.

Usage:
    python recorder.py --port /dev/ttyACM0 --duration 30
    python recorder.py --port /dev/ttyACM0 --duration 30 --csv session.csv
    python recorder.py --port /dev/ttyUSB0 --adc adc12   # older plain sketches (raw 12-bit counts)
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import datetime
from pathlib import Path

import serial


def read_v9_frames(ser: serial.Serial, duration_s: float) -> tuple[str, list[tuple[float, ...]]]:
    """v9 sketches: send 's', then NUL-wrapped frames "S:CFG:..." / "D" + "v1,..,vN,t_ms" lines."""
    ser.write(b"s")
    rows: list[tuple[float, ...]] = []
    cfg = ""
    buf = b""
    deadline = time.time() + duration_s
    while time.time() < deadline:
        buf += ser.read(ser.in_waiting or 1)
        *frames, buf = buf.split(b"\0")
        for fr in frames:
            if fr.startswith(b"S:CFG:"):
                cfg = fr.decode(errors="ignore")
                print(cfg)
            elif fr.startswith(b"D"):
                for line in fr[1:].decode(errors="ignore").splitlines():
                    try:
                        vals = [float(v) for v in line.split(",")]
                    except ValueError:
                        continue
                    rows.append((vals[-1] / 1000.0, *vals[:-1]))  # device clock, not PC arrival time
    ser.write(b"q")
    return cfg, rows


def record(port: str, baud: int, duration_s: float, csv_path: Path, v9: bool = False,
           adc: str | None = None) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)  # before recording, so a missing folder can't lose a session
    ser = serial.Serial(port, baud, timeout=1.0)
    ser.reset_input_buffer()

    print(f"Connected to {port} @ {baud} baud. Recording for {duration_s:.0f}s...")

    if v9:
        cfg, rows = read_v9_frames(ser, duration_s)
        ser.close()
        if not rows:
            print("[Error] No samples recorded.")
            sys.exit(1)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["elapsed_s"] + [f"ch{i + 1}" for i in range(len(rows[0]) - 1)])
            writer.writerows(rows)
        if cfg:
            csv_path.with_suffix(".cfg").write_text(cfg + "\n")  # analyzer/qc read ADC scaling from it
        print(f"Recorded {len(rows)} samples to {csv_path.resolve()}")
        return

    ser.readline()  # drop the partial line we joined mid-way through
    pc_t: list[float] = []
    idx: list[float] = []
    values: list[float] = []
    deadline = time.time() + duration_s

    while time.time() < deadline:
        line = ser.readline().decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        try:
            vals = [float(v) for v in line.split(",")]
        except ValueError:
            print(f"Ignoring invalid line: {line}")
            continue
        if len(vals) == 2:  # "idx,mv"
            idx.append(vals[0])
        pc_t.append(time.time())
        values.append(vals[-1])
        print(line)

    ser.close()

    if len(values) < 2:
        print("[Error] No samples recorded.")
        sys.exit(1)

    if len(idx) == len(values):
        # Device clock: PC arrival times jitter with USB buffering, the sample counter doesn't.
        # fs comes from counter span / wall-clock span, so the ADS1015's +-10% oscillator is measured, not assumed.
        span = idx[-1] - idx[0]
        fs = span / (pc_t[-1] - pc_t[0])
        elapsed = [(i - idx[0]) / fs for i in idx]
        print(f"Device rate {fs:.2f} Hz, {int(span) + 1 - len(idx)} samples dropped")
    else:
        elapsed = [t - pc_t[0] for t in pc_t]
    rows = list(zip(elapsed, values))

    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["elapsed_s", "value"])
        writer.writerows(rows)
    if adc:
        csv_path.with_suffix(".cfg").write_text(f"S:CFG:{adc}\n")  # same sidecar the v9 header produces

    print(f"Recorded {len(rows)} samples to {csv_path.resolve()}")
    print(f"Analyze it with:\n  python recorder/analyzer.py --csv {csv_path}")


DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "ads1015"


def main() -> None:
    parser = argparse.ArgumentParser(description="Record the EEG serial stream to a CSV for later analysis")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="Serial port, e.g. /dev/ttyACM0")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--duration", type=float, default=120.0, help="Seconds to record")
    parser.add_argument("--csv", type=Path, default=None,
                         help="Output CSV path (default: timestamped filename under data/)")
    parser.add_argument("--v9", action="store_true",
                        help="v9 framed protocol (e.g. BioSignal-Recorder-unor4); use with --baud 921600")
    parser.add_argument("--adc", default="ads1015_diff", choices=["ads1015_diff", "ads1015_se", "adc12", "adc14"],
                        help="Scaling for plain single-channel sketches: ads1015_diff/_se = mV from "
                             "nodemcu32s_eeg_serial_nofilters (USE_DIFFERENTIAL 1/0), adc12 = ESP32 counts, "
                             "adc14 = UNO R4 counts")
    args = parser.parse_args()

    if args.csv is not None:
        csv_path = args.csv
    else:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        csv_path = DATA_DIR / f"eeg_session_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    record(args.port, args.baud, args.duration, csv_path, args.v9, args.adc)


if __name__ == "__main__":
    main()
