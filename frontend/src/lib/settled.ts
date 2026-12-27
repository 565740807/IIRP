import { useLayoutEffect, useRef, useState } from "react";

/** Changes closer together than this are one movement, such as an arrow key held down. */
export const SETTLE_MS = 150;

/**
 * `value` for reading what it stands for: a single change at once, a run of quick ones when it
 * stops. Until then `settled` is false, and what is drawn for the old value is no longer right.
 */
export function useSettled<T>(value: T, wait = SETTLE_MS) {
  const [shown, setShown] = useState(value);
  const changed = useRef(-Infinity);
  useLayoutEffect(() => {
    if (Object.is(value, shown)) return;
    const now = performance.now();
    const quick = now - changed.current < wait;
    changed.current = now;
    if (!quick) return setShown(value);
    const timer = window.setTimeout(() => setShown(value), wait);
    return () => window.clearTimeout(timer);
    // Only a new value starts the wait again, not the one that ends it.
  }, [value]);
  return { value: shown, settled: Object.is(value, shown) };
}
