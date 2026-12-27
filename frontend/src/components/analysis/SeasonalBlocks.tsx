import { useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Download } from "lucide-react";
import {
  benchmarkName, candleValue, distribution, monthName, pct, seasonalFacts, yearLabel, type Candle, type Period,
} from "@/lib/analysis";
import { ResultSlot, useResultTools } from "@/lib/resultExtensions";
import type { ChartHandle } from "@/lib/useChart";
import { AnnualExtrema } from "@/components/analysis/AnnualExtrema";
import { RankCard } from "@/components/analysis/RankCard";
import { SectorNote } from "@/components/analysis/References";
import type { SeasonalStudy } from "@/components/analysis/seasonalStudy";
import { YearDetails } from "@/components/analysis/YearDetails";
import { YearsChart } from "@/components/analysis/YearsChart";
import { Cell } from "@/components/layout/cells";
import { ChartSpace } from "@/components/layout/chart-space";
import { BoxChart, type BoxRow } from "@/components/ui/box-chart";
import { Card } from "@/components/ui/card";
import { ColumnBars } from "@/components/ui/column-bars";
import { FactList } from "@/components/ui/fact-list";
import { HeatGrid } from "@/components/ui/heat-grid";
import { IconButton } from "@/components/ui/icon-button";

type Choose = { month: number; setMonth: (month: number) => void; setFocused: (symbol: string) => void };

/** Each month's median between its worst and best year; a column chooses its month. */
function MonthsCard({ study, month, setMonth }: { study: SeasonalStudy } & Pick<Choose, "month" | "setMonth">) {
  const { t } = useTranslation();
  const { result, basis } = study;
  const rows = result.data.periods.map((period) => {
    const stats = distribution(period.stats, basis);
    const name = monthName(period.month!);
    return { key: period.key, name: monthName(period.month!, "short"), value: stats.median, low: stats.worst, high: stats.best,
      title: stats.n ? t("ui.analysis.months_title", { month: name, median: pct(stats.median, 1), worst: pct(stats.worst, 1), best: pct(stats.best, 1) })
        : t("ui.analysis.months_none", { month: name }) };
  });
  return (
    <Card id="a-months" title={t("ui.analysis.months_card", { ticker: result.symbol })} note={t("ui.analysis.months_note")}>
      <ChartSpace><ColumnBars label={t("ui.analysis.months_card", { ticker: result.symbol })} rows={rows} digits={1}
        selected={String(month)} onPick={(key) => setMonth(Number(key))} /></ChartSpace>
    </Card>
  );
}

/** Year by month: every change, with the median and the years up of the complete past years. */
function HeatCard({ study, month, setMonth }: { study: SeasonalStudy } & Pick<Choose, "month" | "setMonth">) {
  const { t } = useTranslation();
  const tools = useResultTools();
  const { result } = study;
  const { periods } = result.data;
  const running = (period: Period) => period.years.some((candle) => candle.current && candle.status === "in_progress");
  const periodAt = useMemo(() => new Map(periods.map((period) => [period.key, period])), [periods]);
  // The unit is in the title: a sign and a number are enough in a cell.
  const text = (value: string | null | undefined) => pct(value, 1).replace("%", "");
  const cellOf = (year: string, key: string) => {
    const period = periodAt.get(key)!;
    const candle = period.years.find((item) => String(item.year) === year)!;
    const status = t(`ui.analysis.status.${candle.status}`);
    const none = candle.change == null;
    return {
      text: none ? (candle.status === "not_started" ? "" : "·") : text(candle.change),
      value: none ? null : Number(candle.change), open: candle.status === "in_progress",
      title: none || candle.status === "in_progress" ? status : undefined,
      button: { "data-result-entry": `${key}:${year}`,
        ...tools.map((tool) => tool.cell?.({ symbol: result.symbol, period, candle })).find(Boolean) },
    };
  };
  const years = periods[0]?.years.map((candle) => ({ key: String(candle.year), name: candle.year })).reverse() ?? [];
  return (
    <Card id="a-heat" title={t("ui.chart.grid_title", { ticker: result.symbol })}
      note={`${t("ui.chart.unit_month")} · * ${t("ui.analysis.status.in_progress")}`}>
      <HeatGrid label={t("ui.chart.grid_title", { ticker: result.symbol })} corner={t("ui.analysis.col.year")} full={0.1} least={40}
        selected={String(month)} onColumn={(key) => setMonth(Number(key))}
        columns={periods.map((period) => {
          const extra = tools.map((tool) => tool.column?.({ symbol: result.symbol, period })).find(Boolean);
          return { key: period.key, name: monthName(period.month!, "short"), current: running(period),
            button: { "data-result-entry": period.key, ...extra,
              // A contribution's hint follows the running month's own, never replacing it.
              title: [running(period) ? t("ui.analysis.status.in_progress") : null, extra?.title].filter(Boolean).join(" · ") || undefined } };
        })}
        rows={years} cell={(row, column) => cellOf(row.key, column.key)}
        foot={[
          { key: "median", name: t("ui.analysis.col.median"), cell: ({ key }) => {
            const { median } = periodAt.get(key)!.stats;
            return { text: text(median), value: median == null ? null : Number(median) };
          } },
          { key: "up", name: t("ui.analysis.col.up_short"), cell: ({ key }) => {
            const { stats } = periodAt.get(key)!;
            return { text: stats.n ? `${stats.up}/${stats.n}` : "—" };
          } },
        ]} />
      <div className="mt-2 space-y-2 empty:hidden"><ResultSlot name="controls" /></div>
    </Card>
  );
}

