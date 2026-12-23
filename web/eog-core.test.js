// node web/eog-core.test.js -- synthetic AC-coupled EOG through calibrate() + tracker()
const assert = require('assert');
const EOG = require('./eog-core.js');

const fs = 250, holdS = 2, tau = 0.4, gain = 300, offset = 8000;
const POS = { center: [0, 0], left: [-1, 0], right: [1, 0], up: [0, 1], down: [0, -1] };
const eyeSees = (p) => p[0];                                        // electrodes see horizontal only

let seed = 1;
const noise = () => ((seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5) * 40;   // +-20 counts

// gaze (40 ms saccade ramps) -> 1st-order high-pass (the Pill's AC coupling) -> + offset + noise
function synth(seq) {
  const raw = [], marks = [], a = tau / (tau + 1 / fs);
  let x1 = 0, y = 0, x = 0;
  for (const [label, secs] of seq) {
    marks.push({ i: raw.length, label });
    const target = eyeSees(POS[label]) * gain, delay = Math.round(0.2 * fs), ramp = Math.round(0.04 * fs);
    const from = x;
    for (let j = 0; j < secs * fs; j++) {
      x = j < delay ? from : j < delay + ramp ? from + (target - from) * (j - delay) / ramp : target;   // reaction time
      y = a * (y + x - x1); x1 = x;
      raw.push(offset + y + noise());
    }
  }
  return { raw, marks };
}

// truncated Gaussian: far inside the bounds = unchanged; past a bound = pulled inside
let [m, v] = EOG.truncate(0.1, 0.01, -1.25, 1.25);
assert(Math.abs(m - 0.1) < 1e-3 && Math.abs(v - 0.01) < 1e-3, 'truncate: no-op inside');
[m] = EOG.truncate(2, 0.02, -1.25, 1.25);
assert(m <= 1.25 && m > 1.0, 'truncate: clipped to bound');

// calibration: center, then (target, center) x 3
const calSeq = [['center', 4], ...[1, 2, 3].flatMap(() => ['left', 'right', 'up', 'down'].flatMap((t) => [[t, holdS], ['center', holdS]]))];
const c = synth(calSeq);
const cal = EOG.calibrate(c.raw, fs, c.marks, POS);
console.log(`axis ${cal.axis}, gain ${cal.gain.toFixed(0)} counts/half-screen, h q ${cal.h.quality.toFixed(1)}, v q ${cal.v.quality.toFixed(1)}, thresh ${cal.thresh.toFixed(0)}`);
assert.strictEqual(cal.axis, 'h', 'picks the axis the electrodes see');
assert(cal.gain > 0.5 * gain && cal.gain < 1.1 * gain, 'gain near the true step');
assert(cal.h.quality > 3, 'usable separation');

// live: center 3 s -> right 3 s -> center 3 s -> left 3 s; sample the estimate at the end of each hold
const live = synth([['center', 3], ['right', 3], ['center', 3], ['left', 3]]);
const track = EOG.tracker(cal);
let saccades = 0;
const ends = live.marks.map((mk, k) => (live.marks[k + 1] ? live.marks[k + 1].i : live.raw.length) - 1);
const at = {};
live.raw.forEach((r, i) => {
  const o = track(r);
  if (o.saccade) saccades++;
  const k = ends.indexOf(i);
  if (k >= 0) at[k] = o.x;
});
console.log(`estimates at end of holds: ${Object.values(at).map((x) => x.toFixed(2)).join(', ')}  (want 0, 1, 0, -1), saccades ${saccades}`);
assert(Math.abs(at[0]) < 0.2, 'center stays center (no false saccades in fixation)');
assert(at[1] > 0.7, 'right held 3 s stays right despite AC decay');
assert(Math.abs(at[2]) < 0.3, 'back to center');
assert(at[3] < -0.7, 'left');
assert.strictEqual(saccades, 3, 'exactly the three real saccades');
console.log('ok');
