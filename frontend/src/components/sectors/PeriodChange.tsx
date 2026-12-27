import { useTranslation } from "react-i18next";
import { formatDay, formatSignedRatio } from "@/lib/format";
import { useFlash } from "@/lib/flash";
import { PERIODS, periodChange, type Period, type SectorChange, type SectorItem } from "@/lib/sectors";
import { sortNumber } from "@/lib/tableSort";
import { cn } from "@/lib/utils";
import type { ListColumn } from "@/components/ui/data-list";
import { SignedValue } from "@/components/ui/signed-value";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ChangeBasis } from "./SectorNotes";

export const changeNumber = (change: SectorChange) => sortNumber(change.value) ?? null;

/** A period's change; today's lights up for a moment when a quote moves it. Its tip has the two
 * closes it compares, or why there is none. */
export function ChangeCell({ change, period }: { change: SectorChange; period: Period }) {
  const { t } = useTranslation();
  const value = changeNumber(change);
  const flash = useFlash(period === "today" ? value : null);
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn("inline-block cursor-default rounded-sm px-1 transition-colors duration-1000",
          flash === "up" && "bg-up-flash duration-pop", flash === "down" && "bg-down-flash duration-pop")}>
          <SignedValue as="ratio" digits={2} value={value} />
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs flex-col items-start">
        {(change.status === "available" || change.status === "missing") && <ChangeBasis change={change} period={period} />}
        {change.status !== "available" && <p>{t(`ui.sectors.status.${change.status}`)}</p>}
      </TooltipContent>
    </Tooltip>
  );
}

type Periods = { periods?: SectorItem["periods"] | null };

/** The comparison date shared by most rows of a period, for its column head. */
export function commonStart(items: readonly Periods[], period: Period) {
  const counts = new Map<string, number>();
  for (const { periods } of items) {
    if (!periods) continue;
    const change = periodChange({ periods }, period);
    if (change.value != null && change.start_date) counts.set(change.start_date, (counts.get(change.start_date) ?? 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
}

// The order in which a narrow list drops the periods: the first and the longest stay.
const PRIORITY: Record<Period, number> = { today: 0, "1w": 4, "1m": 2, "3m": 3, ytd: 1 };

function PeriodHead({ name, start }: { name: string; start: string | null }) {
  const { t } = useTranslation();
  return <span className="block leading-tight">{name}
    {/* The date keeps its line while it is read, so the rows do not move. */}
    <span className="block whitespace-nowrap">{start ? t("ui.sectors.versus", { day: formatDay(start, { year: false }) }) : "\u00a0"}</span></span>;
}

/** One column a period, with the close it compares to under its name. */
export function periodColumns<T>(t: (key: string) => string, items: readonly Periods[],
  periodsOf: (row: T) => SectorItem["periods"] | null | undefined): ListColumn<T>[] {
  return PERIODS.map((period) => ({
    id: period, min: 80, numeric: true, priority: PRIORITY[period], label: t(`ui.sectors.period.${period}`),
    head: <PeriodHead name={t(`ui.sectors.period.${period}`)} start={commonStart(items, period)} />,
    sort: (row) => {
      const periods = periodsOf(row);
      return periods ? changeNumber(periodChange({ periods }, period)) : null;
    },
    cell: (row) => {
      const periods = periodsOf(row);
      return periods ? <ChangeCell change={periodChange({ periods }, period)} period={period} />
        : <span className="text-muted-foreground">—</span>;
    },
  }));
}

export const changeText = (change: SectorChange) => formatSignedRatio(changeNumber(change), 2);
