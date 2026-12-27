import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { benchmarkName, pct, yearLabel } from "@/lib/analysis";
import type { SeasonalStudy } from "@/components/analysis/seasonalStudy";
import { YearCandles } from "@/components/analysis/YearCandles";
import { ChartSpace } from "@/components/layout/chart-space";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { ColumnBars, ColumnKey, type ColumnBar } from "@/components/ui/column-bars";
import { Segmented } from "@/components/ui/segmented";

/** Each year of the period in focus from its first open: columns against the market, or candles
 * with the period's high and low, beside the market and the sector. */
export function YearsChart({ study }: { study: SeasonalStudy }) {
  const { t } = useTranslation();
  const [view, setView] = useState<"bars" | "candles">("bars");
  // References hidden from the candles.
  const [off, setOff] = useState<readonly string[]>([]);
  const { kind, result, period, name, benchmark, sector } = study;
  const market = benchmark && benchmarkName(benchmark);
  const rows = useMemo(() => period.years.filter((candle) => candle.change != null || !candle.current)
    .map((candle): ColumnBar => {
      const label = yearLabel(candle, period.cross_year);
      const words = [candle.change == null ? t(`ui.analysis.status.${candle.status}`) : pct(candle.change, 2),
        market && candle.benchmark_change != null && `${market} ${pct(candle.benchmark_change, 2)}`,
        candle.excess != null && `${t("ui.analysis.col.excess")} ${pct(candle.excess, 2)}`,
        candle.status === "in_progress" && t("ui.analysis.status.in_progress")];
      return { key: String(candle.year), name: label, value: candle.change, open: candle.status === "in_progress",
        tick: benchmark ? candle.benchmark_change : null, title: `${label}: ${words.filter(Boolean).join(" · ")}` };
    }), [period, benchmark, market, t]);
  const legend = t(benchmark ? "ui.analysis.chart_legend_benchmark" : "ui.analysis.chart_legend", { benchmark: benchmark ?? "" });
  const toggle = (key: string) => setOff((now) => now.includes(key) ? now.filter((item) => item !== key) : [...now, key]);
  const references = [
    ...(market ? [{ key: "benchmark", label: market }] : []),
    ...(sector?.symbol ? [{ key: "sector", label: sector.symbol }] : []),
  ];
  return (
    <Card id="a-candles" title={t("ui.analysis.chart_title", { ticker: result.symbol, period: name })}
      note={t("ui.chart.unit_period")}
      info={view === "bars" ? <>
        <span className="block">{t("ui.analysis.bars_column")}</span>
        {benchmark && <span className="block">{t("ui.analysis.bars_tick")}</span>}
      </> : legend}
      actions={<Segmented label={t("ui.chart.view")} value={view} onValue={setView} options={[
        { value: "bars", label: t("ui.chart.view_bars") }, { value: "candles", label: t("ui.chart.view_candles") },
      ]} />}>
      {view === "bars" ? <>
        <ChartSpace><ColumnBars label={t("ui.analysis.chart_title", { ticker: result.symbol, period: name })} rows={rows} digits={1} /></ChartSpace>
        <ColumnKey items={[...(market ? [{ mark: "tick" as const, label: market }] : []),
          ...(rows.some((row) => row.open) ? [{ mark: "open" as const, label: t("ui.analysis.status.in_progress") }] : [])]} />
      </> : <>
        <div className="flex flex-wrap items-center gap-1.5">
          {references.map(({ key, label }) => (
            <Chip key={key} label={label} data-reference={key} title={t("ui.chart.toggle")} pressed={!off.includes(key)} onClick={() => toggle(key)} />
          ))}
        </div>
        <YearCandles candles={period.years} cross={period.cross_year}
          benchmark={off.includes("benchmark") ? null : benchmark}
          sector={off.includes("sector") ? null : sector?.symbol}
          title={`${result.symbol} ${name}`} />
      </>}
      {kind === "monthly" && period.stats.n > 0 && <p className="mt-1.5 text-caption text-muted-foreground">
        {t("ui.chart.years", { up: period.stats.up, count: period.stats.n, median: pct(period.stats.median, 2) })}</p>}
    </Card>
  );
}
