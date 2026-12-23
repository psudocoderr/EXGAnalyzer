"""EXG Eye Control: live EOG gestures + artifact labeling (BioAmp EXG Pill, 1 channel).

    python eog_app.py [/dev/ttyUSB0]
    python eog_app.py --selfcheck          # offline test on synthetic data

1. Click "Train" and follow the cues (~100 s). It learns YOUR blink / look-left /
   look-right shapes (DSP features + a small LDA classifier) and saves eog_model.json.
2. Live: gestures move the pad (left/right) and double-blink selects. "Send keys"
   forwards them as Left/Right/Return via xdotool (X11/XWayland windows only).
3. Muscle (EMG), mains hum and clipping are flagged all the time; no training needed.
"Record" saves raw samples plus detected labels to eog_session_*.csv.

Gestures need electrodes that see eye movement: outer corners of both eyes for left/right.
"""
import os

os.environ.setdefault("QT_API", "pyqt5")

import json
import random
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfilt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from analyzer import mains_alias_freqs

PORT = next((a for a in sys.argv[1:] if not a.startswith("--")), "/dev/ttyUSB0")
BAUD_RATE = 115200
MODEL_PATH = Path(__file__).with_name("eog_model.json")

BUF_S = 150            # serial history kept in memory (training needs ~100 s)
VIEW_S = 6             # seconds shown on the plot
PROC_S = 10            # seconds filtered each tick (extra 4 s lets the causal filters settle)
TICK_MS = 100
EOG_BAND = (0.3, 10.0)     # Hz; eye movements/blinks. Also removes 50 Hz hum.
EMG_BAND = (20.0, 110.0)   # Hz; muscle. Mains lines notched out first.
HALF_WIN_S = 0.5           # event window = peak +/- this
LAG_S = 0.55               # detection latency: need HALF_WIN_S of data after the peak
REFRACT_S = {"blink": 0.35, "left": 1.2, "right": 1.2}  # left/right cover the look-back movement
DOUBLE_BLINK_S = 1.0
P_MIN = 0.6                # classifier confidence needed to fire
EMG_FACTOR = 3.0           # EMG flagged above this x its running median
CLASSES = ["rest", "blink", "left", "right"]

# training protocol
INIT_REST_S, CUE_S, GAP_S, TRAIN_REPS = 10.0, 2.0, 1.5, 8
CUE_TEXT = {"blink": "BLINK once", "left": "◀  look LEFT, then back", "right": "look RIGHT, then back  ▶"}


# ------------------------------------------------------------------ signal core (no Qt)

class Dsp:
    """Causal filters, so training (offline) and live (end of buffer) see the same shapes."""

    def __init__(self, fs):
        self.fs = fs
        nyq = fs / 2
        notches = [butter(2, [f - 2, f + 2], "bandstop", fs=fs, output="sos") for f in mains_alias_freqs(fs)]
        self.notch = np.vstack(notches) if notches else None
        self.eog = butter(2, EOG_BAND, "bandpass", fs=fs, output="sos")
        self.emg = butter(4, [EMG_BAND[0], min(EMG_BAND[1], nyq - 5)], "bandpass", fs=fs, output="sos")

    def run(self, x):
        y = x - np.median(x[: int(self.fs)])
        if self.notch is not None:
            y = sosfilt(self.notch, y)
        return sosfilt(self.eog, y), sosfilt(self.emg, y)


def rms_envelope(x, fs, win_s=0.1):
    m = max(1, int(win_s * fs))
    return np.sqrt(np.convolve(x * x, np.ones(m) / m, "same"))


