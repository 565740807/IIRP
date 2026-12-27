import { useState, type ComponentProps } from "react";

/**
 * A number or date box that keeps what is being typed. Text that ``accepts`` takes applies at
 * once; anything else (a cleared box, "0.", the year 0002 on the way to 2026) applies nothing, and
 * the box returns to ``value`` when the reader leaves it.
 */
export function DraftInput({ value, accepts, onValue, ...props }:
  Omit<ComponentProps<"input">, "value" | "onChange" | "onBlur"> & {
    value: string | number; accepts: (text: string) => boolean; onValue: (text: string) => void;
  }) {
  const [draft, setDraft] = useState<string | null>(null);
  return <input {...props} value={draft ?? value} onBlur={() => setDraft(null)}
    onChange={(event) => {
      const text = event.target.value;
      setDraft(text);
      if (accepts(text)) onValue(text);
    }} />;
}

/** Whether the text is a whole number from ``min`` to ``max``. */
export const wholeNumber = (text: string, min: number, max: number) =>
  /^\d+$/.test(text) && Number(text) >= min && Number(text) <= max;
