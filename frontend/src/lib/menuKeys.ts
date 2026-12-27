/**
 * The option a menu key moves to among ``count`` options from ``current``:
 * arrows step and wrap, Home and End jump to the ends; other keys move nowhere.
 * ``current`` is -1 while no option has the focus.
 */
export function menuTarget(key: string, current: number, count: number): number | null {
  if (count < 1) return null;
  // From outside the options, the first step lands on an end.
  if (current < 0) current = key === "ArrowUp" || key === "ArrowLeft" ? 0 : -1;
  switch (key) {
    case "ArrowDown": case "ArrowRight": return (current + 1) % count;
    case "ArrowUp": case "ArrowLeft": return (current - 1 + count) % count;
    case "Home": return 0;
    case "End": return count - 1;
    default: return null;
  }
}
