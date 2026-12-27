import { useState, type ComponentProps, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

/** A line that opens what belongs to it; what is closed is not on the page. */
export function Disclosure({ summary, more, className, children, ...props }:
  Omit<ComponentProps<"details">, "onToggle" | "open"> & { summary: ReactNode; /** Words at the right end of the line. */ more?: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <details {...props} className={cn("group", className)} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className={"flex min-h-control cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 "
        + "[&::-webkit-details-marker]:hidden"}>
        {summary}
        <span className="ml-auto inline-flex items-center gap-1 text-caption text-muted-foreground">
          {more}<ChevronDown className="size-3.5 transition-transform group-open:rotate-180" aria-hidden />
        </span>
      </summary>
      {open && children}
    </details>
  );
}
