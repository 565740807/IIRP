// Adapted from shadcn/ui's Input and Textarea (MIT, https://github.com/shadcn-ui/ui).
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/utils";
import { entryStyle } from "@/components/ui/control";
import { DraftInput } from "@/components/ui/draft-input";
import { useFieldProps } from "@/components/ui/field";

/** A box for text or a date. For a number use NumberInput. */
export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input data-slot="input" type="text" {...useFieldProps(props)} className={cn(entryStyle, className)} />;
}

/** A box for a number, which may stand unfinished while it is typed (DraftInput); ``unit`` after it. */
export function NumberInput({ className, unit, ...props }: ComponentProps<typeof DraftInput> & { unit?: ReactNode }) {
  const box = (
    <DraftInput data-slot="input" inputMode="decimal" autoComplete="off" {...useFieldProps(props)}
      className={cn(entryStyle, "w-24 text-right tabular-nums", className)} />
  );
  if (!unit) return box;
  return (
    <span className="inline-flex max-w-full items-center gap-2 text-body">
      {box}<span className="text-muted-foreground">{unit}</span>
    </span>
  );
}

export function Textarea({ className, rows = 4, ...props }: ComponentProps<"textarea">) {
  return (
    <textarea data-slot="textarea" rows={rows} {...useFieldProps(props)}
      className={cn(entryStyle, "h-auto min-h-control w-full resize-y py-2", className)} />
  );
}
