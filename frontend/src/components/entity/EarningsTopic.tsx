import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { components } from "@/generated/api";
import { isGuest } from "@/lib/access";
import { client, unwrap } from "@/lib/api-client";
import { SPANS, useChartDrawing, useChartPart, useEntityChart } from "@/lib/entityChart";
import { formatDay, formatNumber } from "@/lib/format";
import { monthsBefore, todayEt } from "@/lib/insiderPrefs";
import { sourceContext } from "@/lib/navigation";
import { NextEarnings } from "@/components/company/NextEarnings";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { ReadState } from "@/components/ui/read-state";
import { SignedValue } from "@/components/ui/signed-value";
import { Tag } from "@/components/ui/tag";

type Past = components["schemas"]["PastEarnings"];
const rowId = (row: Past) => row.day;
const TONE = { beat: "up", inline: "neutral", miss: "down" } as const;

/** A stock's past earnings releases, the owner's only. */
function usePastEarnings(ticker: string | null | undefined) {
  const symbol = ticker?.split(",")[0].trim() || null;
  return useQuery({
    enabled: !!symbol && !isGuest(),
    queryKey: ["past-earnings", symbol],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/market/{symbol}/past-earnings",
      { params: { path: { symbol: symbol! } }, signal })),
    staleTime: 5 * 60_000,
  });
}

function useColumns(): ListColumn<Past>[] {
  const { t } = useTranslation();
  return useMemo(() => [
    { id: "day", head: t("ui.entity.earnings.day"), min: 118, priority: 0, asc: false, sort: (row) => row.day,
      cell: (row) => <span className="tabular-nums">{formatDay(row.day, { year: true, numeric: true })}
        {row.session && <span className="ml-1.5 text-caption text-muted-foreground" title={t(`ui.entity.overview.earnings_session.${row.session}`)}>
          {t(`ui.entity.earnings.session.${row.session}`)}</span>}</span> },
    { id: "change", head: t("ui.entity.earnings.change"), info: t("ui.entity.earnings.change_info"), min: 76, priority: 0,
      numeric: true, sort: (row) => (row.change == null ? null : Number(row.change)),
      cell: (row) => <SignedValue value={row.change} as="ratio" /> },
    { id: "eps", head: t("ui.entity.earnings.eps"), min: 104, priority: 1, numeric: true, sort: (row) => row.eps_actual,
      cell: (row) => row.eps_actual == null ? <span className="text-muted-foreground">—</span> : <>
        {formatNumber(row.eps_actual, 2)}
        {row.eps_estimate != null && <span className="text-muted-foreground"> / {formatNumber(row.eps_estimate, 2)}</span>}</> },
    { id: "surprise", head: t("ui.entity.earnings.surprise"), min: 68, grow: 0, priority: 2, sort: (row) => row.surprise,
      cell: (row) => row.surprise ? <Tag tone={TONE[row.surprise]}>{t(`ui.entity.earnings.${row.surprise}`)}</Tag> : null },
    { id: "filing", head: "8-K", min: 52, grow: 0, priority: 3,
      cell: (row) => row.source_url && <a href={row.source_url} target="_blank" rel="noreferrer"
        className="underline underline-offset-2">8-K</a> },
  ], [t]);
}

/** The releases as a list and as lines on the page's chart; one chosen is brought into the chart's
 * span and named on it. */
function PastList({ items, columns }: { items: Past[]; columns: ListColumn<Past>[] }) {
  const { t } = useTranslation();
  const chart = useEntityChart();
  const [chosen, setChosen] = useState<string | null>(null);
  const span = useChartPart("span");
  // Only the days within the chart's span: one before it would stand at its edge.
  useChartDrawing("earnings", useMemo(() => {
    // The span of the insiders' trades is as long as they are: every day may be in it.
    const from = span in SPANS ? monthsBefore(todayEt(), SPANS[span as keyof typeof SPANS]) : "";
    return { lines: items.map((row) => ({ day: row.day, date: row.reaction_day ?? row.day })).filter(({ date }) => date >= from)
      .map(({ day, date }) => ({ date, label: !chosen || day === chosen ? t("ui.entity.earnings.mark") : "" })) };
  }, [items, chosen, span, t]));
  return (
    <DataList label={t("ui.entity.earnings.past")} rows={items} rowId={rowId} columns={columns} dense height="page"
      selected={chosen} onSelect={(day) => { setChosen(day); chart.reach(day); }} />
  );
}

/** The earnings topic beside the chart: the next release, the past ones with how the price took
 * them, and the way to the study of both. */
export function EarningsTopic({ ticker }: { ticker: string | null | undefined }) {
  const { t } = useTranslation();
  const location = useLocation();
  const past = usePastEarnings(ticker);
  const columns = useColumns();
  const saved = past.data?.items ?? [];
  const typical = past.data?.typical_move;
  return <>
    <Card plain id="earnings-next" title={t("ui.entity.overview.earnings")} more={{ state: sourceContext(location),
      to: ticker ? `/analysis/earnings?tickers=${encodeURIComponent(ticker)}` : null, label: t("ui.entity.earnings.study") }}>
      <NextEarnings ticker={ticker} none={t("ui.entity.overview.earnings_none")} wrap />
    </Card>
    {/* The large view has room for every column. */}
    <Card plain id="earnings-past" title={t("ui.entity.earnings.past")} zoom={saved.length > 0
      && <DataList label={t("ui.entity.earnings.past")} rows={saved} rowId={rowId} columns={columns} dense height="page" />} note={typical != null && t("ui.entity.earnings.typical", {
      move: `${formatNumber(Number(typical) * 100, 1)}%`, count: past.data?.moves })}>
      <ReadState read={past} skeleton="list" empty={({ items }) => !items.length && {
        title: t("ui.entity.earnings.none"), reason: t("ui.entity.earnings.none_reason") }}>
        {({ items }) => <PastList items={items} columns={columns} />}
      </ReadState>
    </Card>
  </>;
}
