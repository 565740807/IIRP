import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { formatEt } from "@/lib/format";
import type { IndexFilter as Index } from "@/lib/insiderOverview";
import { useKeptChoice } from "@/lib/keptChoice";
import { useRestart } from "@/lib/queries";
import { usePageVisible } from "@/lib/refresh";
import { TickerBatch } from "@/lib/tickerMarks";
import { choiceFrom, withChoice } from "@/lib/urlChoice";
import { useIncludeToday } from "@/lib/viewPrefs";
import { useInsiderN, useTradeWindows } from "@/lib/windows";
import { ListLayout } from "@/components/layout/list-layout";
import { SectionHead } from "@/components/shell/SectionHead";
import { TodayChip } from "@/components/analysis/TodayLine";
import { Button } from "@/components/ui/button";
import { DataList } from "@/components/ui/data-list";
import { InfoTip } from "@/components/ui/info";
import { useListColumns } from "@/components/ui/list-columns";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { Segmented } from "@/components/ui/segmented";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState, ProgressState, RefreshError, RetryButton, TableSkeleton } from "@/components/ui/states";
import { FloatingWaitNote } from "@/components/prices/PriceWaitNote";
import { SIZE_FILTERS, SIZE_OFF, SizeHiddenNote, sizeOn } from "@/components/size/SizeFilters";
import { IndexTrouble } from "@/components/insider/IndexFilter";
import { CurrentQuoteStatus, MismatchRatio, type CompanyQuote } from "@/components/insider/InsiderPrice";
import { InsiderStats } from "@/components/insider/InsiderStats";
import { Lookup } from "@/components/insider/Lookup";
import { CompanyPreview } from "@/components/insider/overview/CompanyPreview";
import { isTrade, tabSide, useOverviewColumns, type OverviewRow } from "@/components/insider/overview/columns";
import {
  DEFAULTS, TABS, useFilters, useKnownSector, useOverview, type Overview, type Tab,
} from "@/components/insider/overview/filters";
import { OverviewFilters } from "@/components/insider/overview/OverviewFilters";
import { TradeDetail } from "@/components/insider/trade/TradeDetail";

/** The prices whose quote day the page names. */
const quotes = (data: Overview): CompanyQuote[] => [
  ...data.cluster_buys.items.map((row) => ({ company: row.issuer_id, price: row.buy_price })),
  ...data.cluster_sales.items.map((row) => ({ company: row.issuer_id, price: row.sell_price })),
  ...data.companies.items.flatMap((row) => [row.buy_price, row.sell_price]
    .map((price) => ({ company: row.issuer_id, price }))),
];
const rowId = (row: OverviewRow) => row.key;
const href = (row: OverviewRow) => isTrade(row) ? `/transactions/${row.id}` : `/companies/${row.issuer_id}`;

/** What the chosen tab lists, by which rule, and how much of it is shown or left out. */
function Rule({ data, tab, values }: { data: Overview; tab: Tab; values: ReturnType<typeof useFilters>["values"] }) {
  const { t } = useTranslation();
  const { total, items, price_mismatch_rows: mismatched } = data[tab];
  const excluded = values.excludeCluster === "true" || values.exclude === "true";
  return <p className="flex flex-wrap items-baseline gap-x-3 text-caption text-muted-foreground" data-overview-rule>
    <span className="font-medium text-foreground">{t(`ui.overview.${tab}`, { days: values.clusterDays, people: values.clusterPeople,
      plans: t(excluded ? "ui.overview.plans_excluded" : "ui.overview.plans_included") })}</span>
    {items.length > 0 && <span className="tabular-nums">{t("ui.overview.shown_of", { total, shown: items.length })}</span>}
    {(mismatched ?? 0) > 0 && <span className="text-warn">† {t("ui.overview.mismatch_excluded", { count: mismatched })}</span>}
  </p>;
}

/** Purchases by several insiders, the largest trades and the companies' totals over the last days,
 * one list at a time (?tab=), with the chosen trade or company beside it. */
