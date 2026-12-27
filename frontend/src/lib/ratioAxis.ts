/** A value axis's bounds, its tick step and the decimals of a percent that tell its ticks apart. */
export type ValueAxis = { min: number; max: number; interval: number; digits: number };

const SPLITS = 5;

/** The step of about ``SPLITS`` ticks over ``range``: 1, 2 or 5 times a power of ten. */
function stepOf(range: number) {
  const raw = range / SPLITS;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].find((factor) => raw <= factor * power * (1 + 1e-9)) ?? 10;
  return step * power;
}

/** Decimals of a percent label: none from a 1% step, one below 1%, two below 0.1%, and so on. */
export function digitsOf(interval: number) {
  const percent = interval * 100;
  return percent >= 1 - 1e-9 ? 0 : Math.ceil(-Math.log10(percent) - 1e-9);
}

/**
 * The axis of ratios that cover ``values``, with bounds on whole steps and enough decimals that
 * neighboring labels differ; ``null`` when no value is known.
 */
export function ratioAxis(values: (number | null)[]): ValueAxis | null {
  const known = values.filter((value): value is number => value !== null && Number.isFinite(value));
  if (!known.length) return null;
  let low = Math.min(...known);
  let high = Math.max(...known);
  if (high - low < 1e-6) { low -= 0.005; high += 0.005; }
  const interval = stepOf(high - low);
  return { min: Math.floor(low / interval + 1e-9) * interval,
    max: Math.ceil(high / interval - 1e-9) * interval, interval, digits: digitsOf(interval) };
}
