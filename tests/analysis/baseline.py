#!/usr/bin/env python3
"""
baseline.py -- run analyzer.py (v1) and analyzer_v2.py (v2) over data/EEG_Dataset.

Every dataset is reduced to single-channel idx,uV CSVs in <out>/inputs (v1 reads that schema
natively). v2 gets the same CSVs through a µV loader patched in for its ADC-count load_csv,
except PhysioNet, which v2 reads straight from the EDF.

Usage:
    python tests/analysis/baseline.py    # -> data/EEG_Dataset/baseline/{inputs,v1,v2}
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parents[2] / "analysis"  # where the analysers live
DATA = HERE.parent / "data" / "EEG_Dataset"
OUT = DATA / "baseline"
EDF_CHANNEL = "Oz"


def jobs():
    """Yield (name, µV signal, fs, edf path or None)."""
    import mne
    for edf in sorted((DATA / "physionet/eegmmidb").glob("S*/S*R0[12].edf")):
        raw = mne.io.read_raw_edf(edf, preload=True, verbose="error")
        raw.rename_channels(lambda n: n.strip(".").strip())
        yield f"physionet_{edf.stem}_{EDF_CHANNEL}", raw.get_data(picks=[EDF_CHANNEL])[0] * 1e6, raw.info["sfreq"], edf

    eye = pd.read_csv(DATA / "kaggle/robikscube__eye-state-classification-eeg-dataset/EEG_Eye_State_Classification.csv")
    for ch in ("O1", "O2"):
        yield f"eyestate_{ch}", eye[ch].to_numpy(float), len(eye) / 117.0, None  # 14980 samples over 117 s

    deap = pd.read_csv(DATA / "kaggle/samnikolas__eeg-dataset/features_raw.csv")
    for ch in ("O1", "Oz", "O2"):
        yield f"deap_{ch}", deap[ch].to_numpy(float), 128.0, None

    bonn = pd.read_csv(DATA / "kaggle/harunshimanto__epileptic-seizure-recognition/Epileptic Seizure Recognition.csv")
    bonn["chunk"] = bonn.iloc[:, 0].str.extract(r"^X(\d+)\.")[0].astype(int)
    bonn["seg"] = bonn.iloc[:, 0].str.replace(r"^X\d+\.", "", regex=True)
    for y in range(1, 6):  # first complete segment of each class, chunks re-joined in order
        cls = bonn[bonn.y == y]
        seg = cls.groupby("seg").filter(lambda g: len(g) == 23).seg.min()
        rows = cls[cls.seg == seg].sort_values("chunk")
        yield f"bonn_class{y}_{seg}", rows.filter(regex=r"^X\d+$").to_numpy(float).ravel(), 173.61, None

    a8 = pd.read_parquet(DATA / "huggingface/mihailoba__alpha8-synthetic-eeg/data/eeg.parquet")
    for subj, g in a8.groupby("subject"):
        yield f"alpha8_{subj}_O1", g.sort_values("time_s").O1.to_numpy(float), 250.0, None


def run(cmd: list[str], log: Path) -> bool:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=HERE)
    log.write_text(r.stdout + r.stderr)
    return r.returncode == 0


V2_SHIM = """
import sys, numpy as np, pandas as pd
sys.path.insert(0, {here!r})
import analyzer_v2 as v2
def load_uv(path, fs_override, gain):
    x = pd.read_csv(path).iloc[:, 1].to_numpy(float)
    clip = v2.clip_runs(x, x.min(), x.max(), v2.CLIP_MIN_RUN)
    return v2.Recording(x, x.copy(), fs_override, "uV", "uV", path.name, True, clip, notes=["idx,uV CSV via baseline.py"])
v2.load_csv = load_uv
sys.argv = ["analyzer_v2.py"] + sys.argv[1:]
v2.main()
"""


def main() -> None:
    for d in ("inputs", "v1", "v2"):
        (OUT / d).mkdir(parents=True, exist_ok=True)
    shim = [sys.executable, "-c", V2_SHIM.format(here=str(HERE))]
    failed = []
    for name, uv, fs, edf in jobs():
        csv = OUT / "inputs" / f"{name}.csv"
        pd.DataFrame({"idx": np.arange(len(uv)), "uV": uv}).to_csv(csv, index=False)
        ok1 = run([sys.executable, "analyzer.py", "--csv", str(csv), "--fs", f"{fs}",
                   "--output", str(OUT / "v1" / f"{name}.png")], OUT / "v1" / f"{name}.log")
        v2_args = ["--output", str(OUT / "v2" / f"{name}.png"), "--no-show"]
        if edf:
            ok2 = run([sys.executable, "analyzer_v2.py", "--file", str(edf), "--channel", EDF_CHANNEL, *v2_args],
                      OUT / "v2" / f"{name}.log")
        else:
            ok2 = run([*shim, "--file", str(csv), "--fs", f"{fs}", *v2_args], OUT / "v2" / f"{name}.log")
        print(f"{name:<40} {len(uv) / fs:6.1f} s @ {fs:7.2f} Hz   v1 {'ok' if ok1 else 'FAIL'}   v2 {'ok' if ok2 else 'FAIL'}")
        failed += [f"v1/{name}"] * (not ok1) + [f"v2/{name}"] * (not ok2)
    rows = []
    for j in sorted((OUT / "v2").glob("*.json")):
        d = json.loads(j.read_text())
        rows.append({"name": j.stem, "fs_hz": d["fs_hz"], "duration_s": d["duration_s"],
                     "clip_pct": d["clipping"]["pct"],
                     "artifact_windows": f'{d["artifacts"]["windows_flagged"]}/{d["artifacts"]["windows_total"]}',
                     **{f"{b}_pct": v["relative_pct"] for b, v in d["band_power"].items()}})
    pd.DataFrame(rows).round(2).to_csv(OUT / "v2_summary.csv", index=False)
    print(f"\nOutputs in {OUT}" + (f"\nFailed: {', '.join(failed)} (see .log files)" if failed else ""))


if __name__ == "__main__":
    main()
