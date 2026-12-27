import { useState, type ComponentProps, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";
import { focusStyle } from "@/components/ui/control";

/**
 * A line that opens what belongs to it: a long list behind its count, a form that is seldom
 * needed. What is inside is drawn only while it is open; ``open`` starts it open.
 */
export function Details({ summary, open: initial = false, className, children, ...props }:
  Omit<ComponentProps<"details">, "open" | "onToggle"> & { summary: ReactNode; open?: boolean }) {
  const [open, setOpen] = useState(initial);
  return (
    <details data-slot="details" {...props} open={open} className={cn("group/details min-w-0", className)}
      onToggle={(event) => { if (event.target === event.currentTarget) setOpen(event.currentTarget.open); }}>
      <summary className={cn("flex min-h-control cursor-pointer list-none items-center gap-1.5 rounded-sm text-table select-none",
        "text-muted-foreground transition-colors duration-press hover:text-foreground [&::-webkit-details-marker]:hidden", focusStyle)}>
        <ChevronDown aria-hidden className="size-4 shrink-0 -rotate-90 transition-transform duration-press group-open/details:rotate-0" />
        <span className="min-w-0">{summary}</span>
      </summary>
      {open && children}
    </details>
  );
}
