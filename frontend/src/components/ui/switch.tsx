import type { ComponentProps } from "react";
import { Check, Minus } from "lucide-react";
import { cn } from "@/lib/utils";
import { focusStyle, reachStyle } from "@/components/ui/control";
import { useFieldProps } from "@/components/ui/field";

/**
 * On or off, taking effect at once. Named by the Field around it or by aria-label. On is the ink
 * of the text, not a color: colors stand for up and down.
 */
export function Switch({ checked, onChecked, className, ...props }:
  Omit<ComponentProps<"button">, "onClick" | "onChange" | "role" | "children"> & {
    checked: boolean; onChecked: (checked: boolean) => void;
  }) {
  return (
    <button type="button" data-slot="switch" {...useFieldProps(props)} role="switch" aria-checked={checked}
      onClick={() => onChecked(!checked)}
      className={cn("group inline-flex h-6.5 w-11 shrink-0 items-center rounded-full bg-muted-foreground p-0.75",
        "transition-colors duration-press ease-settle aria-checked:bg-primary",
        "disabled:cursor-default disabled:opacity-50", focusStyle, reachStyle, className)}>
      <span className={cn("size-5 rounded-full bg-popover shadow-xs transition-transform duration-pop ease-settle",
        "group-aria-checked:translate-x-4.5")} />
    </button>
  );
}

/**
 * One of several things to include, with its words beside it; the words are part of the target.
 * ``some``: it stands for several, of which only some are chosen.
 */
export function Checkbox({ checked, some = false, onChecked, className, children, ...props }:
  Omit<ComponentProps<"input">, "onChange" | "type" | "checked"> & {
    checked: boolean; some?: boolean; onChecked: (checked: boolean) => void;
  }) {
  return (
    <label className={cn("inline-flex min-h-control max-w-full cursor-pointer items-center gap-2 text-body",
      "has-disabled:cursor-default has-disabled:text-muted-foreground", className)}>
      <span className="relative grid size-4.5 shrink-0 place-items-center">
        <input type="checkbox" data-slot="checkbox" {...useFieldProps(props)} checked={checked}
          ref={(box) => { if (box) box.indeterminate = some && !checked; }}
          onChange={(event) => onChecked(event.target.checked)}
          className={cn("peer size-4.5 cursor-[inherit] appearance-none rounded-sm border border-muted-foreground bg-popover",
            "transition-colors duration-press ease-settle checked:border-primary checked:bg-primary disabled:opacity-50",
            "indeterminate:border-primary indeterminate:bg-primary", focusStyle)} />
        <Check aria-hidden strokeWidth={3}
          className="pointer-events-none absolute size-3.5 text-primary-foreground opacity-0 peer-checked:opacity-100" />
        <Minus aria-hidden strokeWidth={3}
          className="pointer-events-none absolute size-3.5 text-primary-foreground opacity-0 peer-indeterminate:opacity-100" />
      </span>
      {children && <span className="min-w-0">{children}</span>}
    </label>
  );
}
