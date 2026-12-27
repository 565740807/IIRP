import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { client, staleSnapshotInterval, unwrapSnapshot, type Schemas } from "@/lib/api-client";
import {
  INDICES, SECTOR_FORM, sectorChoice, useOverviewChoice, useStockQuotes, type IndexFilter as Index,
} from "@/lib/insiderOverview";
import { keepAcross } from "@/lib/keepRead";
import { followUpInterval, SLOW_PRICE_POLL_MS, usePriceWait } from "@/lib/priceWait";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { WATCH_DEPENDENT } from "@/lib/watchlist";
import { SIZE_FILTERS, SIZE_OFF, SIZE_VALUE, sizeOn, type SizeFilter } from "@/components/size/SizeFilters";
import { useWatchFilter } from "@/components/watchlist/WatchFilter";

export type Overview = Schemas["InsiderOverview"];
export const TABS = ["cluster_buys", "cluster_sales", "large_buys", "large_sales", "executive_buys", "holding_increases", "companies"] as const;
export type Tab = (typeof TABS)[number];
export const ROLES = ["all", "executive", "director", "ten_percent"] as const;
// "today": the trades filed today (US Eastern), whatever their trade day; the rest are trade days.
export const PERIODS = ["today", "7", "30", "90"] as const;
export const COMPANY_SORTS = ["net_buy", "net_sell", "buy", "sell", "people"] as const;
// While quotes asked for are still missing, re-read soon so rankings settle.
const QUOTE_FOLLOW_UP_MS = 3000;

export const DEFAULTS = {
  index: "all", days: "30", role: "all", minimum: "0", exclude: "false", clusterDays: "7",
  clusterPeople: "2", excludeCluster: "true", companySort: "net_buy", sector: "all",
  watchlist: "false",
};
// Each size filter's link name; every one is off by default.
const SIZE_PARAMS: Record<SizeFilter, string> = {
  market_cap: "min_market_cap", price: "min_price", dollar_volume: "min_dollar_volume",
};
const BOOLEAN = ["true", "false"];

/** The filters of the overview, each kept in the link and remembered in this browser. */
export function useFilters() {
  const [index, setIndex] = useOverviewChoice("index", INDICES, DEFAULTS.index);
  const [days, setDays] = useOverviewChoice("days", PERIODS, DEFAULTS.days);
  const [role, setRole] = useOverviewChoice("role", ROLES, DEFAULTS.role);
  const [minimum, setMinimum] = useOverviewChoice("min_amount", null, DEFAULTS.minimum);
  const [exclude, setExclude] = useOverviewChoice("exclude_plans", BOOLEAN, DEFAULTS.exclude);
  const [clusterDays, setClusterDays] = useOverviewChoice(
    "cluster_days", ["7", "14", "30"], DEFAULTS.clusterDays);
  const [clusterPeople, setClusterPeople] = useOverviewChoice(
    "cluster_people", ["2", "3"], DEFAULTS.clusterPeople);
  const [excludeCluster, setExcludeCluster] = useOverviewChoice(
    "exclude_cluster_plans", BOOLEAN, DEFAULTS.excludeCluster);
  const [companySort, setCompanySort] = useOverviewChoice(
    "company_sort", COMPANY_SORTS, DEFAULTS.companySort);
  const [sector, setSector] = useOverviewChoice("sector", SECTOR_FORM, DEFAULTS.sector);
  const [watchlist, setWatchlist] = useOverviewChoice("watchlist", BOOLEAN, DEFAULTS.watchlist);
  const [marketCap, setMarketCap] = useOverviewChoice(SIZE_PARAMS.market_cap, SIZE_VALUE, SIZE_OFF);
  const [price, setPrice] = useOverviewChoice(SIZE_PARAMS.price, SIZE_VALUE, SIZE_OFF);
  const [dollarVolume, setDollarVolume] = useOverviewChoice(
    SIZE_PARAMS.dollar_volume, SIZE_VALUE, SIZE_OFF);
  const size = { market_cap: marketCap, price, dollar_volume: dollarVolume };
  const sizeSetters = { market_cap: setMarketCap, price: setPrice, dollar_volume: setDollarVolume };
  const setSize = (name: SizeFilter, value: string) => sizeSetters[name](value);
  const values = { index, days, role, minimum, exclude, clusterDays, clusterPeople, excludeCluster, companySort, sector, watchlist };
  const setters = {
    setIndex, setDays, setRole, setMinimum, setExclude,
    setClusterDays, setClusterPeople, setExcludeCluster, setCompanySort, setSector, setWatchlist,
    setSize,
  };
  // "Watchlist only" applies while the watchlist has codes; an empty one leaves every company.
  const watch = useWatchFilter(watchlist === "true").active;
  const query = {
    index: index as Index,
    days: days === "today" ? "today" as const : Number(days) as 7 | 30 | 90,
    role: role as (typeof ROLES)[number],
    min_amount: Number(minimum),
    exclude_plans: exclude === "true",
    cluster_days: Number(clusterDays) as 7 | 14 | 30,
    cluster_people: Number(clusterPeople) as 2 | 3,
    exclude_cluster_plans: excludeCluster === "true",
    company_sort: companySort as Overview["company_sort"],
    sector,
    watchlist: watch,
    min_market_cap: Number(marketCap),
    min_price: Number(price),
    min_dollar_volume: Number(dollarVolume),
  };
  return { values, size, setters, query };
}

