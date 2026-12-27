import { formatFixed, formatNumber, formatSigned, formatSignedRatio } from "@/lib/format";
import { digitsOf } from "@/lib/ratioAxis";

/**
 * What a chart's numbers are: a ratio (0.012 is +1.2%), a percent (1.2 is +1.2%), a level such as a
 * value that starts at 1, or a count.
 */
export type ChartUnit = "ratio" | "percent" | "level" | "count";
export type UnitFormat = (value: number, digits?: number) => string;

const FORMATS: Record<ChartUnit, UnitFormat> = {
  ratio: (value, digits = 2) => formatSignedRatio(value, digits),
  percent: (value, digits = 2) => `${formatSigned(value, digits)}%`,
  level: (value, digits = 2) => formatFixed(value, digits),
  count: (value) => formatNumber(value, 0),
};
export const unitFormat = (unit: ChartUnit) => FORMATS[unit];

/** Decimals that tell an axis's neighboring ticks apart in the unit shown. */
export const unitDigits = (unit: ChartUnit, interval: number) =>
  digitsOf(unit === "ratio" ? interval : interval / 100);

/** A number as the server sends it (often as text); ``null`` when there is none. */
export function known(value: number | string | null | undefined) {
  if (value == null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
