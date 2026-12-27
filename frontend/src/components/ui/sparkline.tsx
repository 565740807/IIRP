import { known } from "@/lib/chartUnit";
import { cn } from "@/lib/utils";

const INK = { up: "text-up", down: "text-down", muted: "text-muted-foreground" } as const;
// Room above and below the line, so its ends are not cut.
const EDGE = 2;

/** The known closes as points of a box 100 wide, oldest at its left; empty with fewer than two. */
export function sparkPoints(closes: readonly number[], height: number) {
  if (closes.length < 2) return "";
  const low = Math.min(...closes);
  const range = Math.max(...closes) - low;
  return closes.map((value, index) => {
    const y = range === 0 ? height / 2
      : height - EDGE - ((value - low) / range) * (height - 2 * EDGE);
    return `${((index * 100) / (closes.length - 1)).toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
}

/**
 * A price's recent path beside its name: closes, oldest first, in the up or down color by its two
 * ends unless ``tone`` says otherwise. It fills its cell unless given a width. With fewer than two
 * closes the room stays empty. Hidden from screen readers without a ``label``.
 */
export function Sparkline({ values, width, height = 24, tone, label, className }: {
  values: readonly (number | string | null | undefined)[];
  width?: number;
  height?: number;
  tone?: keyof typeof INK;
  label?: string;
  className?: string;
}) {
  const closes = values.map(known).filter((value): value is number => value !== null);
  const points = sparkPoints(closes, height);
  const change = points ? closes.at(-1)! - closes[0] : 0;
  const way = tone ?? (change > 0 ? "up" : change < 0 ? "down" : "muted");
  return (
    <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" width={width ?? "100%"}
      height={height} role={label ? "img" : undefined} aria-label={label}
      aria-hidden={label ? undefined : true} data-sparkline={points ? way : "empty"}
      className={cn("block shrink-0 overflow-visible", INK[way], className)}>
      {points && <polyline points={points} fill="none" stroke="currentColor"
        strokeWidth={1.5} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />}
    </svg>
  );
}
