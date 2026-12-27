import { cn } from "@/lib/utils";
import { placeIn } from "@/components/ui/range-bar";

/** A distribution from the server: the ends of the thin line, of the box, and the median. */
export type BoxStats = Record<"low" | "q1" | "median" | "q3" | "high", number | null | undefined>;

/** The axis several rows share: from the lowest end to the highest, with zero in it. */
export function boxDomain(rows: readonly BoxStats[]): [number, number] {
  const ends = rows.flatMap((row) => [row.low, row.high]).filter((value) => value != null);
  return [Math.min(0, ...ends), Math.max(0, ...ends)];
}

/**
 * One distribution as a box in a row of a table: a thin line from end to end, the middle half as a
 * box, the median across it and zero as a dashed line. Light enough for a table of many; whole
 * charts of boxes are `BoxChart`. `label` says the numbers.
 */
export function BoxBar({ stats, domain, label, className }: {
  stats: BoxStats;
  domain: readonly [number, number];
  label: string;
  className?: string;
}) {
  const { low, q1, median, q3, high } = stats;
  if (low == null || q1 == null || median == null || q3 == null || high == null) {
    return <span className="text-muted-foreground">—</span>;
  }
  const at = (value: number) => `${placeIn(value, domain[0], domain[1]) * 100}%`;
  const between = (from: number, to: number) => ({ left: at(from), right: `calc(100% - ${at(to)})` });
  const up = median >= 0;
  return (
    <span role="img" aria-label={label} title={label} data-box-bar
      className={cn("relative block h-4.5 w-32 min-w-16", className)}>
      <span className="absolute inset-y-0 border-l border-dashed border-muted-foreground" style={{ left: at(0) }} />
      <span className="absolute top-1/2 h-px bg-muted-foreground" style={between(low, high)} />
      <span className={cn("absolute inset-y-1 rounded-xs border",
        up ? "border-up bg-up-soft" : "border-down bg-down-soft")} style={between(q1, q3)} />
      <span className={cn("absolute inset-y-0.5 w-0.5 -translate-x-1/2", up ? "bg-up" : "bg-down")}
        style={{ left: at(median) }} />
    </span>
  );
}
