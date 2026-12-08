#!/usr/bin/env python3
"""
recorder.py -- capture the v8 firmware's serial stream to CSV.

Writes every sample as it arrives (flushed each second, so a crash or Ctrl-C
keeps the data) and prints a live signal-quality line every 2 s: mains hum,
clipping, ADC headroom, lost samples, plus advice when something is off.

Usage:
    python recorder/recorder.py --check                       # quality only, nothing saved
    python recorder/recorder.py --duration 120 --label eyes_closed
    python recorder/recorder.py --port COM5 --duration 60 --out my_run.csv

Output CSV (data/v8/<timestamp>_<label>.csv):
    # k=v metadata lines (firmware header, label, start time)
    seq,host_s,pin_mV,live_uV
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np
import serial
import serial.tools.list_ports

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exg_dsp as dsp  # noqa: E402

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "v8"
QUALITY_WINDOW_S = 4.0
QUALITY_EVERY_S = 2.0


def find_port() -> str:
    ports = list(serial.tools.list_ports.comports())
    likely = [p.device for p in ports
              if any(k in (p.description or "") + (p.hwid or "")
                     for k in ("CP210", "CH340", "CH910", "USB", "ACM", "UART", "303A"))]
    choice = likely or [p.device for p in ports]
    if not choice:
        sys.exit("[Error] No serial port found. Plug in the ESP32 or pass --port.")
    if len(choice) > 1:
        print(f"Several ports found {choice}; using {choice[0]} (pass --port to choose).")
    return choice[0]


def parse_meta(line: str, meta: dict) -> None:
    dsp._parse_header_line(line, meta)


def wait_for_header(ser: serial.Serial, timeout_s: float = 6.0) -> tuple[dict, list[str]]:
    """Read until the '# exg v8' header appears (board resets on open on most ESP32s)."""
    meta: dict = {}
    extra: list[str] = []
    t_end = time.time() + timeout_s
    asked = False
    while time.time() < t_end:
        if not asked and time.time() > t_end - timeout_s + 1.5:
            ser.write(b"h")   # board did not reset -> ask for the header
            asked = True
        line = ser.readline().decode("utf-8", errors="ignore").strip()
        if line.startswith("# exg"):
            parse_meta(line, meta)
            extra.insert(0, line)      # keep the firmware header verbatim for the CSV
            return meta, extra
        if line.startswith("# warn"):
            extra.append(line)
            print(line)  # e.g. idle level wrong -> Pill not on 5V
    sys.exit("[Error] No '# exg v8' header from the board. Is the v8 firmware flashed and "
             "the baud rate right (--baud)?")


def live_quality(buf: deque, meta: dict, mains: float, dropped: int) -> dict:
    pin = np.array(buf, dtype=float)
    rec = dsp.Recording(
        uv=dsp.pin_mv_to_uv(pin, float(meta["gain"]), float(meta["divider"])),
        fs=float(meta["fs"]), meta=meta, pin_mv=pin, dropped=dropped,
        clipped=dsp.clip_mask(pin, float(meta["clip_lo_mV"]), float(meta["clip_hi_mV"])))
    return dsp.quality_report(rec, mains)


def run(args: argparse.Namespace) -> None:
    port = args.port or find_port()
    ser = serial.Serial(port, args.baud, timeout=0.5)
    ser.reset_input_buffer()
    print(f"Connected to {port} @ {args.baud} baud, waiting for firmware header...")
    meta, warnings = wait_for_header(ser)
    fs = float(meta["fs"])
    mains = float(args.mains or meta.get("mains", dsp.DEFAULT_MAINS_HZ))
    print(f"Firmware: fs={fs:.0f} Hz, mains={mains:.0f} Hz, gain={meta['gain']:.0f}, "
          f"divider={meta['divider']}")

    out = None
    if not args.check:
        if args.out:
            csv_path = Path(args.out)
        else:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            csv_path = DATA_DIR / (f"{stamp}_{args.label}.csv" if args.label else f"{stamp}.csv")
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        out = open(csv_path, "w", newline="")
        out.write("# exg v8 recorder csv\n")
        out.write(f"# label={args.label or '-'} start={datetime.now().isoformat(timespec='seconds')} "
                  f"port={port}\n")
        for w in warnings:
            out.write(w + "\n")
        out.write("seq,host_s,pin_mV,live_uV\n")
        print(f"Recording to {csv_path}  ({'Ctrl-C to stop' if not args.duration else f'{args.duration:.0f} s'})")
    else:
        print("Check mode: nothing is saved. Ctrl-C to stop.")

    stop = {"flag": False}
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__("flag", True))

    buf: deque = deque(maxlen=int(QUALITY_WINDOW_S * fs))
    n = 0
    dropped = 0
    last_seq = None
    t0 = time.time()
    next_q = t0 + QUALITY_EVERY_S
    next_flush = t0 + 1.0
    while not stop["flag"]:
        now = time.time()
        if args.duration and now - t0 >= args.duration:
            break
        raw = ser.readline()
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        if line.startswith("#"):
            if out:
                out.write(line + "\n")
            if line.startswith("# warn"):
                print(line)
            continue
        parts = line.split(",")
        if len(parts) != 3:
            continue
        try:
            seq = int(parts[0])
            pin = float(parts[1])
            float(parts[2])
        except ValueError:
            continue
        if last_seq is not None and seq != last_seq + 1:
            gap = seq - last_seq - 1
            if gap > 0:
                dropped += gap
            else:   # board reset mid-recording
                print(f"[warn] sequence restarted ({last_seq} -> {seq}); board reset?")
        last_seq = seq
        if out:
            out.write(f"{seq},{now - t0:.4f},{parts[1]},{parts[2]}\n")
        buf.append(pin)
        n += 1

        if now >= next_flush and out:
            out.flush()
            next_flush = now + 1.0
        if now >= next_q and len(buf) >= fs:
            rep = live_quality(buf, meta, mains, dropped)
            print(f"[{now - t0:6.1f}s] n={n:7d}  hum={rep['mains_hum_uv_rms']:6.2f} uV  "
                  f"eeg_rms={rep['filtered_rms_uv']:6.2f} uV  clip={rep['clipped_pct']:5.2f}%  "
                  f"adc={rep['pin_min_mV']:.0f}-{rep['pin_max_mV']:.0f} mV  lost={dropped}")
            for h in dsp.quality_hints(rep, float(meta["divider"]) * 2500.0):
                if h != "Signal quality OK.":
                    print("        ! " + h)
            next_q = now + QUALITY_EVERY_S

    ser.close()
    elapsed = time.time() - t0
    print(f"\nReceived {n} samples in {elapsed:.1f} s ({n / max(elapsed, 1e-9):.1f} Hz, "
          f"firmware fs {fs:.0f} Hz), lost {dropped}.")
    if out:
        out.close()
        print(f"Saved {csv_path.resolve()}")
        print(f"Analyse with:\n  python recorder/analyzer.py {csv_path}")


def main() -> None:
    p = argparse.ArgumentParser(description="Record the EXG v8 serial stream to CSV")
    p.add_argument("--port", help="Serial port (default: auto-detect)")
    p.add_argument("--baud", type=int, default=230400)
    p.add_argument("--duration", type=float, default=0.0, help="Seconds to record (0 = until Ctrl-C)")
    p.add_argument("--label", default="", help="Short tag for the file name, e.g. eyes_closed")
    p.add_argument("--out", help="Output CSV path (default: data/v8/<timestamp>_<label>.csv)")
    p.add_argument("--mains", type=float, help="Override mains frequency (Hz)")
    p.add_argument("--check", action="store_true", help="Show live quality only, do not save")
    run(p.parse_args())


if __name__ == "__main__":
    main()
