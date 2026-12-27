/** The vertical scale of a row of columns: where a value stands, in percent from the top. */
export function columnScale(values: readonly (number | null)[]) {
  const known = values.filter((value): value is number => value !== null);
  const top = Math.max(0, ...known);
  const bottom = Math.min(0, ...known);
  const range = top - bottom || 1;
  const at = (value: number) => ((top - value) / range) * 100;
  return { at, zero: at(0) };
}

/**
 * Every how many columns a name fits under them: 1 when there is room for each. ``current`` keeps
 * its name, so its neighbors within the step give theirs up.
 */
export function nameStep(columnWidth: number, nameWidth: number) {
  return columnWidth > 0 ? Math.max(1, Math.ceil(nameWidth / columnWidth)) : 1;
}

/** Which columns are named: from the first, every ``step``, and the ones that must be. */
export function namedColumns(count: number, step: number, always: readonly number[] = []) {
  const kept = [...new Set(always)].filter((index) => index >= 0 && index < count);
  const named = new Set(kept);
  for (let index = 0; index < count; index += step)
    if (kept.every((other) => Math.abs(other - index) >= step)) named.add(index);
  return named;
}
