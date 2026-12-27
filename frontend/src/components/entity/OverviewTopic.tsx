import { Fragment, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { InsiderSummary, type Summary } from "@/components/company/InsiderSummary";
import { NextEarnings } from "@/components/company/NextEarnings";
import { MonthPattern, type useSeasonality } from "@/components/company/Seasonality";
import { Card } from "@/components/ui/card";
import { useOverviewCards, useTakenBlocks, type OverviewCard } from "@/lib/entityExtensions";
import { sourceContext } from "@/lib/navigation";

/** A card in place of one of the page's own blocks is there from the start. */
const first = (card: OverviewCard) => !!card.takes?.length;

/**
 * A stock's overview, the first topic beside its chart: six months of its insiders, the next
 * earnings (unless a feature's card shows them), this month's pattern, the features' other cards
 * and what the company is. Each block says its own failure and leaves the others.
 */
export function OverviewTopic({ ticker, summary, summaryUpdating, status, season, seasonUpdating,
  insiders, children }: {
  ticker: string | null | undefined;
  summary: UseQueryResult<Summary, Error>;
  summaryUpdating: boolean;
  /** Whether the company was ever fetched, for the sentence of a range without trades. */
  status: string | null | undefined;
  season: ReturnType<typeof useSeasonality>;
  seasonUpdating: boolean;
  /** The address of the insiders' topic. */
  insiders: string;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const from = sourceContext(location);
  const cards = useOverviewCards();
  const taken = useTakenBlocks();
  // Its words unlinked while the company loads; none for a company without a ticker.
  const study = (path: string, label: string) => ticker === null ? undefined
    : { to: ticker ? `${path}?tickers=${encodeURIComponent(ticker)}` : null, state: from, label };
  return <>
    <Card plain id="insider-summary" title={t("ui.entity.overview.insider")} updating={summaryUpdating}
      more={{ to: insiders, state: location.state, label: t("ui.entity.overview.all") }}>
      <InsiderSummary read={summary} status={status} />
    </Card>
    {!taken.has("earnings") && (
      <Card plain id="earnings" title={t("ui.entity.overview.earnings")}
        more={study("/analysis/earnings", t("ui.entity.stock.tab.earnings"))}>
        <NextEarnings ticker={ticker} none={t("ui.entity.overview.earnings_none")} wrap />
      </Card>
    )}
    {cards.filter(first).map((card) => <Fragment key={card.id}>{card.node}</Fragment>)}
    <Card plain id="month" title={t("ui.entity.overview.month")} updating={seasonUpdating}
      more={study("/analysis/monthly", t("ui.entity.stock.tab.monthly"))}>
      <MonthPattern ticker={ticker} query={season} />
    </Card>
    {/* Cards that may or may not come stand below the ones that always do, which then stay put. */}
    {cards.filter((card) => !first(card)).map((card) => <Fragment key={card.id}>{card.node}</Fragment>)}
    {children}
  </>;
}
