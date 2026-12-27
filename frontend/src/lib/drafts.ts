import { useCallback, useSyncExternalStore } from "react";

/**
 * What the reader has typed or pasted and not saved yet, kept for this browser tab: it is still
 * there after a reload, a closed panel or another page, and goes with the tab. Every place that
 * shows a draft shows the same one.
 */
const PREFIX = "iirp.draft.";
const values = new Map<string, string>();
const listeners = new Set<() => void>();

export function readDraft(key: string): string {
  const known = values.get(key);
  if (known !== undefined) return known;
  let value = "";
  try {
    value = sessionStorage.getItem(PREFIX + key) ?? "";
  } catch {
    // Without storage a draft lives as long as the page.
  }
  values.set(key, value);
  return value;
}

/** An empty draft is none. */
export function writeDraft(key: string, value: string) {
  values.set(key, value);
  try {
    if (value) sessionStorage.setItem(PREFIX + key, value);
    else sessionStorage.removeItem(PREFIX + key);
  } catch {
    // Too long for the storage, or none: the older copy must not come back in its place.
    try {
      sessionStorage.removeItem(PREFIX + key);
    } catch { /* No storage at all. */ }
  }
  listeners.forEach((listener) => listener());
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

export function useDraft(key: string) {
  const value = useSyncExternalStore(subscribe, () => readDraft(key));
  const set = useCallback((next: string) => writeDraft(key, next), [key]);
  return [value, set] as const;
}
