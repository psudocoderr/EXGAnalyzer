# Scripts

Helpers that use the filters in [`analysis/`](../analysis/README.md). Run them from the top of the repo.

| Script | What it does |
|---|---|
| `qc.py` | Scores a recording PASS/FAIL against [docs/TESTING.md](../docs/TESTING.md) |
| `eog_app.py` | Live eye-movement and blink detection with per-person training (needs `PyQt5`) |
| `test_filter.py`, `test_simple_analyser.py` | Check the filters on synthetic signals; each prints `ok` |

```bash
python scripts/qc.py data/v8/T0a/*.csv
python scripts/eog_app.py /dev/ttyUSB0
python scripts/test_filter.py
```
