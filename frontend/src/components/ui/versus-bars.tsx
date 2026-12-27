import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { formatNumber } from "@/lib/format";

export type VersusSide = "up" | "down";
export type VersusRow = {
  key: string;
  name: string;
  /** How many on either side; null where that side was not looked at. */
  up: number | null;
  down: number | null;
  /** Its numbers cannot be pressed, also with `onPick`. */
  still?: boolean;
};

const SIDES = ["up", "down"] as const;
// Under a finger a count is as large as any control; the mouse keeps the rows close together.
const FINGER = "touch-input:min-h-control touch-input:min-w-control "
  + "in-data-[input=touch]:min-h-control in-data-[input=touch]:min-w-control";

/**
 * Counts of two opposite sides, one row each: the up count and its bar growing to the left, the
 * down bar growing to the right and its count, all to one scale. `heads` names the two sides
 * above them. With `onPick` the counts are buttons, named by `pickLabel`.
 */
export function VersusBars({ rows, label, heads, max, onPick, pickLabel, className }: {
  rows: readonly VersusRow[];
  label: string;
  heads?: { up: ReactNode; down: ReactNode };
  /** The count a full bar stands for; the largest of the rows by default. */
  max?: number;
  onPick?: (key: string, side: VersusSide) => void;
  pickLabel?: (row: VersusRow, side: VersusSide) => string;
  className?: string;
}) {
  const full = max ?? Math.max(1, ...rows.flatMap((row) => [row.up ?? 0, row.down ?? 0]));
  const count = (row: VersusRow, side: VersusSide) => {
    const value = row[side];
    if (value === null) return <span className="text-muted-foreground">—</span>;
    const text = formatNumber(value, 0);
    if (!onPick || row.still) return text;
    return (
      <button type="button" onClick={() => onPick(row.key, side)} aria-label={pickLabel?.(row, side)}
        data-versus-pick={`${row.key}:${side}`}
        className={cn("rounded-sm hover:underline focus-visible:outline-2 focus-visible:outline-ring",
          FINGER, side === "up" ? "text-right" : "text-left")}>
        {text}
      </button>
    );
  };
  const bar = (row: VersusRow, side: VersusSide) => (
    <span aria-hidden className={cn("h-2 rounded-sm", (row[side] ?? 0) > 0 && "min-w-0.5",
      side === "up" ? "justify-self-end bg-up" : "bg-down")}
      style={{ width: `${Math.min(1, (row[side] ?? 0) / full) * 100}%` }} />
  );
  const line = "col-span-5 grid grid-cols-subgrid items-center";
  return (
    <ul aria-label={label} data-versus-bars
      className={cn("grid grid-cols-[minmax(0,max-content)_max-content_minmax(2rem,1fr)_minmax(2rem,1fr)_max-content]",
        "gap-x-2 text-table tabular-nums", className)}>
      {heads && (
        <li className={cn(line, "text-caption")}>
          {SIDES.map((side) => (
            <span key={side} className={cn("col-span-2", side === "up" ? "col-start-2 text-right text-up"
              : "col-start-4 text-left text-down")}>{heads[side]}</span>
          ))}
        </li>
      )}
      {rows.map((row) => (
        <li key={row.key} data-versus-row={row.key} className={cn(line, "min-h-6")}>
          <span className="min-w-0 wrap-break-word">{row.name}</span>
          <span className="text-right text-up">{count(row, "up")}</span>
          {bar(row, "up")}{bar(row, "down")}
          <span className="text-left text-down">{count(row, "down")}</span>
        </li>
      ))}
    </ul>
  );
}
