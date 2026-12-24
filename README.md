# EXGAnalyzer: ESP32 + ADS1015, unfiltered serial

Single-channel recorder using a [BioAmp EXG Pill](https://github.com/upsidedownlabs/BioAmp-EXG-Pill) and an
external ADS1015 ADC. The board streams unfiltered values over USB serial, and filtering is done on the computer.

This branch holds only this version. The main project, with the full guide and the other versions, is on
[`main`](https://github.com/psudocoderr/EXGAnalyzer/tree/main).

> **Experimental.** Research/educational project, not a medical device.

| Path | Contents |
|---|---|
| `firmware/nodemcu32s_eeg_serial_nofilters/` | The sketch |
| `recorder/recorder.py` | Saves the serial stream to a CSV |
| `recorder/analyzer.py` | Plots raw signal, filtered signal, spectrum and spectrogram |
| `data/` | Your recordings (gitignored) |

## Wiring

| From | To |
|---|---|
| ADS1015 VDD, GND | ESP32 3V3, GND |
| ADS1015 ADDR | GND (address 0x48) |
| ADS1015 SDA / SCL / ALERT-RDY | GPIO5 / GPIO6 / GPIO4 |
| Pill VCC, GND | 5 V (VIN), GND |
| Pill OUT | AIN0, through a 1 kΩ / 2.2 kΩ divider when the Pill runs on 5 V |
| 3V3 through a 10 kΩ / 10 kΩ divider (1.65 V) | AIN1 |

> **On a NodeMCU-32S or other classic ESP32, change the pins before flashing.** GPIO6 belongs to the flash chip
> there, and using it will crash the board. Set `SDA_PIN` to 25 and `SCL_PIN` to 26, and wire to match. The
> default pins suit an ESP32-S3.

ALERT/RDY must be connected: the sketch sends nothing without it.

## Use

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

arduino-cli compile --fqbn esp32:esp32:esp32s3 -u -p /dev/ttyACM0 firmware/nodemcu32s_eeg_serial_nofilters
python recorder/recorder.py --port /dev/ttyACM0 --duration 60
python recorder/analyzer.py --csv data/ads1015/eeg_session_<timestamp>.csv
```

Use `--fqbn esp32:esp32:nodemcu-32s` for a NodeMCU-32S. The port may be `/dev/ttyUSB0`.

## Signal

- **Output:** `idx,mv` at 115200 baud. `idx` counts samples, and `mv` is AIN0 - AIN1 (±2048 mV range).
- **Rate:** about 254 Hz, from averaging 13 conversions at 3300 per second. The ADS1015's clock can be off by up
  to 10%, so the recorder measures the real rate and reports dropped samples.
- **Filters:** none on the board. The analyser applies a 50 Hz notch and a 0.5-45 Hz band-pass to the filtered
  plot only; its spectrum and spectrogram show the raw signal.
- **Keep `USE_DIFFERENTIAL` at 1.** The single-ended setting turns off the ALERT/RDY signal the sketch waits for.

## Safety

Run the circuit from a battery, or a laptop on battery with its charger unplugged. Never connect electrodes to a
person while the device is attached to mains-powered equipment.

## License

[MIT](LICENSE). Parts of the project's history derive from
[upsidedownlabs/BioSignal-Recorder](https://github.com/upsidedownlabs/BioSignal-Recorder)
(MIT, see [docs/third-party/upsidedownlabs-LICENSE](docs/third-party/upsidedownlabs-LICENSE)).
