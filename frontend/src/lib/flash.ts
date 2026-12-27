import { useEffect, useRef, useState } from "react";

/** Background flashes in the up or down color for about a second when a value changes. */
export function useFlash(value: number | null | undefined) {
  const previous = useRef(value);
  const [flash, setFlash] = useState<"up" | "down" | null>(null);
  useEffect(() => {
    const before = previous.current;
    previous.current = value;
    if (before == null || value == null || before === value) return;
    setFlash(value > before ? "up" : "down");
    const timer = window.setTimeout(() => setFlash(null), 1000);
    return () => window.clearTimeout(timer);
  }, [value]);
  return flash;
}
