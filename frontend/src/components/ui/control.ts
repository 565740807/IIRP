import { cn } from "@/lib/utils";

/** The focus ring of a control reached by keyboard. */
export const focusStyle = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";

/** A box to type or choose in: one look for text, numbers, dates and lists of choices. */
export const entryStyle = cn(
  "h-control max-w-full min-w-0 rounded-control border border-input bg-popover px-control-x",
  "text-entry text-foreground placeholder:text-muted-foreground",
  "transition-colors duration-press ease-settle not-disabled:hover:border-ring",
  "focus-visible:outline-2 focus-visible:-outline-offset-1 focus-visible:outline-ring",
  "disabled:cursor-default disabled:opacity-50",
  "aria-invalid:border-destructive aria-invalid:focus-visible:outline-destructive",
);

/**
 * Widens what a finger can hit to the height of a control without changing what is drawn: for a
 * control that is smaller than that. Its parent must not clip it.
 */
export const reachStyle = cn(
  "relative after:absolute after:inset-x-0 after:top-1/2 after:h-control after:-translate-y-1/2",
);