/** The figures the sentence leaves out. */
function FactsCard({ study }: { study: SeasonalStudy }) {
  const { t } = useTranslation();
  const { result, period, benchmark, sector, sectorIncluded, pairing } = study;
  return (
    <Card title={t("ui.analysis.facts_card")} id="a-facts">
      <FactList facts={seasonalFacts(period, benchmark, study.sectorSymbol, result.tracks_benchmark)} />
      <div className="mt-2 space-y-1 text-caption text-muted-foreground">
        <SectorNote reference={sector} included={sectorIncluded} />
        {pairing && pairing.status !== "available" && (
          <p className="text-warn">{t("ui.analysis.benchmark_pending", { name: benchmarkName(pairing.symbol) })}</p>
        )}
      </div>
    </Card>
  );
}

const observed = (candle: Candle) => candle.status === "complete" || (candle.current && candle.status === "in_progress");

/**
 * How the years spread: each month, each ticker, or one ticker's changes beside its excess over the
 * market and the sector. One box alone says no more than the figures, so it is not drawn.
 */
function BoxCard({ study, setMonth, setFocused }: { study: SeasonalStudy } & Pick<Choose, "setMonth" | "setFocused">) {
  const { t } = useTranslation();
  const chart = useRef<ChartHandle>(null);
  const { kind, analysis, result, period, periodOf, benchmark, sectorSymbol, basis } = study;
  const single = kind === "interval" && analysis.results.length < 2;
  const groups = useMemo((): BoxRow[] => {
    const row = (key: string, name: string, from: Period, measure = basis): BoxRow => ({
      key, name, stats: distribution(from.stats, measure),
      points: from.years.filter(observed).map((candle) => {
        const year = yearLabel(candle, from.cross_year);
        return { id: `${key}:${candle.year}`, name: candle.current ? t("ui.analysis.box.current", { year }) : year,
          value: candleValue(candle, measure), current: candle.current };
      }),
    });
    if (kind === "monthly") return result.data.periods.map((item) => row(item.key, monthName(item.month!), item));
    if (!single) return analysis.results.map((item) => row(item.symbol, item.symbol, periodOf(item)));
    return [row("absolute", t("ui.analysis.basis.absolute"), period, "absolute"),
      ...(benchmark ? [row("market", t("ui.analysis.basis.market"), period, "market")] : []),
      ...(sectorSymbol ? [row("sector", t("ui.analysis.basis.sector"), period, "sector")] : [])];
  }, [kind, single, analysis.results, result, period, basis, benchmark, sectorSymbol, t]); // eslint-disable-line react-hooks/exhaustive-deps
  if (groups.length < 2) return null;
  const title = t(kind === "monthly" ? "ui.analysis.box.months" : single ? "ui.analysis.box.measures" : "ui.analysis.box.tickers");
  return (
    <Card id="a-box" title={title} note={single ? undefined : t(`ui.analysis.basis.${basis}`)} info={t("ui.analysis.box.legend")}
      actions={<IconButton label={t("ui.analysis.save_png")} onClick={() => chart.current?.save()}><Download /></IconButton>}>
      <BoxChart ref={chart} label={`${result.symbol} ${title}`} groups={groups}
        onGroup={single ? undefined : (key) => kind === "monthly" ? setMonth(Number(key)) : setFocused(key)} />
    </Card>
  );
}

/** The blocks under the answer: which months or years, how they rank and spread, and each year. */
export function SeasonalBlocks({ study, view, setView, month, setMonth, setFocused }: {
  study: SeasonalStudy; view: "months" | "tickers"; setView: (view: "months" | "tickers") => void;
} & Choose) {
  const { kind, analysis, result } = study;
  const monthly = kind === "monthly";
  const ranking = <RankCard study={study} view={view} setView={setView} month={month} setMonth={setMonth} setFocused={setFocused} />;
  const facts = <FactsCard study={study} />;
  return (
    <>
      {monthly ? <>
        <Cell span={8} mid={12} chart>
          <MonthsCard study={study} month={month} setMonth={setMonth} />
          <HeatCard study={study} month={month} setMonth={setMonth} />
        </Cell>
        <Cell span={4} mid={12}>{ranking}</Cell>
        <Cell span={12}><ResultSlot name="panel" /></Cell>
        <Cell span={12}><ResultSlot name="wide" /></Cell>
        <Cell span={8} mid={12} chart><YearsChart study={study} /></Cell>
        <Cell span={4} mid={12}>
          {facts}
          {result.data.annual_extrema && <AnnualExtrema data={result.data.annual_extrema} />}
        </Cell>
      </> : <>
        <Cell span={8} mid={12} chart><YearsChart study={study} /></Cell>
        <Cell span={4} mid={12}>{analysis.results.length > 1 && ranking}{facts}</Cell>
        <Cell span={12}><ResultSlot name="controls" /></Cell>
        <Cell span={12}><ResultSlot name="panel" /></Cell>
      </>}
      <Cell span={7} mid={12}><YearDetails study={study} /></Cell>
      <Cell span={5} mid={12}><BoxCard study={study} setMonth={setMonth} setFocused={setFocused} /></Cell>
    </>
  );
}