export type Filters = ReturnType<typeof useFilters>;

/**
 * The overview re-reads at the SEC polling pace. While quotes it asked for are
 * still missing it re-reads quickly until progress stalls, then every 30 seconds
 * with a notice and a retry. Quote requests retain their configured cadence.
 */
export function useOverview(query: Filters["query"], companyLimit: number | undefined) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  // Read by the interval below, which the query may evaluate before this render's wait exists.
  const stalled = useRef(false);
  const params = { ...query, ...(companyLimit ? { company_limit: companyLimit } : {}) };
  // A watchlist-only overview is read again whenever the watchlist changes.
  const queryKey = ["insider-overview", params, ...(query.watchlist ? [WATCH_DEPENDENT] : [])];
  const result = useQuery({
    queryKey,
    queryFn: ({ signal }) => unwrapSnapshot(client.GET("/api/v1/insider/overview",
      { params: { query: params }, signal })),
    enabled: visible,
    placeholderData: keepAcross(queryKey, 1, 2),
    refetchInterval: (state) => {
      if (!visible) return false;
      const stale = staleSnapshotInterval(state.state.data);
      if (stale) return stale;
      const waiting = (state.state.data?.quotes_pending ?? 0) > 0;
      const usual = intervals.overview_poll_seconds * 1000;
      return followUpInterval(
        waiting, stalled.current, QUOTE_FOLLOW_UP_MS, waiting ? SLOW_PRICE_POLL_MS : usual,
      );
    },
  });
  const quotes = useStockQuotes(result.data?.quote_symbols ?? []);
  const pending = result.data?.quotes_pending ?? 0;
  const symbols = result.data?.quote_symbols ?? [];
  const scope = `${JSON.stringify(params)}|${[...symbols].sort().join(",")}`;
  const wait = usePriceWait(
    visible && !result.isPlaceholderData && !result.data?.snapshotStale && pending > 0,
    scope, symbols.length - pending,
  );
  stalled.current = wait.stalled || quotes.error != null;
  const retry = () => {
    wait.retry();
    quotes.retry();
  };
  return {
    query: result, quoteError: quotes.error, quotesStalled: wait.stalled ? pending : 0, retry,
  };
}

/** Once the server has named its sectors, a remembered or linked unknown one falls back to all. */
export function useKnownSector({ values, setters }: Filters, sectors: readonly string[] | null) {
  useEffect(() => {
    if (sectors && sectorChoice(values.sector, sectors) !== values.sector) setters.setSector("all");
  }, [sectors, values.sector, setters]);
}

/** Whether a filter behind "More" differs from its default. */
const SECONDARY = ["minimum", "exclude", "clusterPeople", "clusterDays", "excludeCluster"] as const;
export const changedSecondary = ({ values, size }: Filters) =>
  SECONDARY.filter((name) => values[name] !== DEFAULTS[name]).length
    + SIZE_FILTERS.filter((name) => sizeOn(size[name])).length;

export function periodName(t: TFunction, value: string | number) {
  return value === "today" ? t("ui.overview.today") : t("ui.overview.days", { count: Number(value) });
}

export function sectorName(t: (key: string) => string, value: string) {
  return value === "all" || value === "unclassified"
    ? t(`ui.overview.sector.${value}`) : t(`ui.sectors.name.${value}`);
}

/** Every sector the server offers, then companies without a saved sector. */
export function sectorOptions(t: (key: string) => string, value: string, sectors: readonly string[]) {
  const known = value !== "all" && value !== "unclassified" ? [value] : [];
  return ["all", ...new Set([...sectors, ...known]), "unclassified"]
    .map((item) => ({ value: item, label: sectorName(t, item) }));
}
