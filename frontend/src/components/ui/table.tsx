// Adapted from shadcn/ui's table (MIT, https://github.com/shadcn-ui/ui).
import { useEffect, useRef, useState, type ComponentProps } from "react";
import { cn } from "@/lib/utils";

/** Whether the box holds more than its width, so it scrolls sideways and takes the keyboard. */
function useOverflow() {
  const box = useRef<HTMLDivElement>(null);
  const [over, setOver] = useState(false);
  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => setOver(element.scrollWidth > element.clientWidth + 1);
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => observer.disconnect();
  }, []);
  return { box, over };
}

// The name column stays at the left edge while the rest scrolls under it, on its own ground.
const NAME = "sticky left-0 z-[1] min-w-28 bg-inherit pr-2 text-left whitespace-normal break-words "
  + "group-data-[scrolled]/table:shadow-[inset_-1px_0_0_var(--color-border)]";
const NUMBER = "text-right whitespace-nowrap tabular-nums";
// The outer cells reach past the box's text edge, so a marked row's ground does not touch its words.
const GAP = "pl-3.5 first:pl-2 last:pr-2";

const GROUND = { card: "bg-card", page: "bg-background", around: "bg-(--list-ground,var(--background))" };

/**
 * A small static table: a name column and figures, without sorting, selection by hand or
 * thousands of rows (those are ``DataTable``). Mark the first column's cells ``name`` and the
 * figures' ``numeric``, in the header as in the rows. A table wider than its place scrolls
 * sideways in its own box, names in view, and never widens the page. ``label`` names it;
 * ``ground`` is what it lies on, behind the names while they stay; "around" where that differs with
 * the place, as in a preview beside a list or in a sheet.
 */
export function Table({ label, ground = "card", className, ...props }:
  ComponentProps<"table"> & { label: string; ground?: "card" | "page" | "around" }) {
  const { box, over } = useOverflow();
  return (
    <div ref={box} data-slot="table-box" tabIndex={over ? 0 : undefined}
      role={over ? "region" : undefined} aria-label={over ? label : undefined}
      onScroll={({ currentTarget }) => currentTarget.toggleAttribute("data-scrolled",
        currentTarget.scrollLeft > 0)}
      // Positioned, so that words for a screen reader in a far column are cut off with the rest.
      className={cn("group/table relative -mx-2 min-w-0 overflow-x-auto outline-none",
        "focus-visible:ring-2 focus-visible:ring-ring/50",
        GROUND[ground])}>
      <table data-slot="table" aria-label={label} {...props}
        className={cn("w-full border-collapse bg-inherit text-table", className)} />
    </div>
  );
}

export function TableHeader({ className, ...props }: ComponentProps<"thead">) {
  return <thead data-slot="table-header" className={cn("bg-inherit", className)} {...props} />;
}

export function TableBody({ className, ...props }: ComponentProps<"tbody">) {
  return <tbody data-slot="table-body" className={cn("bg-inherit [&>tr]:border-t", className)}
    {...props} />;
}

/** Totals under the rows. */
export function TableFooter({ className, ...props }: ComponentProps<"tfoot">) {
  return <tfoot data-slot="table-footer"
    className={cn("bg-inherit font-semibold [&>tr]:border-t", className)} {...props} />;
}

/** ``current`` marks the one row the rest of the page is about (the chosen period). */
export function TableRow({ current, className, ...props }:
  ComponentProps<"tr"> & { current?: boolean }) {
  return <tr data-slot="table-row" aria-current={current || undefined}
    className={cn(current ? "bg-accent" : "bg-inherit", className)} {...props} />;
}

type Kind = { name?: boolean; numeric?: boolean };

export function TableHead({ name, numeric, className, ...props }: ComponentProps<"th"> & Kind) {
  return <th data-slot="table-head" scope="col" {...props}
    className={cn("py-1 text-left align-bottom text-caption font-normal",
      "text-muted-foreground", GAP, numeric && NUMBER, name && NAME, className)} />;
}

export function TableCell({ name, numeric, className, ...props }: ComponentProps<"td"> & Kind) {
  const Cell = name ? "th" : "td";
  return <Cell data-slot="table-cell" scope={name ? "row" : undefined} {...props}
    className={cn("h-row py-1 text-left align-middle [font-weight:inherit]", GAP,
      numeric && NUMBER, name && NAME, className)} />;
}
