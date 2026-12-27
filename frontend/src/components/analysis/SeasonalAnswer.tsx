import { Trans, useTranslation } from "react-i18next";
import {
  distribution, extremeMonths, monthName, pct, periodName, seasonalFigures,
} from "@/lib/analysis";
import { ResultSlot, useResultTools } from "@/lib/resultExtensions";
import type { SeasonalStudy } from "@/components/analysis/seasonalStudy";
import { Conclusion } from "@/components/ui/conclusion";
import { SignedValue } from "@/components/ui/signed-value";
import type { StatTileItem } from "@/components/ui/stat-tiles";

/** Best and worst year of the sample, where no installed feature shows its own. */
function useExtremes({ period, basis }: SeasonalStudy): StatTileItem[] {
  const { t } = useTranslation();
  const own = useResultTools().some((tool) => tool.header);
  const stats = distribution(period.stats, basis);
  if (own || !stats.n) return [];
  return (["best", "worst"] as const).map((side) => ({
    key: side, label: t(`ui.analysis.tile.${side}`), value: pct(stats[side], 1), tone: stats[side],
    detail: basis === "absolute" ? period.stats[`${side}_year`] ?? undefined : t(`ui.analysis.basis.${basis}`),
  }));
}

/** The answer first: one sentence for the ticker and period in focus and its key figures. */
export function SeasonalAnswer({ study }: { study: SeasonalStudy }) {
  const { t } = useTranslation();
  const { kind, analysis, result, period, name, benchmark, basis } = study;
  const { stats } = period;
  const across = analysis.comparisons?.[period.key];
  const range = kind === "monthly" ? extremeMonths(result.data.periods) : null;
  const months = (periods: number[]) => periods.map((month) => monthName(month)).join(t("ui.analysis.extrema.join"));
  const extremes = useExtremes(study);
  const spread = across && across.count > 1 && t("ui.analysis.across", {
    count: across.count, period: periodName(period), high: pct(across.high, 2), high_ticker: across.high_ticker,
    low: pct(across.low, 2), low_ticker: across.low_ticker, positive: across.positive,
  });
  return (
    <div id="a-summary" className="scroll-mt-[calc(var(--bar-height)+1rem)]">
      <Conclusion id={`${result.symbol}:${period.key}`}
        figures={[...seasonalFigures(period, benchmark, result.tracks_benchmark), ...extremes]}
        extra={<ResultSlot name="header" symbol={result.symbol} basis={basis} period={period.key}
          onLocate={study.onLocate} />}
        note={spread || undefined}>
        {stats.n ? (
          <Trans t={t} i18nKey={range ? "ui.analysis.headline_months" : "ui.analysis.headline"} count={stats.n}
            values={{ period: name, ticker: result.symbol, up: stats.up, n: stats.n, median: pct(stats.median, 2),
              high: range && months(range.high), low: range && months(range.low) }}
            components={{ tone: <SignedValue as="ratio" digits={2} value={stats.median} /> }} />
        ) : t("ui.analysis.conclusion.empty", { period: name, ticker: result.symbol })}
      </Conclusion>
    </div>
  );
}
