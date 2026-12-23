// EOG gaze by saccade integration -- no DOM, so eog.html and `node eog-core.test.js` run the same code.
//
// After Hladek, Porr & Brimijoin 2018, "Real-time estimation of horizontal gaze angle by saccade
// integration using in-ear electrooculography", PLOS ONE, doi:10.1371/journal.pone.0190420 (SACCINT):
//   - slide a ~273 ms window over the signal; a saccade is a step centred in the window whose size is
//     between a minimum and a maximum;
//   - gaze = running sum of detected saccades (gain-scaled), held as a Gaussian (mean, variance):
//     each saccade adds its size to the mean and a fixed noise to the variance, then the Gaussian is
//     truncated to the physical bounds (+-EA). No leak; fixations add nothing.
// Why it suits the AC-coupled BioAmp EXG Pill: only the fast step of each saccade is used, so the
// Pill's decay back to baseline during a held gaze (and slow drift) doesn't move the estimate.
//
// Deviations from the paper, to stay small and real-time in a browser:
//   - step size = mean(last third of window) - mean(first third) instead of an iterative sigmoid fit;
//     "centred in the window" = that step size peaking (local max of |step|), plus a refractory window;
//   - gain fitted from the calibration dot's known jumps (least squares through 0) -- no eye tracker;
//   - positions in half-screens (-1..1 = calibration targets), not degrees.

