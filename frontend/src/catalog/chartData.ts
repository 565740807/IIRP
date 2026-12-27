/**
 * Invented numbers in the shape the server sends, the same on every load. No company, price or
 * trade here is real.
 */
function numbers(seed: number) {
  let state = seed;
  return () => {
    state = (state * 1103515245 + 12345) % 2147483648;
    return state / 2147483648;
  };
}

/** Weekdays, oldest first, ending on 21 December 2026. */
export function sessions(count: number) {
  const days: string[] = [];
  for (const day = new Date(Date.UTC(2026, 11, 21)); days.length < count;
    day.setUTCDate(day.getUTCDate() - 1)) {
    if (day.getUTCDay() % 6) days.unshift(day.toISOString().slice(0, 10));
  }
  return days;
}

/** A path that starts at ``start`` and drifts by ``drift`` a step. */
export function path(seed: number, count: number, start: number, drift: number, swing = 0.03) {
  const next = numbers(seed);
  let level = start;
  return Array.from({ length: count }, () => {
    const now = level;
    level *= 1 + drift + (next() - 0.5) * swing;
    return now;
  });
}

export function dailyBars(count: number, seed = 7, drift = 0.001) {
  const next = numbers(seed + 1);
  const closes = path(seed, count + 1, 180, drift);
  return sessions(count).map((date, index) => {
    const open = closes[index] * (1 + (next() - 0.5) * 0.006);
    const close = closes[index + 1];
    return { date, open: open.toFixed(2), close: close.toFixed(2),
      high: (Math.max(open, close) * (1 + next() * 0.008)).toFixed(2),
      low: (Math.min(open, close) * (1 - next() * 0.008)).toFixed(2),
      volume: String(Math.round(3e7 * (0.5 + next()))) };
  });
}

/** A server's summary of some returns; the quartiles here only need to look right. */
export function summary(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  const at = (share: number) => sorted[Math.round((sorted.length - 1) * share)]?.toFixed(4) ?? null;
  return { n: values.length, whisker_low: at(0.05), q25: at(0.25), median: at(0.5), q75: at(0.75),
    whisker_high: at(0.95) };
}

export function returns(seed: number, count: number, middle: number) {
  const next = numbers(seed);
  return Array.from({ length: count }, () => middle + (next() + next() + next() - 1.5) * 0.09);
}
