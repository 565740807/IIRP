import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { focusStyle } from "@/components/ui/control";
import { useFieldGroup } from "@/components/ui/field";

export type RadioOption<T extends string> = {
  value: T;
  label: ReactNode;
  /** A gray line under the words. */
  note?: ReactNode;
  /** A control of its own beside it, such as the box of "another one". */
  beside?: ReactNode;
  disabled?: boolean;
};

/**
 * One of several, each on a line with its words: for choices that need more than a word or two
 * (a few short ones are a ``Segmented``, a long list is a ``Select``). The words are part of the
 * target. ``name`` ties the browser's own radio buttons together, so the arrow keys move between
 * them. ``label`` names the group; a Field around it does it too.
 */
export function RadioGroup<T extends string>({ name, value, options, onValue, label, className }: {
  name: string;
  value: T;
  options: readonly RadioOption<T>[];
  onValue: (value: T) => void;
  label?: string;
  className?: string;
}) {
  const named = useFieldGroup();
  return (
    <div data-slot="radio-group" role="radiogroup" {...(label ? { "aria-label": label } : named)}
      className={cn("w-full min-w-0", className)}>
      {options.map((option) => (
        <div key={option.value} className="flex min-h-control min-w-0 flex-wrap items-center gap-x-2.5 py-0.5">
          <label className={cn("inline-flex min-h-control min-w-0 cursor-pointer items-center gap-2 text-body",
            "has-disabled:cursor-default has-disabled:text-muted-foreground")}>
            <input type="radio" name={name} value={option.value} checked={value === option.value}
              disabled={option.disabled} onChange={() => onValue(option.value)}
              className={cn("size-4.5 shrink-0 cursor-[inherit] appearance-none rounded-full border border-muted-foreground bg-popover",
                "transition-colors duration-press ease-settle checked:border-[5px] checked:border-primary disabled:opacity-50",
                focusStyle)} />
            <span className="min-w-0">
              {option.label}
              {option.note && <span className="block text-caption text-muted-foreground">{option.note}</span>}
            </span>
          </label>
          {option.beside && <div className="min-w-0 flex-1">{option.beside}</div>}
        </div>
      ))}
    </div>
  );
}
