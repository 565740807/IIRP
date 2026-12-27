import { pct } from "@/lib/analysis";
import { formatFixed } from "@/lib/format";
import { rankedValue, type Rotation, type RotationCell } from "@/lib/rotation";
import type { HeatMetric, RankBasis } from "@/lib/sectorState";

/** The four things the month × ETF table can show; the first two are the ranked bases. */
export const HEAT_CHOICES = ["change", "excess", "activity", "volume"] as const;
export type HeatChoice = (typeof HEAT_CHOICES)[number];

export function heatChoice(metric: HeatMetric, rank: RankBasis): HeatChoice {
  return metric === "ranked" ? (rank === "absolute" ? "change" : "excess") : metric;
}

/** A server ratio as "1.23×". */
export function times(value: string | null | undefined) {
  return value == null ? "—" : `${formatFixed(value, 2)}×`;
}

/**
 * Shading of an activity or volume ratio around the table's middle (``center``, from the
 * server): purple above it, gray below, full at 1.5 times (or two thirds of) the middle.
 * The up and down colors stay for changes.
 */
export function ratioTint(value: string | null | undefined, center: string | null | undefined) {
  if (value == null || center == null || Number(center) <= 0 || Number(value) <= 0) return undefined;
  const distance = Math.log(Number(value) / Number(center));
  const strength = Math.min(Math.abs(distance) / Math.log(1.5), 1);
  const color = distance >= 0 ? "var(--warn)" : "var(--neutral-mark)";
  return { backgroundColor: `color-mix(in oklab, ${color} ${Math.round(4 + strength * 40)}%, transparent)` };
}

/** The cell's value and, for a ratio, its shading. */
export function heatCell(data: Rotation, cell: RotationCell | undefined, metric: HeatMetric, rank: RankBasis) {
  if (metric === "ranked") {
    const value = rankedValue(cell, rank);
    return { value, text: value == null ? "—" : pct(value), ground: undefined };
  }
  const value = cell?.[metric] ?? null;
  const center = metric === "activity" ? data.activity_center : data.volume_center;
  return { value, text: times(value), ground: ratioTint(value, center) ?? {} };
}