const EOG = (() => {
  const LOWPASS_HZ = 8;       // EOG lives below ~10 Hz; also kills 50 Hz hum
  const WINDOW_S = 0.28;      // paper: 273 ms (23 samples at 83.34 Hz)
  const MIN_JUMP = 0.35;      // smallest accepted saccade, half-screens (paper N_min, tuned 8-9 deg of +-35)
  const MAX_JUMP = 2.6;       // largest: edge to edge
  const BOUND = 1.25;         // +-EA: gaze can't leave the screen by much
  const STEP_VAR = 0.02;      // N_s: variance added per saccade, half-screens^2

  function lowpass(fs, fc = LOWPASS_HZ) {      // RBJ biquad, Q = 0.707
    const w = 2 * Math.PI * fc / fs, al = Math.sin(w) / (2 * Math.SQRT1_2), c = Math.cos(w), a0 = 1 + al;
    const b0 = (1 - c) / 2 / a0, b1 = (1 - c) / a0, a1 = -2 * c / a0, a2 = (1 - al) / a0;
    let x1 = 0, x2 = 0, y1 = 0, y2 = 0, primed = false;
    return (x) => {
      if (!primed) { x1 = x2 = y1 = y2 = x; primed = true; }   // start settled, no step at sample 0
      const y = b0 * x + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2;
      x2 = x1; x1 = x; y2 = y1; y1 = y;
      return y;
    };
  }

  // raw counts -> step size across the window (counts), one per sample. Delay ~ WINDOW_S / 2.
  function stepper(fs) {
    const lp = lowpass(fs), n = Math.round(WINDOW_S * fs), k = Math.max(1, Math.round(n / 3)), ring = [];
    return (raw) => {
      ring.push(lp(raw));
      if (ring.length > n) ring.shift();
      if (ring.length < n) return 0;
      let head = 0, tail = 0;
      for (let j = 0; j < k; j++) { head += ring[j]; tail += ring[n - 1 - j]; }
      return (tail - head) / k;
    };
  }

  // Gaussian truncated to [lo, hi] -> its mean and variance (Abramowitz-Stegun erf, |err| < 1.5e-7)
  const erf = (x) => {
    const s = Math.sign(x), t = 1 / (1 + 0.3275911 * Math.abs(x));
    return s * (1 - ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x));
  };
  const phi = (z) => Math.exp(-z * z / 2) / Math.sqrt(2 * Math.PI), Phi = (z) => (1 + erf(z / Math.SQRT2)) / 2;
  function truncate(mean, variance, lo, hi) {
    const sd = Math.sqrt(variance), a = (lo - mean) / sd, b = (hi - mean) / sd, Z = Phi(b) - Phi(a);
    if (Z < 1e-9) { const m = Math.min(hi, Math.max(lo, mean)); return [m, variance]; }
    const r = (phi(a) - phi(b)) / Z;
    return [mean + sd * r, variance * Math.max(0.05, 1 + (a * phi(a) - b * phi(b)) / Z - r * r)];
  }

  // Shared detector: feed step sizes, get a signed saccade (counts) when |step| peaks above thresh.
  function detector(fs, thresh) {
    const refr = Math.round(WINDOW_S * fs);
    let s2 = 0, s1 = 0, since = Infinity;
    return (s) => {
      since++;
      const hit = Math.abs(s1) >= thresh && Math.abs(s1) >= Math.abs(s2) && Math.abs(s1) > Math.abs(s) && since > refr;
      const out = hit ? s1 : 0;
      if (hit) since = 0;
      s2 = s1; s1 = s;
      return out;
    };
  }

  const mean = (a) => a.reduce((s, v) => s + v, 0) / a.length;
  const median = (a) => { const b = [...a].sort((p, q) => p - q), m = b.length >> 1; return b.length % 2 ? b[m] : (b[m - 1] + b[m]) / 2; };

  // raw: counts; marks: [{i: sample index, label: center|left|right|up|down}]; pos: label -> [x, y]
  function calibrate(raw, fs, marks, pos) {
    const st = stepper(fs), s = raw.map(st);
    const lag = Math.round(WINDOW_S * fs / 2);

    // step noise during fixations: last 40 % of each hold, well after the jump
    const quiet = [];
    marks.forEach(({ i }, k) => {
      const end = marks[k + 1] ? marks[k + 1].i : s.length;
      for (let j = Math.round(end - 0.4 * (end - i)); j < end; j++) quiet.push(Math.abs(s[j]));
    });
    const floor = median(quiet) * 1.4826 + 1;   // robust sigma of the step signal at rest

    // per jump: biggest step (signed) in the 0.1-0.7 s after the dot moved (reaction + window lag)
    const jumps = marks.slice(1).map(({ i, label }, k) => {
      const w = s.slice(i + Math.round(0.1 * fs) + lag, i + Math.round(0.7 * fs) + lag);
      const peak = w.reduce((m, v) => (Math.abs(v) > Math.abs(m) ? v : m), 0);
      const from = pos[marks[k].label], to = pos[label];
      return { peak, dx: to[0] - from[0], dy: to[1] - from[1] };
    });

    const fit = (key) => {
      const use = jumps.filter((j) => j[key] !== 0);
      if (!use.length) return { gain: 0, noise: Infinity, quality: 0 };
      const gain = use.reduce((a, j) => a + j.peak * j[key], 0) / use.reduce((a, j) => a + j[key] ** 2, 0);
      const noise = Math.sqrt(mean(use.map((j) => (j.peak - gain * j[key]) ** 2))) + 1;
      return { gain, noise, quality: Math.abs(gain) / noise };
    };
    const h = fit('dx'), v = fit('dy');
    const axis = h.quality >= v.quality ? 'h' : 'v', gain = (axis === 'h' ? h : v).gain;
    const thresh = Math.max(MIN_JUMP * Math.abs(gain), 3 * floor);   // counts
    return { method: 'saccint', fs, axis, gain, thresh, floor, h, v, jumps };
  }

  // Live: raw counts in -> {x: gaze along cal.axis in half-screens, sd, saccade (0 or size)}.
  function tracker(cal) {
    const st = stepper(cal.fs), det = detector(cal.fs, cal.thresh);
    let x = 0, variance = STEP_VAR;
    const t = (raw) => {
      const sac = det(st(raw)) / (cal.gain || 1);
      if (sac && Math.abs(sac) <= MAX_JUMP) [x, variance] = truncate(x + sac, variance + STEP_VAR, -BOUND, BOUND);
      return { x, sd: Math.sqrt(variance), saccade: Math.abs(sac) <= MAX_JUMP ? sac : 0 };
    };
    t.recenter = () => { x = 0; variance = STEP_VAR; };   // user looks at center and presses a key
    return t;
  }

  return { lowpass, stepper, detector, truncate, calibrate, tracker, WINDOW_S, BOUND };
})();

if (typeof module !== 'undefined') module.exports = EOG;
