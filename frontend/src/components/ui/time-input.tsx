import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";
import { Input } from "@/components/ui/input";

const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/;

/**
 * A time of day as HH:MM on a 24-hour clock. The browser's own time control follows its region
 * and may show AM and PM. An unfinished time applies nothing and goes back when the box is left;
 * an empty box is no time (null). ``hint`` says the format.
 */
export function TimeInput({ value, onValue, hint, className, ...props }: {
  value: string;
  onValue: (value: string | null) => void;
  hint: string;
  id?: string;
  "aria-label"?: string;
  disabled?: boolean;
  className?: string;
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const invalid = draft !== "" && !CLOCK.test(draft);
  return (
    <Input {...props} inputMode="numeric" autoComplete="off" maxLength={5} placeholder="HH:MM"
      title={hint} aria-invalid={invalid} value={draft}
      className={cn("w-20 text-center tabular-nums", className)}
      onChange={({ target }) => {
        setDraft(target.value);
        if (target.value === "") onValue(null);
        else if (CLOCK.test(target.value)) onValue(target.value);
      }}
      onBlur={() => { if (invalid) setDraft(value); }} />
  );
}
