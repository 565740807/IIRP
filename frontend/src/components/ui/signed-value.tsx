import type { ComponentProps } from "react";
import {
  directionClass, formatMoney, formatSigned, formatSignedPercent, formatSignedRatio,
} from "@/lib/format";
import { cn } from "@/lib/utils";

type Format = {
  /**
   * What ``value`` is: "percent" in percent units (0.58 → "+0.58%"), "ratio" (0.0058 → "+0.6%"),
   * "number" a plain difference in points, times or days, "money" a compact amount.
   */
  as?: "percent" | "ratio" | "number" | "money";
  /** Decimals: 2, or 1 for a ratio, without one; an amount of money keeps its own. */
  digits?: number;
  /** Currency of an amount of money; US dollars without one. */
  currency?: string | null;
};

function write(value: unknown, { as = "percent", digits, currency }: Format) {
  if (as === "ratio") return formatSignedRatio(value, digits);
  if (as === "number") return formatSigned(value, digits);
  if (as === "money") return formatMoney(value, { signed: true, currency });
  if (digits === undefined) return formatSignedPercent(value);
  const text = formatSigned(value, digits);
  return text === "—" ? text : `${text}%`;
}

/**
 * A change: its + or − sign and the up or down color of the display settings. The color follows
 * the figure as printed, so a change that rounds to zero has neither sign nor color; a missing
 * one is a grey dash. ``plain`` keeps the sign without the color, for a figure where more is not
 * better or worse. The number comes from the server; nothing is computed here.
 */
export function SignedValue({ value, as, digits, currency, plain = false, className, ...props }:
  Omit<ComponentProps<"span">, "children"> & Format & { value: unknown; plain?: boolean }) {
  const text = write(value, { as, digits, currency });
  const missing = text === "—";
  const signed = text.startsWith("+") || text.startsWith("−");
  return (
    <span data-slot="signed-value" {...props}
      className={cn("whitespace-nowrap tabular-nums", missing && "text-muted-foreground",
        signed && !plain && directionClass(value), className)}>
      {text}
    </span>
  );
}
