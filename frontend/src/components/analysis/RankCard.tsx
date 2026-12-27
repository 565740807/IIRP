import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  benchmarkName, distribution, monthName, periodName, type Basis, type PeriodStats, type SectorReference,
} from "@/lib/analysis";
import { sortNumber } from "@/lib/tableSort";
import { SectorBadge } from "@/components/analysis/References";
import type { SeasonalStudy } from "@/components/analysis/seasonalStudy";
import { UpShare } from "@/components/analysis/UpShare";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { LargeView } from "@/components/ui/large-view";
import { useListColumns } from "@/components/ui/list-columns";
import { Segmented } from "@/components/ui/segmented";
import { SignedValue } from "@/components/ui/signed-value";

type Row = {
  key: string; label: string; stats: PeriodStats; sector?: SectorReference | null;
  /** The row's security is the benchmark's market itself (SPY against the S&P 500). */
  tracks?: boolean;
};
type Column = ListColumn<Row>;

const Change = ({ value }: { value: unknown }) => <SignedValue as="ratio" digits={1} value={value} />;

/**
 * The columns of the ranking. ``brief`` for the block beside the chart: the name, the median, the
 * years up and the excess; otherwise all of them, the less asked for starting in the settings.
 */
function useColumns({ months, benchmark, sector, basis, brief }: {
  months: boolean; benchmark: string | null; sector: boolean; basis: Basis; brief: boolean;
}) {
  const { t } = useTranslation();
  return useMemo((): Column[] => {
    const of = (row: Row) => distribution(row.stats, basis);
    const signed = (id: string, head: string, value: (row: Row) => string | number | null | undefined, more: Partial<Column> = {}): Column => ({
      id, head, min: 68, numeric: true, sort: (row) => sortNumber(value(row)), cell: (row) => <Change value={value(row)} />, ...more,
    });
    const ratio = (up: number, n: number) => n ? `${up}/${n}` : "—";
    const name: Column = months
      ? { id: "month", head: t("ui.analysis.col.month"), min: 64, wrap: true, asc: true, sort: (row) => Number(row.key),
        cell: (row) => <span className="font-medium">{row.label}</span> }
      : { id: "ticker", head: t("ui.analysis.col.ticker"), min: brief ? 64 : 120, wrap: true, asc: true, sort: (row) => row.key,
        cell: (row) => <span className="font-semibold">{row.key}{!brief && <SectorBadge reference={row.sector} />}</span> };
    const median = signed("median", t("ui.analysis.col.median"), (row) => of(row).median, { priority: 0 });
    const excess = signed("excess", t("ui.analysis.col.median_excess"), (row) => row.stats.median_excess,
      { info: brief ? undefined : t("ui.analysis.col.excess_tip"), min: 84, priority: 2 });
    const up: Column = { id: "up", head: t(basis === "absolute" ? "ui.analysis.col.up_short" : "ui.analysis.basis.absolute_up"),
      min: brief ? 56 : 190, numeric: true, priority: 1, info: brief ? undefined : t("ui.analysis.col.up_tip"),
      sort: (row) => sortNumber(row.stats.up_ratio),
      cell: (row) => brief ? ratio(row.stats.up, row.stats.n) : <UpShare stats={row.stats} inline /> };
    if (brief) return [name, median, up, ...(benchmark ? [excess] : [])];
    const extreme = (side: "best" | "worst") => signed(side, t(`ui.analysis.col.${side}`), (row) => of(row)[side], {
      min: 104, hidden: side === "worst", cell: (row) => <>
        <Change value={of(row)[side]} />
        {basis === "absolute" && row.stats[`${side}_year`] != null
          && <span className="ml-1 text-muted-foreground">{row.stats[`${side}_year`]}</span>}
      </> });
    return [
      name,
      ...(months ? [] : [{ id: "n", head: "N", min: 56, numeric: true, info: t("ui.analysis.col.n_tip"),
        sort: (row: Row) => of(row).n, cell: (row: Row) => `${of(row).n}/${row.stats.target_n}` }]),
      median, up, ...(benchmark ? [excess] : []),
      ...(sector ? [signed("sector_excess", t("ui.analysis.sector.col.median_excess"), (row) => row.stats.sector_median_excess, { min: 110 })] : []),
      signed("mean", t("ui.analysis.col.mean"), (row) => of(row).mean),
      { id: "quartiles", head: t("ui.analysis.col.quartiles"), min: 130, numeric: true, info: t("ui.analysis.col.quartiles_tip"),
        sort: (row) => sortNumber(of(row).q25),
        cell: (row) => of(row).n ? <><Change value={of(row).q25} /> {t("ui.analysis.range_to")} <Change value={of(row).q75} /></> : "—" },
      extreme("best"), extreme("worst"),
      ...(benchmark ? [{ id: "beat", head: t("ui.analysis.col.beat", { benchmark: benchmarkName(benchmark) }), min: 100, numeric: true,
        hidden: true, sort: (row: Row) => sortNumber(row.stats.beat_ratio),
        cell: (row: Row) => row.tracks ? <span className="text-muted-foreground">{t("ui.analysis.tile.own_market")}</span>
          : ratio(row.stats.beat, row.stats.paired_n) }] : []),
      ...(sector ? [
        { id: "sector_beat", head: t("ui.analysis.sector.col.beat"), min: 90, numeric: true, hidden: true,
          sort: (row: Row) => sortNumber(row.stats.sector_beat_ratio),
          cell: (row: Row) => ratio(row.stats.sector_beat, row.stats.sector_paired_n) },
        signed("sector_return", t("ui.analysis.sector.col.return"), (row) => row.stats.sector_median, { min: 110, hidden: true }),
      ] : []),
    ];
  }, [t, months, benchmark, sector, basis, brief]);
}

