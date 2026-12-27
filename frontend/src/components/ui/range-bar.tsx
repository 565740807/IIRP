import { cn } from "@/lib/utils";

export type RangeTone = "up" | "down" | "ink" | "muted";
/** Something on the range: a stretch of it (`from`–`to`, open where one is missing), a line across
 * it, or a dot, filled or hollow. */
export type RangeMark = { key: string; tone: RangeTone } & (
  | { kind: "span"; from?: number | null; to?: number | null }
  | { kind: "tick" | "dot" | "ring"; at: number });

const FILL: Record<RangeTone, string> = {
  up: "bg-up", down: "bg-down", ink: "bg-foreground", muted: "bg-neutral-mark",
};

/** Where a value lies between `low` and `high`, from 0 to 1; one outside stays at the edge. */
export function placeIn(value: number, low: number, high: number) {
  return high > low ? Math.min(1, Math.max(0, (value - low) / (high - low))) : 0.5;
}

/**
 * Prices on one line from `low` to `high`: stretches, lines and dots in the order given, the last
 * on top. What it shows is written beside it in words, so a screen reader passes it by unless it
 * has a `label`.
 */
export function RangeBar({ low, high, marks, label, className }: {
  low: number;
  high: number;
  marks: readonly RangeMark[];
  label?: string;
  className?: string;
}) {
  const at = (value: number) => placeIn(value, low, high) * 100;
  return (
    <span role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}
      data-range-bar className={cn("relative block h-4 w-full min-w-12", className)}>
      <span className="absolute inset-x-0 top-1 h-2 rounded-sm bg-muted" />
      {marks.map((mark) => {
        if (mark.kind === "span") return (
          <span key={mark.key} data-range-mark={mark.key} className={cn("absolute top-1 h-2 opacity-40", FILL[mark.tone])}
            style={{ left: `${at(mark.from ?? low)}%`, right: `${100 - at(mark.to ?? high)}%` }} />
        );
        const place = at(mark.at);
        if (mark.kind === "tick") return (
          <span key={mark.key} data-range-mark={mark.key}
            className={cn("absolute top-0.5 h-3 w-0.5 rounded-full", FILL[mark.tone])}
            style={{ left: `calc((100% - 2px) * ${place / 100})` }} />
        );
        return (
          <span key={mark.key} data-range-mark={mark.key} className={cn("absolute top-0.5 size-3 -translate-x-1/2 rounded-full",
            mark.kind === "ring" ? "border-2 border-muted-foreground bg-card"
              : cn("ring-2 ring-(--list-ground,var(--card))", FILL[mark.tone]))}
            style={{ left: `${place}%` }} />
        );
      })}
    </span>
  );
}
