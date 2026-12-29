// T10 native sweeps can lose the phase branch without losing the ratio.
// Code 7 still rejects this row for any calculation requiring a phasor.
export const GAIN_ONLY = 7;

export function gainOnly(p) {
  return p?.code === GAIN_ONLY && p.phase === null && Number.isFinite(p.gain) && Math.abs(p.gain) <= 300;
}

export function hasGain(p) {
  return (gainOnly(p) || (p?.code === 0 && Number.isFinite(p.gain) && Number.isFinite(p.phase))) &&
    Number.isFinite(p.hz) && p.hz > 0;
}

// The X axis and record selection use the generator command. Two ordered
// commands need not yield an increasing pair of observed frequencies.
// Keep both rows, but never interpolate across such an interval.
export function frequencyGap(a, b) {
  return !!b.gapBefore || (Number.isFinite(a?.measuredHz) && Number.isFinite(b.measuredHz) &&
    b.measuredHz <= a.measuredHz);
}

// Converting two opposite phasors to degrees and subtracting can produce
// 179.99999999999997°. Cover roundoff across subtraction and one wrap.
// This numerical bound is distinct from the measurement uncertainty.
export function resolvedPhaseStep(degrees) {
  return Math.abs(degrees) < 180 - 2 * Number.EPSILON * 360;
}
