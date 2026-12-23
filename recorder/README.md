# Recorder and live tools

| Script | Use it for |
|---|---|
| `recorder.py` | Save the serial stream to a CSV. See [docs/FIRMWARE.md](../docs/FIRMWARE.md) |
| `Live_EEG_viewer.py` | Live trace and FFT (ESP32, `/dev/ttyUSB0`) |
| `Live_EEG_viewer_v2.py` | The same, plus a rolling spectrogram |
| `Live_EEG_viewer_v3.py` | v2 for the Arduino UNO R4 (5 V, `/dev/ttyACM0`) |
| `clip_monitor.py` | Percentage of clipped samples, once a second, while adjusting electrodes |
| `eog_app.py` | Live eye-movement and blink detection with per-person training (needs `PyQt5`) |
| `eog_calibrate.py` | Eye-tracking calibration: follow the dot |

- The viewers' serial port and scaling are constants at the top of each file.
- The viewers read one value per line, so they do not work with v8 or v9 output.
- `Live_EEG_viewer_v3.py` assumes 12 bit, but the R4 sketch sends 14 bit. Set `ADC_MAX = 16383.0` there, or
  its voltages read about 4 times too high.

To look at a saved recording, see [analysis/](../analysis/README.md).
