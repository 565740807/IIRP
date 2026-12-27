import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { benchmarkName, pct } from "@/lib/analysis";
import type { EventResult, WindowKey } from "@/lib/events";
import { sortNumber } from "@/lib/tableSort";
import { SectorBadge } from "@/components/analysis/References";
import { UpShare } from "@/components/analysis/UpShare";
import { Change } from "@/components/events/eventColumns";
import type { EventStudy } from "@/components/events/eventStudy";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";

/** Several tickers ranked by the median of their first session; a line shows its ticker. */
export function TickersCard({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const { results, result, benchmark, onFocus } = study;
  const columns = useMemo((): ListColumn<EventResult>[] => {
    const median = (key: WindowKey, head: string, more: Partial<ListColumn<EventResult>> = {}): ListColumn<EventResult> => ({
      id: key, head, min: 96, numeric: true, priority: 2, sort: (row) => sortNumber(row.summary[key]?.median),
      cell: (row) => <Change value={row.summary[key]?.median} />, ...more });
    const first = (row: EventResult) => row.summary.reaction;
    const n = results[0]?.n ?? 0;
    return [
      { id: "ticker", head: t("ui.analysis.col.ticker"), min: 130, asc: true, sort: (row) => row.symbol,
        cell: (row) => <span className="font-semibold tabular-nums">{row.symbol}<SectorBadge reference={row.sector} /></span> },
      { id: "n", head: "N", min: 36, numeric: true, sort: (row) => first(row)?.n ?? 0, cell: (row) => first(row)?.n ?? 0 },
      median("reaction", t("ui.events.col.reaction_median"), { priority: 0, min: 110 }),
      { id: "up", head: t("ui.events.col.up"), min: 230, numeric: true, info: t("ui.events.col.up_tip"),
        sort: (row) => sortNumber(first(row)?.up_ratio), cell: (row) => first(row) ? <UpShare stats={first(row)!} inline /> : "—" },
      median("gap", t("ui.events.col.gap_median")),
      median("before", t("ui.events.col.before_median", { n }), { min: 124 }),
      median("after", t("ui.events.col.after_median", { n }), { min: 124 }),
      { id: "abs", head: t("ui.events.col.abs_median"), min: 100, numeric: true, priority: 3, info: t("ui.events.col.abs_median_tip"),
        sort: (row) => sortNumber(first(row)?.abs_median), cell: (row) => pct(first(row)?.abs_median).replace(/^\+/, "") },
      ...(benchmark ? [{ id: "beat", head: t("ui.analysis.col.beat", { benchmark: benchmarkName(benchmark) }), min: 108, numeric: true, priority: 3,
        sort: (row: EventResult) => sortNumber(first(row)?.beat_ratio),
        cell: (row: EventResult) => first(row)?.paired_n ? `${first(row)!.beat}/${first(row)!.paired_n}` : "—" }] : []),
      ...(results.some((row) => row.sector_comparison_included) ? [{ id: "sector_excess", head: t("ui.analysis.sector.col.median_excess"),
        min: 124, numeric: true, priority: 3, sort: (row: EventResult) => sortNumber(first(row)?.sector_median_excess),
        cell: (row: EventResult) => <Change value={first(row)?.sector_median_excess} /> }] : []),
    ];
  }, [t, results, benchmark]);
  const list = useListColumns("events.tickers", columns, true);
  return (
    <Card id="e-tickers" title={t("ui.events.rank_title")} actions={list.settings}>
      <DataList label={t("ui.events.rank_title")} rows={results} rowId={(row) => row.symbol} columns={list.columns} dense height="fit"
        defaultSort={{ id: "reaction", desc: true }} selected={result.symbol} onSelect={onFocus} />
    </Card>
  );
}
