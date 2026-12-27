import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useEntityChart } from "@/lib/entityChart";
import { EntitySlot } from "@/lib/entityExtensions";
import { directionClass, formatMoney } from "@/lib/format";
import { readableCase, rolesText } from "@/lib/insider";
import { DEFAULT_RANGE, sameRange, type Range } from "@/lib/insiderPrefs";
import { NControl } from "@/components/insider/NControl";
import { RangeControl } from "@/components/insider/RangeControl";
import { WindowWaitNote } from "@/components/prices/PriceWaitNote";
import { SignedBars, StackedBar } from "@/components/ui/bars";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Headline } from "./Headline";
import type { EntityHistoryRead } from "./useEntityHistory";

const DAY_MS = 86_400_000;
/** The people listed before "All N people". */
const PEOPLE = 6;

/** While a range other than the chart's spans is listed, the chart offers its stretch: from some
 * sessions before its first trade, so that the days before that trade can be seen. */
function useTradesSpan({ rows, shownRange, n }: EntityHistoryRead, ticker: string | null) {
  const chart = useEntityChart();
  const first = useMemo(() => rows.reduce<string | null>((least, { ticker: own, transaction_date: day }) =>
    own === ticker && day && (!least || day < least) ? day : least, null), [rows, ticker]);
  useEffect(() => {
    chart.setTrades(first && !sameRange(shownRange, DEFAULT_RANGE) ? { range: shownRange,
      start: new Date(Date.parse(`${first}T00:00:00Z`) - (n * 2 + 14) * DAY_MS).toISOString().slice(0, 10) } : null);
  }, [chart, first, shownRange, n]);
  useEffect(() => () => chart.setTrades(null), [chart]);
}

/** Who traded, by the server's sums; choosing one keeps only their trades on the page. */
function People({ people, person, onPerson }: {
  people: NonNullable<EntityHistoryRead["data"]>["people"];
  person: string | null;
  onPerson: (id: string | null) => void;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const rows = useMemo(() => people.map((one) => ({
    key: one.id, value: one.net,
    name: <>{readableCase(one.name)}{one.roles.length > 0
      && <span className="text-caption text-muted-foreground"> {rolesText(one)}</span>}</>,
    text: formatMoney(one.net, { signed: true, trimZeros: true, currency: one.currency }),
  })), [people]);
  // The one chosen stays in the list.
  const shown = all ? rows : rows.filter((row, index) => index < PEOPLE || row.key === person);
  return (
    <Card plain id="insider-people" title={t("ui.entity.insider.people")} info={t("ui.entity.insider.people_info")}>
      <SignedBars label={t("ui.entity.insider.people")} rows={shown} selected={person}
        onPick={(id) => onPerson(id === person ? null : id)} />
      {rows.length > PEOPLE && (
        <Button variant="ghost" className="mt-1 self-start text-muted-foreground" aria-expanded={all}
          onClick={() => setAll(!all)}>
          {all ? t("ui.entity.insider.people_less") : t("ui.entity.insider.people_all", { count: rows.length })}
        </Button>
      )}
    </Card>
  );
}

/**
 * A stock's insiders, a topic beside its chart: the range of the trades, what they add up to, who
 * made them, the sessions around each trade whose prices the table shows, and the features' own
 * blocks. The trades themselves are in the table under the chart (TradesBlock).
 */
export function InsiderTopic({ read, ticker, range, setRange, person, onPerson, onShown }: {
  read: EntityHistoryRead;
  ticker: string | null;
  range: Range;
  setRange: (range: Range | null) => void;
  person: string | null;
  onPerson: (id: string | null) => void;
  /** The topic is open, or no longer: the page lists its trades and draws them alike. */
  onShown: (shown: boolean) => void;
}) {
  const { t } = useTranslation();
  const { data, history, windows, shownRange } = read;
  useTradesSpan(read, ticker);
  useLayoutEffect(() => {
    onShown(true);
    return () => onShown(false);
  }, [onShown]);
  const amount = (which: "buy" | "sell") => data?.headline.find((item) => item.side === which)?.known_amount ?? null;
  return <>
    <RangeControl range={range} onChange={setRange} />
    {data ? <Headline data={data} kind="company" range={shownRange} className="mt-3 text-table" />
      : !history.error && <div className="mt-3 grid gap-2"><Skeleton className="h-4 w-full" /><Skeleton className="h-4 w-2/3" />
        <Skeleton className="mt-block-y h-24 w-full" /><Skeleton className="h-24 w-full" /></div>}
    <div className="mt-block-y border-t py-block-y">
    {!!data?.people.length && <>
      <Card plain id="insider-net" title={t("ui.entity.insider.net")} info={t("ui.entity.insider.net_info")}>
        <p data-insider-net className={`text-figure font-semibold tabular-nums ${directionClass(data.net)}`}>
          {formatMoney(data.net, { signed: true, trimZeros: true, currency: data.net_currency })}</p>
        <StackedBar className="mt-2" label={t("ui.entity.overview.balance")} parts={[
          { key: "buy", name: t("ui.entity.overview.buy"), value: amount("buy"), tone: "up" },
          { key: "sell", name: t("ui.entity.overview.sell"), value: amount("sell"), tone: "down" },
        ]} />
      </Card>
      <People people={data.people} person={person} onPerson={onPerson} />
    </>}
    <Card plain id="insider-windows" title={t("ui.entity.insider.windows")}>
      {/* The notice stands beside the control, so it moves nothing. */}
      <div className="flex flex-wrap items-center gap-2"><NControl today={windows.today} />
        <div className="min-w-0 flex-1 basis-24 empty:hidden"><WindowWaitNote windows={windows} compact /></div></div>
    </Card>
    <EntitySlot name="sections" />
    </div>
  </>;
}
