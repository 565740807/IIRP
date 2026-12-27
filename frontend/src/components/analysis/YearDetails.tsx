import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { benchmarkName, yearLabel, type Candle } from "@/lib/analysis";
import { formatDay, formatPrice } from "@/lib/format";
import { useResultTools, type ResultRow } from "@/lib/resultExtensions";
import { sortNumber } from "@/lib/tableSort";
import { cn } from "@/lib/utils";
import type { SeasonalStudy } from "@/components/analysis/seasonalStudy";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { reachStyle } from "@/components/ui/control";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";
import { SignedValue } from "@/components/ui/signed-value";
import { Tag } from "@/components/ui/tag";

const byYear = { id: "year", desc: true };
const keyOf = (candle: Candle) => String(candle.year);

/** A year's name; a button where an installed feature opens the year. */
function YearName({ id, label, tool }: { id: string; label: string; tool?: ResultRow }) {
  if (!tool) return <span tabIndex={-1} data-result-entry={id}
    className="rounded-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">{label}</span>;
  return <Button variant="link" data-result-entry={id} aria-pressed={tool.active} aria-label={tool.name} onClick={tool.toggle}
    className={cn(reachStyle, "h-auto min-w-control justify-start px-0 py-0 text-foreground aria-pressed:font-semibold aria-pressed:underline")}>{label}</Button>;
}

/** Every year of the period in focus: its first and last sessions, the change and the excesses. */
export function YearDetails({ study }: { study: SeasonalStudy }) {
  const { t } = useTranslation();
  const tools = useResultTools();
  const { result, period, name, benchmark, sector } = study;
  const fund = sector?.symbol;
  const rows = useMemo(() => period.years
    .filter((candle) => !(candle.current && candle.status === "not_started")).slice().reverse(), [period]);
  const toolOf = (candle: Candle) => tools
    .map((tool) => tool.row?.({ symbol: result.symbol, period, candle })).find(Boolean);
  const all = useMemo((): ListColumn<Candle>[] => {
    const change = (id: string, head: string, value: (candle: Candle) => string | number | null | undefined, more: Partial<ListColumn<Candle>> = {}): ListColumn<Candle> => ({
      id, head, min: 74, numeric: true, sort: (candle) => sortNumber(value(candle)),
      cell: (candle) => <SignedValue as="ratio" digits={2} value={value(candle)} />, ...more,
    });
    const price = (id: "open" | "close"): ListColumn<Candle> => ({ id, head: t(`ui.analysis.col.${id}`), min: 72, numeric: true,
      hidden: true, priority: 3, sort: (candle) => sortNumber(candle[id]), cell: (candle) => formatPrice(candle[id]) });
    return [
      { id: "year", head: t("ui.analysis.col.year"), min: 84, wrap: true, sort: (candle) => candle.year,
        cell: (candle) => <>
          <YearName id={`${period.key}:${candle.year}`} label={yearLabel(candle, period.cross_year)} tool={toolOf(candle)} />
          {candle.current && <Tag className="ml-1.5">
            {t(candle.status === "in_progress" ? "ui.analysis.status.in_progress" : "ui.analysis.this_year")}</Tag>}
        </> },
      { id: "dates", head: t("ui.analysis.col.sessions"), min: 190, grow: 1.6, wrap: true, priority: 2,
        cell: (candle) => candle.start_date ? (
          <span title={candle.missing_dates?.length ? t("ui.analysis.missing_dates", { dates: candle.missing_dates.join(", ") }) : undefined}>
            <span className="whitespace-nowrap tabular-nums">
              {formatDay(candle.start_date, { numeric: true })} → {formatDay(candle.end_date, { numeric: true })}
            </span>{" "}
            <span className="whitespace-nowrap text-muted-foreground">
              {t("ui.analysis.session_count", { count: candle.sessions })}
              {!!candle.missing_dates?.length && ` · ${t("ui.analysis.missing_count", { count: candle.missing_dates.length })}`}
            </span>
          </span>
        ) : <span className="text-muted-foreground">{t(`ui.analysis.status.${candle.status}`)}</span> },
      price("open"), price("close"),
      change("change", t("ui.analysis.col.change"), (candle) => candle.change, { priority: 0,
        cell: (candle) => candle.change == null && candle.status === "incomplete"
          ? <span className="text-muted-foreground">{t("ui.analysis.status.incomplete")}</span>
          : <SignedValue as="ratio" digits={2} value={candle.change} className="font-medium" /> }),
      ...(benchmark ? [
        change("benchmark", benchmarkName(benchmark), (candle) => candle.benchmark_change, { min: 92 }),
        change("excess", t("ui.analysis.col.excess"), (candle) => candle.excess),
      ] : []),
      ...(fund ? [
        change("sector_return", t("ui.analysis.sector.col.change", { sector: fund }), (candle) => candle.sector_change, { min: 104, priority: 3 }),
        change("sector_excess", t("ui.analysis.sector.col.excess"), (candle) => candle.sector_excess, { min: 104, priority: 2 }),
      ] : []),
    ];
  }, [t, tools, result.symbol, period, benchmark, fund]); // eslint-disable-line react-hooks/exhaustive-deps
  const list = useListColumns("analysis.years", all, true);
  const opens = tools.some((tool) => tool.row);
  return (
    <Card id="a-details" title={t("ui.analysis.detail_title", { ticker: result.symbol, period: name })} actions={list.settings}>
      <DataList label={t("ui.analysis.toc.details")} rows={rows} rowId={keyOf} columns={list.columns} dense height="fit"
        defaultSort={byYear}
        onOpen={opens ? (candle) => toolOf(candle)?.toggle({ ctrlKey: false, metaKey: false }) : undefined}
        rowClass={(candle) => toolOf(candle)?.active ? "bg-selected" : undefined} />
    </Card>
  );
}
