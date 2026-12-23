"""Live clipping monitor: prints % of samples at ADC rails (0/4095) each second.

Use while adjusting electrodes/gain. Target: <1% clipped with eyes still.
Usage: python clip_monitor.py [/dev/ttyUSB0]
"""
import sys
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
BAUD_RATE = 115200
ADC_MIN, ADC_MAX = 0, 4095  # ESP32 12-bit ADC


def clip_pct(vals):
    return 100 * sum(v <= ADC_MIN or v >= ADC_MAX for v in vals) / len(vals) if vals else 0.0


def main():
    s = serial.Serial(PORT, BAUD_RATE, timeout=1)
    time.sleep(2)  # ESP32 resets on open
    s.reset_input_buffer()
    print(f"Monitoring {PORT}; Ctrl+C to stop")
    vals, t0 = [], time.time()
    while True:
        try:
            vals.append(float(s.readline().decode(errors="ignore").strip()))
        except ValueError:
            pass
        if time.time() - t0 >= 1:
            p = clip_pct(vals)
            tag = "NO DATA" if not vals else "GOOD" if p < 1 else "ok" if p < 10 else "CLIPPING"
            lo, hi = (min(vals), max(vals)) if vals else (0, 0)
            print(f"{p:5.1f}% clipped  n={len(vals):3d}  min={lo:4.0f} max={hi:4.0f}  "
                  f"{'#' * int(p / 2):<50} {tag}", flush=True)
            vals, t0 = [], time.time()


if __name__ == "__main__":
    assert clip_pct([0, 4095, 2000, 2000]) == 50 and clip_pct([]) == 0
    try:
        main()
    except KeyboardInterrupt:
        pass
