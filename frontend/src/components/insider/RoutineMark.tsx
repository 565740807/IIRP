import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import { InfoTip } from "@/components/ui/info";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { dateFormat } from "@/lib/intl";

type TradePattern = "routine" | "opportunistic";

/**
 * The filer's open-market habit that year, routine or opportunistic (rule on hover or focus,
 * below the mark so it never covers the tabs above; the backend labels it). Grey, so it never
 * reads as a signal; nothing without a label. In a narrow column the short form keeps the names
 * and amounts beside it whole.
 */
export function RoutineMark({ pattern, compact, className }: {
  pattern?: TradePattern | null;
  compact?: "always";
  className?: string;
}) {
  const { t } = useTranslation();
  if (!pattern) return null;
  const full = t(`ui.trades.pattern_${pattern}`);
  const short = t(`ui.trades.pattern_${pattern}_short`);
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Tag tabIndex={0} data-trade-pattern={pattern} aria-label={full} className={cn("shrink-0", className)}>
          <span>{compact === "always" ? short : full}</span>
        </Tag>
      </TooltipTrigger>
      <TooltipContent side="bottom" align="start" className="max-w-[26rem] flex-col items-start gap-1 leading-relaxed">
        <p className="font-medium">{full}</p>
        <p>{t("ui.trades.pattern_tip")}</p>
      </TooltipContent>
    </Tooltip>
  );
}

/** The newest labelled row's habit and its year (Eastern time, as the backend labels it). */
export function routineHabit(rows: { pattern?: TradePattern | null; accepted_at?: string | null }[]) {
  const newest = rows.filter((row) => row.pattern && row.accepted_at)
    .reduce<(typeof rows)[number] | null>((best, row) => !best || row.accepted_at! > best.accepted_at! ? row : best, null);
  if (!newest) return null;
  const year = dateFormat("en-US", { timeZone: "America/New_York", year: "numeric" })
    .format(new Date(newest.accepted_at!));
  return { pattern: newest.pattern!, year };
}

/** A person's habit written once over their trades ("Trading habit in 2026: Routine ⓘ"); the rows
 * mark only a different one. */
export function RoutineHabit({ habit }: { habit: { pattern: TradePattern; year: string } }) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5" data-trade-habit={habit.pattern}>
      <span>{t("ui.trades.pattern_year", { year: habit.year })}</span>
      <Tag>{t(`ui.trades.pattern_${habit.pattern}`)}</Tag>
      <span>{t("ui.trades.pattern_rows")}</span>
      <InfoTip side="bottom">{t("ui.trades.pattern_tip")}</InfoTip>
    </span>
  );
}
