import type { ComponentProps, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

const MARK = { buy: "▲", sell: "▼" } as const;
const COLOR = { buy: "text-up", sell: "text-down" } as const;

/**
 * Which side a trade is on: ▲ and "Buy" in the up color, ▼ and "Sell" in the down color, so it
 * reads without the color too. ``children`` replaces the word (a finer name such as "Option
 * exercise"); ``markOnly`` shows the triangle alone in a tight column, still named for a screen
 * reader. ``side`` null is neither (a gift, a grant): the given words in grey, without a mark.
 */
export function TradeSide({ side, markOnly = false, className, children, ...props }:
  Omit<ComponentProps<"span">, "children"> & {
    side: "buy" | "sell" | null;
    markOnly?: boolean;
    children?: ReactNode;
  }) {
  const { t } = useTranslation();
  const words = children ?? (side ? t(`ui.trade_side.${side}`) : "—");
  return (
    <span data-slot="trade-side" data-side={side ?? undefined} {...props}
      className={cn("inline-flex items-baseline gap-1 whitespace-nowrap",
        side ? COLOR[side] : "text-muted-foreground", className)}>
      {side && <span aria-hidden>{MARK[side]}</span>}
      <span className={cn(markOnly && side && "sr-only")}>{words}</span>
    </span>
  );
}
