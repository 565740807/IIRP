import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useSectorEvents, eventHref } from "@/components/sectors/SectorEvents";
import { times, useCalendarEvent, type CalendarResult } from "@/lib/calendarEvents";
import { pct } from "@/lib/analysis";
import { formatRatio } from "@/lib/format";
import { rotationName } from "@/lib/rotation";
import { SignedBars } from "@/components/ui/bars";
import { Card } from "@/components/ui/card";
import { ColumnBars } from "@/components/ui/column-bars";
import { FactList } from "@/components/ui/fact-list";
import { Figure } from "@/components/ui/figure";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { EventFacts, Signed, SmallSample } from "@/components/calendar/parts";

const LAST = 12;

/** One code's median and how often it rose, against the share of any windows as long. */
export function Answer({ result: { stats, symbol } }: { result: CalendarResult }) {
  const { t } = useTranslation();
  if (!stats) return <p className="text-muted-foreground">{t("ui.analysis.calendar.detail.no_windows")}</p>;
  return <>
    <div className="flex flex-wrap items-start gap-x-6 gap-y-2" data-calendar-answer={symbol}>
      <Figure id="median" label={t("ui.analysis.calendar.col.median")} value={pct(stats.median, 2)} tone={stats.median} />
      <Figure id="up" label={t("ui.analysis.calendar.col.up")} value={`${stats.up}/${stats.n}`} detail={formatRatio(stats.up_ratio, 0)} />
      {stats.baseline && <Figure id="random" label={t("ui.analysis.calendar.detail.random_up")} value={formatRatio(stats.baseline.up_ratio, 0)} />}
    </div>
    <p className="text-caption text-muted-foreground">
      {t("ui.analysis.calendar.detail.years_range", { first: stats.first_year, last: stats.last_year, n: stats.n })}
      {stats.small_sample && <> <SmallSample /></>}</p>
  </>;
}

/** The figures of one code that the preview does not already show large. */
export function useMoreFacts(result: CalendarResult) {
  const { t } = useTranslation();
  const { stats } = result;
  const say = (key: string) => t(`ui.analysis.calendar.${key}`);
  const running = result.windows.find((window) => window.running);
  if (!stats) return [];
  const { baseline } = stats;
  const facts: [string, ReactNode][] = [
    ["detail.wilson", `${formatRatio(stats.up_low, 0)}–${formatRatio(stats.up_high, 0)}`],
    ["detail.quartiles", <><Signed value={stats.q25} /> … <Signed value={stats.q75} /></>],
    ["detail.random_median", <Signed value={baseline?.median} />],
    ["detail.mean", <Signed value={stats.mean} />],
    ["detail.mean_abs", formatRatio(stats.mean_abs, 2)],
    ["detail.random_abs", baseline ? formatRatio(baseline.mean_abs, 2) : null],
    ["sort.vol", times(stats.vol_ratio)],
    ["sort.amplitude", times(stats.amplitude_ratio)],
    ["detail.length", baseline?.length ?? null],
    ["detail.best", <>{stats.best.label} <Signed value={stats.best.change} /></>],
    ["detail.worst", <>{stats.worst.label} <Signed value={stats.worst.change} /></>],
  ];
  if (running) facts.push(["running", <>{running.label} <Signed value={running.change} /> · {running.sessions}/{running.length}</>]);
  return facts.map(([key, value]) => ({ key, label: say(key), value }));
}

/** The sessions around a holiday, and what January's change says of the rest of its year. */
export function SideFacts({ result }: { result: CalendarResult }) {
  const { t } = useTranslation();
  const { single_days: days, barometer } = result;
  const row = (key: string, label: string, up: number, n: number, median: number | null | undefined) =>
    ({ key, label, value: <>{up}/{n} · <Signed value={median} /></> });
  return <>
    {days && <div data-calendar-single-days><FactList facts={(["before", "after"] as const).map((side) =>
      row(side, t(`ui.analysis.calendar.detail.single_${side}`), days[side].up, days[side].n, days[side].median))} /></div>}
    {barometer && <div data-calendar-barometer>
      <p className="text-caption text-muted-foreground">{t("ui.analysis.calendar.detail.barometer")}</p>
      <FactList facts={(["up", "down"] as const).map((side) => row(side, t(`ui.analysis.calendar.detail.barometer_${side}`),
        barometer[side].rest_up, barometer[side].n, barometer[side].rest_median))} /></div>}
  </>;
}

/** Each sector fund's median excess over SPY in the event; a row opens the event for that fund. */
function Sectors({ event }: { event: string }) {
  const { t } = useTranslation();
  const read = useSectorEvents();
  const known = read.data?.groups.flatMap((group) => group.events).find((item) => item.key === event);
  if (read.data && !known) return null;
  return <Card plain title={t("ui.analysis.calendar.preview.sectors")} note={t("ui.analysis.calendar.preview.sectors_note")}>
    <ReadState read={read} skeleton="list">{({ items }) => <SignedBars dense label={t("ui.analysis.calendar.preview.sectors")}
      format={(value) => pct(value, 2)} rows={items.flatMap((item, place) => {
        const cell = known?.cells[place];
        return cell ? [{ key: item.id, name: rotationName("sector", item.id), value: cell.median, to: eventHref(item.etf, event),
          note: `${cell.beat}/${cell.n}` }] : [];
      })} />}</ReadState>
  </Card>;
}

/** The chosen event: one code's result, its last windows and figures, and the sectors. */
export function CalendarPreview({ event, tickers, symbol, onSymbol }: {
  event: string; tickers: string[]; symbol: string; onSymbol: (symbol: string) => void;
}) {
  const { t } = useTranslation();
  const read = useCalendarEvent(event, tickers);
  return <div className="flex flex-col gap-3" data-calendar-preview={event}>
    <ReadState read={read} skeleton="chart">{(detail) => {
      const result = detail.results.find((item) => item.symbol === symbol) ?? detail.results[0];
      return <>
        <EventFacts detail={detail} />
        {detail.results.length > 1 && result && <Segmented label={t("ui.analysis.calendar.detail.code")} value={result.symbol} onValue={onSymbol} className="self-start"
          options={detail.results.map((item) => ({ value: item.symbol, label: item.symbol }))} />}
        {result && <Result result={result} />}
      </>;
    }}</ReadState>
    <Sectors event={event} />
  </div>;
}

function Result({ result }: { result: CalendarResult }) {
  const { t } = useTranslation();
  const { stats, symbol } = result;
  const facts = useMoreFacts(result);
  if (!stats) return <Answer result={result} />;
  const last = result.windows.slice(0, LAST).reverse();
  const title = t("ui.analysis.calendar.preview.last", { symbol, n: last.length });
  return <>
    <Answer result={result} />
    <Card plain title={title}><div className="flex h-48 flex-col"><ColumnBars label={title} digits={1} rows={last.map((window) => ({
      key: window.label, name: window.label, value: window.change, open: window.running, current: window.running,
      title: `${window.label}: ${pct(window.change, 2)}${window.running ? ` · ${t("ui.analysis.calendar.running")}` : ""}`,
    }))} /></div></Card>
    <FactList facts={facts} />
    <SideFacts result={result} />
  </>;
}