const byMedian = { id: "median", desc: true };
const keyOf = (row: Row) => row.key;

/** Every column of the ranking, in the large view. */
function FullRanking({ table, rows, selected, onSelect, ...columns }: {
  table: string; rows: Row[]; selected: string; onSelect: (key: string) => void;
  months: boolean; benchmark: string | null; sector: boolean; basis: Basis;
}) {
  const { t } = useTranslation();
  const list = useListColumns(table, useColumns({ ...columns, brief: false }), true);
  return (
    <div className="space-y-2">
      <div className="flex justify-end">{list.settings}</div>
      <DataList label={t("ui.analysis.toc.ranking")} rows={rows} rowId={keyOf} columns={list.columns} dense height="fit"
        defaultSort={byMedian} selected={selected} onSelect={onSelect} />
    </div>
  );
}

/**
 * The months of the ticker in focus, or the tickers in the period in focus, ranked by median; a
 * line chooses its month or ticker for the whole page. All the columns are in the large view.
 */
export function RankCard({ study, view, setView, month, setMonth, setFocused }: {
  study: SeasonalStudy; view: "months" | "tickers"; setView: (view: "months" | "tickers") => void;
  month: number; setMonth: (month: number) => void; setFocused: (symbol: string) => void;
}) {
  const { t } = useTranslation();
  const [large, setLarge] = useState(false);
  const { kind, analysis, result, period, periodOf, name, benchmark, sectorSymbol, basis } = study;
  const several = analysis.results.length > 1;
  const months = kind === "monthly" && (view === "months" || !several);
  const rows = useMemo((): Row[] => months
    ? result.data.periods.map((item) => ({ key: item.key, label: periodName(item), stats: item.stats, tracks: result.tracks_benchmark }))
    : analysis.results.map((item) => ({ key: item.symbol, label: item.symbol, stats: periodOf(item).stats,
      sector: item.data.metadata.sector, tracks: item.tracks_benchmark })),
  [months, result, analysis.results, period.key]); // eslint-disable-line react-hooks/exhaustive-deps
  const columns = { months, benchmark, sector: !!sectorSymbol, basis };
  const brief = useColumns({ ...columns, brief: true });
  const selected = months ? String(month) : result.symbol;
  const choose = (key: string) => months ? setMonth(Number(key)) : setFocused(key);
  const title = months ? t("ui.analysis.rank_months", { ticker: result.symbol }) : t("ui.analysis.rank_tickers", { period: name });
  return (
    <Card id="a-ranking" title={title} note={t("ui.analysis.rank_note")}
      actions={<>
        {kind === "monthly" && several && (
          <Segmented label={t("ui.chart.view")} value={view} onValue={setView} options={[
            { value: "months", label: t("ui.analysis.view_months") },
            { value: "tickers", label: t("ui.analysis.view_tickers", { month: monthName(month) }) },
          ]} />
        )}
        <Button size="control" variant="ghost" data-rank-all onClick={() => setLarge(true)}>{t("ui.analysis.rank_all")}</Button>
      </>}>
      <DataList label={title} rows={rows} rowId={keyOf} columns={brief} dense height="fit"
        defaultSort={byMedian} selected={selected} onSelect={choose} />
      <LargeView open={large} onOpenChange={setLarge} title={title}>
        <FullRanking table={months ? "analysis.months" : "analysis.tickers"} rows={rows} selected={selected}
          onSelect={choose} {...columns} />
      </LargeView>
    </Card>
  );
}
