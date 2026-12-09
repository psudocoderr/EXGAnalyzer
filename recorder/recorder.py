#!/usr/bin/env python3
"""
recorder.py -- save the exg_reader serial stream (one mV value per line) to CSV.

Prints one status line per second: samples/s, min/max ADC voltage and a
CLIPPING warning if the signal hits the ends of the ADC range.

    python recorder/recorder.py --port /dev/ttyUSB0 --duration 60 --label eyes_closed
    python recorder/recorder.py --port COM5 --duration 60
"""

import argparse
import time
from datetime import datetime
from pathlib import Path

import serial

CLIP_LO_MV, CLIP_HI_MV = 100.0, 2400.0     # ADC range ends with the 10k/10k divider
IDLE_MV = 1250.0                           # Pill idles at 2.5 V -> 1250 mV after divider


def main():
    p = argparse.ArgumentParser(description="Record exg_reader output to CSV")
    p.add_argument("--port", default="/dev/ttyUSB0")
    p.add_argument("--baud", type=int, default=230400)
    p.add_argument("--fs", type=float, default=500.0, help="firmware sample rate (10 x mains)")
    p.add_argument("--duration", type=float, default=60.0, help="seconds")
    p.add_argument("--label", default="session")
    p.add_argument("--out", type=Path, help="CSV path (default data/<time>_<label>.csv)")
    a = p.parse_args()

    out = a.out or Path(__file__).resolve().parents[1] / "data" / \
        f"{datetime.now():%Y%m%d_%H%M%S}_{a.label}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)

    ser = serial.Serial(a.port, a.baud, timeout=1)
    time.sleep(2)                      # ESP32 resets when the port opens
    ser.reset_input_buffer()
    print(f"Recording {a.duration:.0f} s from {a.port} -> {out}")

    n, sec = 0, []
    t0 = t_status = time.time()
    with open(out, "w") as f:
        f.write(f"# fs={a.fs:g} label={a.label} start={datetime.now().isoformat(timespec='seconds')}\n")
        f.write("pin_mV\n")
        while time.time() - t0 < a.duration:
            line = ser.readline().decode(errors="ignore").strip()
            try:
                mv = float(line)
            except ValueError:
                continue
            f.write(f"{mv:.1f}\n")
            n += 1
            sec.append(mv)
            if time.time() - t_status >= 1.0:
                lo, hi = min(sec), max(sec)
                msg = f"{time.time() - t0:5.1f}s  {len(sec):4d} samples/s  ADC {lo:6.0f}..{hi:6.0f} mV"
                if lo <= CLIP_LO_MV or hi >= CLIP_HI_MV:
                    msg += "  ** CLIPPING: re-seat electrodes / wait to settle / lower gain **"
                elif abs(sum(sec) / len(sec) - IDLE_MV) > 250:
                    msg += "  ** idle level off: Pill must be on 5V with a 10k/10k divider **"
                print(msg)
                sec, t_status = [], time.time()
    ser.close()
    rate = n / (time.time() - t0)
    print(f"Saved {n} samples ({rate:.1f}/s) to {out}")
    if abs(rate - a.fs) > 0.05 * a.fs:
        print(f"WARNING: received {rate:.0f}/s but --fs is {a.fs:g}: check --fs/--baud.")
    print(f"Analyse:  python recorder/analyzer.py {out}")


if __name__ == "__main__":
    main()
