import type { ComponentProps } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";
import { entryStyle } from "@/components/ui/control";
import { useFieldProps } from "@/components/ui/field";

export type SelectOption<T extends string> = { value: T; label: string; disabled?: boolean };

/**
 * One choice from a list, by the browser's own <select>: on a tablet it opens the system's list.
 * ``options``, or <option> and <optgroup> as children when the choices are grouped. ``className``
 * sets the width of the box; without one it is as wide as its longest choice.
 */
export function Select<T extends string>({ options, onValue, onChange, className, children, ...props }:
  Omit<ComponentProps<"select">, "value" | "multiple" | "size"> & {
    value: T;
    options?: readonly SelectOption<T>[];
    onValue?: (value: T) => void;
  }) {
  return (
    <span className={cn("relative inline-flex max-w-full min-w-0", className)}>
      <select data-slot="select" {...useFieldProps(props)}
        onChange={(event) => { onChange?.(event); onValue?.(event.target.value as T); }}
        className={cn(entryStyle, "w-full cursor-pointer appearance-none pr-8 text-ellipsis")}>
        {options?.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>
        ))}
        {children}
      </select>
      <ChevronDown aria-hidden
        className="pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
    </span>
  );
}