def features(w, e, fs):
    """Window centred on the peak -> shape features (counts are gain-dependent, so train per session)."""
    d = np.diff(w) * fs
    imax, imin = int(np.argmax(w)), int(np.argmin(w))
    peak = abs(w[len(w) // 2])
    return np.array([
        w.max(), w.min(),
        np.sign(imin - imax),                       # +: up-then-down, -: down-then-up
        d.max(), d.min(),
        np.mean(np.abs(w) > peak / 2) * len(w) / fs,  # time spent above half peak (blinks are short)
        np.log1p(np.sqrt(np.mean(e * e))),          # EMG burst during the event (blinks twitch muscle)
    ])


def lda_fit(X, y, reg=0.1):
    classes = sorted(set(y))
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    means = np.array([Z[y == c].mean(0) for c in classes])
    S = sum(np.cov(Z[y == c].T, bias=True) * np.sum(y == c) for c in classes) / len(Z)
    S = (1 - reg) * S + reg * np.eye(Z.shape[1])  # shrinkage: only ~8 trials per class
    W = means @ np.linalg.inv(S)
    prior = np.array([np.mean(y == c) for c in classes])
    b = -0.5 * np.sum(W * means, 1) + np.log(prior)
    return {"classes": classes, "mu": mu.tolist(), "sd": sd.tolist(), "W": W.tolist(), "b": b.tolist()}


def lda_predict(m, f):
    s = np.array(m["W"]) @ ((f - np.array(m["mu"])) / np.array(m["sd"])) + np.array(m["b"])
    p = np.exp(s - s.max())
    p /= p.sum()
    k = int(np.argmax(p))
    return m["classes"][k], float(p[k])


def extract(eog, emg, fs, base, marks):
    """marks: [(abs_sample_index, kind)] with kind in init/rest/blink/left/right/end."""
    H = int(HALF_WIN_S * fs)
    X, y, ext = [], [], []

    def take(lo, hi, label):
        lo, hi = max(lo, H), min(hi, len(eog) - H)
        if hi <= lo:
            return
        j = lo + int(np.argmax(np.abs(eog[lo:hi])))
        X.append(features(eog[j - H:j + H], emg[j - H:j + H], fs))
        y.append(label)
        ext.append(abs(eog[j]))

    one = int(fs)
    for (a, kind), (b, _) in zip(marks, marks[1:]):
        i, e = a - base, b - base
        if kind == "init":
            for s in range(i + 2 * one, e - one + 1, one):  # skip 2 s: filters settling
                take(s, s + one, "rest")
        elif kind == "rest":
            take(i + int(0.7 * fs), e, "rest")  # after the look-back from the previous cue
        elif kind in REFRACT_S:
            take(i + int(0.15 * fs), e, kind)
    return np.array(X), np.array(y), np.array(ext)


def train(eog, emg, fs, base, marks):
    X, y, ext = extract(eog, emg, fs, base, marks)
    if len(set(y)) < len(CLASSES):
        raise ValueError(f"not enough trials: {sorted(set(y))}")
    rest, ev = ext[y == "rest"], ext[y != "rest"]
    r95, e10 = np.percentile(rest, 95), np.percentile(ev, 10)
    separable = e10 > r95
    gate = (r95 + e10) / 2 if separable else 1.5 * r95
    m = lda_fit(X, y)
    loo = np.mean([lda_predict(lda_fit(np.delete(X, i, 0), np.delete(y, i)), X[i])[0] == y[i]
                   for i in range(len(y))])
    m.update(gate=float(gate), loo_acc=float(loo), separable=bool(separable), fs=float(fs),
             n={c: int(np.sum(y == c)) for c in CLASSES})
    return m


class Detector:
    """Fires once per peak: a sample that is the largest |EOG| within +/-HALF_WIN_S and above the gate."""

    def __init__(self, model):
        self.model = model
        self.next_c = 0
        self.block_until = 0

    def step(self, count, eog, emg, fs):
        if not self.model:
            return None
        H, lag, n = int(HALF_WIN_S * fs), int(LAG_S * fs), len(eog)
        base = count - n
        lo, hi = max(self.next_c - base, H), n - lag
        if hi <= lo:
            return None
        self.next_c = base + hi
        # ponytail: one candidate per tick (100 ms); two peaks inside one tick keep only the larger
        j = lo + int(np.argmax(np.abs(eog[lo:hi])))
        w = eog[j - H:j + H]
        if abs(int(np.argmax(np.abs(w))) - H) > 1 or abs(eog[j]) < self.model["gate"] or base + j < self.block_until:
            return None
        label, p = lda_predict(self.model, features(w, emg[j - H:j + H], fs))
        if label == "rest" or p < P_MIN:
            return None
        self.block_until = base + j + int(REFRACT_S[label] * fs)
        return label, p, base + j


def hum_pct(x, fs):
    p = np.abs(np.fft.rfft(x - x.mean())) ** 2
    f = np.fft.rfftfreq(len(x), 1 / fs)
    band = np.zeros(len(f), bool)
    for f0 in mains_alias_freqs(fs):
        band |= np.abs(f - f0) < 2
    return 100 * p[band].sum() / max(p[1:].sum(), 1e-12)


# ------------------------------------------------------------------ serial

class Stream:
    def __init__(self, port):
        import serial
        self.ser = serial.Serial(port, BAUD_RATE, timeout=1)
        self.buf = deque(maxlen=int(BUF_S * 260))
        self.times = deque(maxlen=int(BUF_S * 260))
        self.count = 0
        self.lock = threading.Lock()
        self.rec = None
        self.alive = True
        self.error = ""
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        time.sleep(2)  # ESP32 resets when the port opens
        self.ser.reset_input_buffer()
        end = time.time() + 0.5
        while time.time() < end:  # drain the USB adapter's backlog
            self.ser.readline()
        while self.alive:
            try:
                line = self.ser.readline()
            except Exception as e:  # unplugged
                self.error, self.alive = str(e), False
                break
            try:
                v = float(line.decode(errors="ignore").strip().split(",")[0])  # multi-channel fw: ch1
            except ValueError:
                continue
            now = time.time()
            with self.lock:
                self.buf.append(v)
                self.times.append(now)
                self.count += 1
                if self.rec is not None:
                    self.rec.append((self.count, now, v))

    def snapshot(self):
        with self.lock:
            return self.count, np.array(self.buf), np.array(self.times)

    def close(self):
        self.alive = False
        self.ser.close()


def estimate_fs(ts):
    k = min(len(ts), 2400)
    return (k - 1) / (ts[-1] - ts[-k]) if k > 240 else None


# ------------------------------------------------------------------ GUI

def run_app():
    from PyQt5 import QtCore, QtGui, QtWidgets
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure

    COLORS = {"blink": "tab:blue", "left": "tab:green", "right": "tab:orange", "EMG": "tab:red"}
    big = QtGui.QFont()
    big.setPointSize(22)

    class App(QtWidgets.QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("EXG Eye Control")
            self.stream = Stream(PORT)
            self.model = json.loads(MODEL_PATH.read_text()) if MODEL_PATH.exists() else None
            self.det = Detector(self.model)
            self.dsp = None
            self.events = deque(maxlen=200)       # (abs_idx, label)
            self.emg_spans = deque(maxlen=50)     # [start_abs, end_abs or None]
            self.emg_hist = deque(maxlen=600)
            self.pad, self.last_blink = 2, -1e9
            self.train_steps = None

            root = QtWidgets.QWidget()
            self.setCentralWidget(root)
            v = QtWidgets.QVBoxLayout(root)
            self.status = QtWidgets.QLabel("connecting...")
            v.addWidget(self.status)

            h = QtWidgets.QHBoxLayout()
            v.addLayout(h, 1)
            self.fig = Figure(figsize=(9, 5), tight_layout=True)
            self.canvas = FigureCanvasQTAgg(self.fig)
            h.addWidget(self.canvas, 3)
            self.log = QtWidgets.QListWidget()
            h.addWidget(self.log, 1)
            self.ax1, self.ax2 = self.fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": [3, 1]})
            self.l_eog, = self.ax1.plot([], [], lw=1, color="k")
            self.l_gp, = self.ax1.plot([], [], "--", lw=0.7, color="gray")
            self.l_gn, = self.ax1.plot([], [], "--", lw=0.7, color="gray")
            self.l_emg, = self.ax2.plot([], [], lw=1, color="tab:red")
            self.l_emgt, = self.ax2.plot([], [], "--", lw=0.7, color="gray")
            self.ax1.set_ylabel("EOG (counts)")
            self.ax2.set_ylabel("EMG RMS")
            self.ax2.set_xlabel("seconds")
            self.ax1.set_xlim(-VIEW_S, 0)
            self.artists = []

            self.cue = QtWidgets.QLabel("", alignment=QtCore.Qt.AlignCenter)
            self.cue.setFont(big)
            self.cue.setMinimumHeight(60)
            v.addWidget(self.cue)

            pad = QtWidgets.QHBoxLayout()
            self.cells = []
            for i in range(5):
                c = QtWidgets.QLabel(str(i + 1), alignment=QtCore.Qt.AlignCenter)
                c.setFont(big)
                c.setMinimumSize(80, 60)
                pad.addWidget(c)
                self.cells.append(c)
            v.addLayout(pad)
            self.draw_pad()

            row = QtWidgets.QHBoxLayout()
            v.addLayout(row)
            self.btn_train = QtWidgets.QPushButton("Train (~100 s)")
            self.btn_train.clicked.connect(self.start_training)
            self.btn_rec = QtWidgets.QPushButton("Record")
            self.btn_rec.setCheckable(True)
            self.btn_rec.toggled.connect(self.toggle_record)
            self.chk_keys = QtWidgets.QCheckBox("Send keys (← → Enter)")
            self.chk_keys.setEnabled(bool(shutil.which("xdotool")))
            self.chk_keys.setToolTip("xdotool: reaches X11/XWayland windows, not native Wayland apps")
            for w in (self.btn_train, self.btn_rec, self.chk_keys):
                row.addWidget(w)
            row.addStretch()

            self.say(f"model: {self.model_summary()}" if self.model else "no model yet: click Train")
            self.timer = QtCore.QTimer(self, timeout=self.tick)
            self.timer.start(TICK_MS)

        # -------- helpers
        def say(self, msg, color=None):
            item = QtWidgets.QListWidgetItem(time.strftime("%H:%M:%S ") + msg)
            if color:
                item.setForeground(QtGui.QColor(color))
            self.log.insertItem(0, item)

        def model_summary(self):
            m = self.model
            return f"LOO acc {100 * m['loo_acc']:.0f}%, gate {m['gate']:.0f}" + ("" if m["separable"] else " (WEAK)")

        def draw_pad(self, flash=False):
            for i, c in enumerate(self.cells):
                sel = i == self.pad
                bg = ("#3c3" if flash else "#fc3") if sel else "#ddd"
                c.setStyleSheet(f"background:{bg}; border-radius:8px; color:black")

        def key(self, k):
            if self.chk_keys.isChecked():
                subprocess.Popen(["xdotool", "key", k])

        # -------- main loop
        def tick(self):
            if not self.stream.alive:
                self.status.setText(f"<b style='color:red'>serial lost: {self.stream.error}</b>")
                return
            count, x, ts = self.stream.snapshot()
            fs = estimate_fs(ts) if len(ts) else None
            if not fs or len(x) < PROC_S * fs:
                self.status.setText(f"buffering... {len(x)} samples")
                return
            if self.dsp is None or abs(self.dsp.fs - fs) > 2:
                self.dsp = Dsp(fs)
            seg = x[-int(PROC_S * fs):]
            eog, emg = self.dsp.run(seg)
            env = rms_envelope(emg, fs)
            base = count - len(seg)

            # artifacts (always on)
            last2 = x[-int(2 * fs):]
            clip = 100 * np.mean((last2 <= 0) | (last2 >= 4095))
            hum = hum_pct(last2, fs)
            cur = env[-int(0.3 * fs):].mean()
            self.emg_hist.append(cur)
            thr = EMG_FACTOR * np.median(self.emg_hist)
            open_span = self.emg_spans and self.emg_spans[-1][1] is None
            if cur > thr and len(self.emg_hist) > 30 and not open_span:
                self.emg_spans.append([count, None])
                self.say("EMG (muscle) artifact", COLORS["EMG"])
            elif cur < 0.7 * thr and open_span:
                self.emg_spans[-1][1] = count

            # gestures
            if not self.train_steps:
                hit = self.det.step(count, eog, emg, fs)
                if hit:
                    self.on_gesture(*hit)

            bad = "color:red" if clip > 5 or hum > 60 else ""
            model = self.model_summary() if self.model else "untrained"
            self.status.setText(
                f"<span style='{bad}'>fs {fs:.0f} Hz | clipped {clip:.0f}% | hum {hum:.0f}%</span>"
                f" | EMG {cur:.0f} (flag &gt; {thr:.0f}) | model: {model}"
                + (" | <b style='color:red'>REC</b>" if self.stream.rec is not None else ""))
            self.plot(eog, env, thr, fs, count)

        def plot(self, eog, env, thr, fs, count):
            n = int(VIEW_S * fs)
            t = (np.arange(n) - n) / fs
            e = eog[-n:]
            self.l_eog.set_data(t, e)
            self.l_emg.set_data(t, env[-n:])
            self.l_emgt.set_data([-VIEW_S, 0], [thr, thr])
            gate = self.model["gate"] if self.model else None
            if gate:
                self.l_gp.set_data([-VIEW_S, 0], [gate, gate])
                self.l_gn.set_data([-VIEW_S, 0], [-gate, -gate])
            lim = max(np.percentile(np.abs(e), 99.5) * 1.3, (gate or 0) * 1.5, 10)
            self.ax1.set_ylim(-lim, lim)
            self.ax2.set_ylim(0, max(env[-n:].max(), thr) * 1.2 + 1e-9)
            for a in self.artists:
                a.remove()
            self.artists = []
            for idx, lab in self.events:
                tx = (idx - count) / fs
                if tx > -VIEW_S:
                    self.artists.append(self.ax1.axvline(tx, color=COLORS[lab], lw=2, alpha=0.6))
                    self.artists.append(self.ax1.text(tx, lim * 0.85, lab, color=COLORS[lab], ha="center"))
            for s, e_ in self.emg_spans:
                a, b = (s - count) / fs, ((e_ or count) - count) / fs
                if b > -VIEW_S:
                    self.artists.append(self.ax2.axvspan(max(a, -VIEW_S), b, color=COLORS["EMG"], alpha=0.2))
            self.canvas.draw_idle()

        def on_gesture(self, label, p, idx):
            self.events.append((idx, label))
            self.say(f"{label}  (p={p:.2f})", COLORS[label])
            now = time.time()
            if label == "left":
                self.pad = max(0, self.pad - 1)
                self.key("Left")
            elif label == "right":
                self.pad = min(len(self.cells) - 1, self.pad + 1)
                self.key("Right")
            elif now - self.last_blink < DOUBLE_BLINK_S:
                self.say(f"double blink: selected {self.pad + 1}", "black")
                self.key("Return")
                self.last_blink = -1e9
                self.draw_pad(flash=True)
                QtCore.QTimer.singleShot(400, self.draw_pad)
                return
            else:
                self.last_blink = now
            self.draw_pad()

        # -------- training
        def start_training(self):
            count, x, ts = self.stream.snapshot()
            if not estimate_fs(ts) if len(ts) else True:
                self.say("not streaming yet", "red")
                return
            trials = [c for c in CLASSES[1:] for _ in range(TRAIN_REPS)]
            random.shuffle(trials)
            self.train_steps = [("Relax, look at the centre, don't blink", INIT_REST_S, "init")]
            for t in trials:
                self.train_steps += [(CUE_TEXT[t], CUE_S, t), ("●  centre", GAP_S, "rest")]
            self.train_marks = []
            self.btn_train.setEnabled(False)
            self.say("training started: follow the cues, head still")
            self.next_step()

        def next_step(self):
            if not self.stream.alive:
                self.train_steps = None
                self.btn_train.setEnabled(True)
                return
            if not self.train_steps:
                return self.finish_training()
            text, dur, kind = self.train_steps.pop(0)
            self.train_marks.append((self.stream.count, kind))
            left = sum(s[1] for s in self.train_steps)
            self.cue.setText(f"{text}   <span style='font-size:12pt;color:gray'>{left:.0f} s left</span>")
            QtCore.QTimer.singleShot(int(dur * 1000), self.next_step)

        def finish_training(self):
            self.train_marks.append((self.stream.count, "end"))
            self.train_steps = None
            self.btn_train.setEnabled(True)
            self.cue.setText("")
            count, x, ts = self.stream.snapshot()
            fs = estimate_fs(ts)
            eog, emg = Dsp(fs).run(x)
            try:
                m = train(eog, emg, fs, count - len(x), self.train_marks)
            except ValueError as e:
                return self.say(f"training failed: {e}", "red")
            stamp = time.strftime("%H%M%S")
            first = self.train_marks[0][0] - (count - len(x))
            np.savetxt(f"eog_train_{stamp}.csv", np.c_[ts[first:] - ts[first], x[first:]],
                       delimiter=",", header="t,value", comments="", fmt=["%.4f", "%.0f"])
            m["train_file"] = f"eog_train_{stamp}.csv"
            m["marks"] = [(a - self.train_marks[0][0], k) for a, k in self.train_marks]
            MODEL_PATH.write_text(json.dumps(m, indent=1))
            self.model = m
            self.det = Detector(m)
            self.say(f"trained: {self.model_summary()}, saved {MODEL_PATH.name}", "green")
            if not m["separable"]:
                self.say("gestures barely differ from rest: check electrode placement", "red")

        # -------- recording
        def toggle_record(self, on):
            if on:
                self.stream.rec = []
                self.btn_rec.setText("Stop recording")
                return
            rec, self.stream.rec = self.stream.rec, None
            self.btn_rec.setText("Record")
            if not rec:
                return
            labels = {idx: lab for idx, lab in self.events}
            for s, e in self.emg_spans:
                labels.setdefault(s, "EMG_start")
                if e:
                    labels.setdefault(e, "EMG_end")
            name = time.strftime("eog_session_%H%M%S.csv")
            t0 = rec[0][1]
            with open(name, "w") as f:
                f.write("t,value,label\n")
                for idx, t, v in rec:
                    f.write(f"{t - t0:.4f},{v:.0f},{labels.get(idx, '')}\n")
            self.say(f"saved {name} ({len(rec)} samples)")

        def closeEvent(self, ev):
            self.stream.close()
            super().closeEvent(ev)

    app = QtWidgets.QApplication(sys.argv)
    try:
        w = App()
    except Exception as e:
        sys.exit(f"cannot open {PORT}: {e}")
    w.resize(1200, 800)
    w.show()
    sys.exit(app.exec_())


# ------------------------------------------------------------------ self-check

def _selfcheck():
    """Synthetic session through the real Dsp -> train -> Detector path."""
    fs, rng = 240.0, np.random.default_rng(0)

    def synth(events, T):
        t = np.arange(0, T, 1 / fs)
        s = rng.normal(0, 15, len(t))
        g = lambda t0, sd: np.exp(-(t - t0) ** 2 / (2 * sd ** 2))
        for lab, t0 in events:
            if lab == "blink":
                s += 500 * g(t0, 0.06)
            elif lab == "left":
                s += -300 * g(t0, 0.1) + 240 * g(t0 + 0.45, 0.1)
            elif lab == "right":
                s += 300 * g(t0, 0.1) - 240 * g(t0 + 0.45, 0.1)
        return 2000 + s + 400 * np.sin(2 * np.pi * 50 * t) + 30 * t  # hum + drift

    # training session laid out exactly like the GUI protocol
    trials = [c for c in CLASSES[1:] for _ in range(TRAIN_REPS)]
    random.Random(0).shuffle(trials)
    marks, events, t0 = [(0, "init")], [], INIT_REST_S
    for lab in trials:
        marks += [(int(t0 * fs), lab), (int((t0 + CUE_S) * fs), "rest")]
        events.append((lab, t0 + 0.4))
        t0 += CUE_S + GAP_S
    marks.append((int(t0 * fs), "end"))
    raw = synth(events, t0 + 1)
    eog, emg = Dsp(fs).run(raw)
    m = train(eog, emg, fs, 0, marks)
    assert m["separable"] and m["loo_acc"] > 0.9, m

    # live: feed growing buffers tick by tick, as the GUI does
    r = random.Random(1)
    seq = [r.choice(CLASSES[1:]) for _ in range(15)]
    start = PROC_S + 2  # events start after the first full buffer
    raw = synth([(lab, start + 3 * i) for i, lab in enumerate(seq)], start + 3 * len(seq) + 2)
    det, got, step = Detector(m), [], int(fs * TICK_MS / 1000)
    for n in range(int(PROC_S * fs), len(raw), step):
        e, mg = Dsp(fs).run(raw[n - int(PROC_S * fs):n])
        hit = det.step(n, e, mg, fs)
        if hit:
            got.append(str(hit[0]))
    assert got == seq, (seq, got)
    print(f"selfcheck ok: LOO {m['loo_acc']:.2f}, gate {m['gate']:.0f}, live {len(got)}/{len(seq)} correct")


if __name__ == "__main__":
    _selfcheck() if "--selfcheck" in sys.argv else run_app()