export function InsidersPage() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const [params, setParams] = useSearchParams();
  const tab = choiceFrom(params, "tab", TABS, "cluster_buys");
  const chooseTab = (next: Tab) => setParams(
    withChoice(new URLSearchParams(window.location.search), "tab", next, "cluster_buys"), { replace: true });
  const filters = useFilters();
  const { values, size, setters, query } = filters;
  // Scrolling to the end grows the company list; any filter or order change starts again.
  const [companyLimit, setCompanyLimit] = useState<number | undefined>(undefined);
  const signature = JSON.stringify(query);
  useEffect(() => setCompanyLimit(undefined), [signature]);
  const { query: overview, quoteError, quotesStalled, retry: retryQuotes } = useOverview(query, companyLimit);
  const restart = useRestart(["insider-overview"]);
  const data = overview.data;
  useKnownSector(filters, data?.sectors ?? null);

  const { n } = useInsiderN();
  const windows = useTradeWindows(useMemo(() => data?.price_keys ?? [], [data]), n, visible, true);
  const [withToday, setWithToday] = useIncludeToday();
  const priceError = windows.error ?? quoteError;

  const section = data?.[tab];
  const rows = useMemo(() => ((section?.items ?? []) as (Omit<OverviewRow, "key"> & { id?: string; issuer_id: string })[])
    .map((row) => ({ ...row, key: row.id ?? row.issuer_id }) as OverviewRow), [section]);
  const more = useCallback(() => {
    if (data) setCompanyLimit(data.companies.items.length + data.company_page_rows);
  }, [data]);
  const list = useListColumns(`insider.overview.${tab === "companies" ? tab : tab.startsWith("cluster") ? "cluster" : "trades"}`, useOverviewColumns(tab));
  const preview = usePreview();
  const [chosen, choose] = useKeptChoice("overview");
  const row = rows.find((item) => item.key === chosen) ?? rows[0];
  const widen = values.days === "90" ? undefined : () => setters.setDays("90");
  const sizeFiltered = SIZE_FILTERS.some((name) => sizeOn(size[name]));
  const narrowed = (["role", "exclude", "minimum"] as const).some((name) => values[name] !== DEFAULTS[name])
    || (tab.startsWith("cluster") && values.excludeCluster === "true");

  return (
    <MismatchRatio.Provider value={data?.price_mismatch_ratio ?? null}>
    <TickerBatch tickers={rows.map((item) => item.ticker)}>
      <ListLayout
        head={<SectionHead actions={<Lookup focus />} time={data && <span className="inline-flex items-center gap-1.5">
          {t("ui.feed.as_of", { time: formatEt(data.as_of) })}
          {data.snapshotStale && <span data-page-updating>{t("ui.wait.updating")}</span>}
          {overview.isFetching && <LoaderCircle className="size-3 motion-safe:animate-spin" />}
        </span>} />}
        filters={<div className="space-y-2">
          <Segmented label={t("ui.overview.tabs_label")} value={tab} onValue={chooseTab}
            options={TABS.map((id) => ({ value: id, label: <>{t(`ui.overview.tab.${id}`)}
              {data && <span className="ml-1 font-normal text-muted-foreground tabular-nums">{data[id].total}</span>}</> }))} />
          <OverviewFilters filters={filters} tab={tab} sectors={data?.sectors ?? []} presets={data?.size_presets ?? null}
            end={<><InfoTip side="left">{t("ui.overview.scope_rule")}</InfoTip>{list.settings}</>} />
        </div>}
        summary={<div className="space-y-1.5">
          {!data && !overview.error && <div aria-hidden className="space-y-1.5 text-caption">
            <div className="space-y-1"><div className="text-block"><Skeleton className="h-[1lh] max-w-[60em]" /></div>
              <Skeleton className="h-[1lh]" /></div>
            <Skeleton className="h-[1lh] max-w-[40em]" /></div>}
          {data?.stats && <InsiderStats stats={data.stats} sector={data.sector} plans={values.exclude !== "true"} />}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption">
            {data && <Rule data={data} tab={tab} values={values} />}
            <IndexTrouble value={values.index as Index} />
            {data && <CurrentQuoteStatus quotes={quotes(data)} />}
            <TodayChip today={windows.today} on={withToday} onChange={setWithToday} />
            {overview.error && data && <RefreshError error={overview.error} className="text-warn" />}
          </div>
          {data && sizeFiltered && <SizeHiddenNote hidden={data.size_hidden} missing={data.size_missing}
            clear={() => SIZE_FILTERS.forEach((name) => setters.setSize(name, SIZE_OFF))} />}
        </div>}
        preview={<PreviewPane preview={preview} id={row ? `${tab}:${row.key}` : null} label={t("ui.overview.preview.label")}>
          {() => row && (isTrade(row) ? <TradeDetail id={row.id} />
            : <CompanyPreview row={row} side={tabSide(tab)} narrowed={narrowed} />)}
        </PreviewPane>}
      >
        {overview.error && !data ? <ErrorState error={overview.error} retry={() => void overview.refetch()} />
          : !data ? <ProgressState label={t("ui.view.still_loading")} action={<RetryButton retry={restart} />}>
            <TableSkeleton rows={10} columns={6} /></ProgressState>
            : <DataList label={t(`ui.overview.tab.${tab}`)} rows={rows} rowId={rowId} columns={list.columns} height="fit" serverSorted
              selected={row?.key ?? null} onSelect={choose} onOpen={preview.show} href={href} remember={`overview.${tab}`}
              onEnd={tab === "companies" && data.companies.items.length < data.companies.total ? more : undefined}
              empty={<EmptyState compact title={t(data.watchlist ? "ui.watchlist.overview_empty" : "ui.overview.empty")}
                action={widen && <Button size="control" variant="outline" onClick={widen}>{t("ui.overview.widen_period")}</Button>} />} />}
        {(priceError || windows.stalled || quotesStalled > 0) && <FloatingWaitNote text={priceError?.message ?? t("ui.window.stalled")}
          retry={() => { windows.retry(); retryQuotes(); }} />}
      </ListLayout>
    </TickerBatch>
    </MismatchRatio.Provider>
  );
}
