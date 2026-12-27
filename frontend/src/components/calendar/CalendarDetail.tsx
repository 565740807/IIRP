import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { CALENDAR_EXTENSIONS } from "@/features";
import type { CalendarPick } from "@/lib/calendarExtensions";
import { useGuestSources } from "@/lib/access";
import { formatDay } from "@/lib/format";
import { useReaches } from "@/lib/pageWidth";
import { cn } from "@/lib/utils";
import { CalendarKline, CalendarPathChart } from "@/components/calendar/CalendarCharts";
import { Answer, SideFacts, useMoreFacts } from "@/components/calendar/CalendarPreview";
import { EventFacts, Signed } from "@/components/calendar/parts";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { FactList } from "@/components/ui/fact-list";
import { LargeView } from "@/components/ui/large-view";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { Tag } from "@/components/ui/tag";
import {
  eventName, times, useCalendarEvent, type CalendarDetail, type CalendarResult, type CalendarWindow,
} from "@/lib/calendarEvents";

/** The windows and the charts of one stand side by side from this width. */
const PAIR = 900;

/** A code's statistics: every count, change, multiple and the random baseline. */
function StatsCard({ result }: { result: CalendarResult }) {
  const facts = useMoreFacts(result);
  const half = Math.ceil(facts.length / 2);
  return <div data-calendar-card={result.symbol} className="min-w-0"><Card level={3} title={result.symbol} className="h-full">
    <Answer result={result} />
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,11.5rem),1fr))] gap-x-6">
      <FactList facts={facts.slice(0, half)} /><FactList facts={facts.slice(half)} /></div>
    <SideFacts result={result} />
  </Card></div>;
}

/** Each window of one code, newest first; one with daily bars can be chosen for the charts. */
function WindowList({ result, chosen, onChoose }: {
  result: CalendarResult; chosen: string | null; onChoose: (window: CalendarWindow) => void;
}) {
  const { t } = useTranslation();
  const columns = useMemo((): ListColumn<CalendarWindow>[] => [
    { id: "window", head: t("ui.analysis.calendar.detail.col.window"), min: 56, cell: (window) => <span data-window={window.label}
      className={cn("tabular-nums", !window.bars && "text-muted-foreground")}>{window.label}
      {window.running && <Tag className="ml-1.5" tone="strong">{t("ui.analysis.calendar.running")}</Tag>}</span> },
    { id: "dates", head: t("ui.analysis.calendar.detail.col.dates"), min: 126, grow: 1.4, wrap: true, cell: (window) =>
      <span className="text-caption text-muted-foreground">{formatDay(window.start, { year: false })} – {formatDay(window.end, { year: false })}</span> },
    { id: "change", head: t("ui.analysis.calendar.detail.col.change"), min: 62, priority: 0, numeric: true, cell: (window) => <Signed value={window.change} /> },
    { id: "vol", head: t("ui.analysis.calendar.col.vol"), min: 50, priority: 2, numeric: true, cell: (window) => times(window.vol_ratio) },
  ], [t]);
  const pick = (window: CalendarWindow | undefined) => { if (window?.bars) onChoose(window); };
  return <div data-calendar-windows={result.symbol} className="flex h-[min(60dvh,36rem)] flex-col [--list-ground:var(--card)]">
    <DataList dense label={t("ui.analysis.calendar.detail.windows")} rows={result.windows} rowId={(window) => window.label} columns={columns}
      selected={chosen} onSelect={(label, how) => { if (how === "key") pick(result.windows.find((window) => window.label === label)); }}
      onOpen={pick} /></div>;
}

function DetailBody({ detail, symbol, onSymbol }: {
  detail: CalendarDetail; symbol: string; onSymbol: (symbol: string) => void;
}) {
  const { t } = useTranslation();
  const result = detail.results.find((item) => item.symbol === symbol) ?? detail.results[0];
  const [picked, setPicked] = useState<string | null>(null);
  // Every choice in the list, the same window again included, for an installed view.
  const [pick, setPick] = useState<CalendarPick | null>(null);
  const choose = ({ label }: CalendarWindow) => {
    setPicked(label);
    setPick((last) => ({ label, seq: (last?.seq ?? 0) + 1 }));
  };
  const shown = result?.windows.find((window) => window.label === picked && window.bars)
    ?? result?.windows.find((window) => window.bars);
  // An installed feature may show the windows its own way, in place of the two charts below.
  const slots = useGuestSources(CALENDAR_EXTENSIONS);
  const box = useRef<HTMLDivElement>(null);
  const pair = useReaches(box, PAIR);
  // A view of an installed feature reads what fits its room, so it is drawn once its place is known.
  const [placed, setPlaced] = useState(false);
  useLayoutEffect(() => setPlaced(true), []);
  const path = result && t("ui.analysis.calendar.detail.path", { symbol: result.symbol });
  const nothing = <p className="py-6 text-center text-caption text-muted-foreground">{t("ui.analysis.calendar.detail.no_windows")}</p>;
  return <div className="flex flex-col gap-blocks">
    <EventFacts detail={detail} />
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,20rem),1fr))] gap-blocks">
      {detail.results.map((item) => <StatsCard key={item.symbol} result={item} />)}</div>
    <div ref={box} className={cn("grid items-start gap-blocks", pair && "grid-cols-[minmax(20rem,26rem)_minmax(0,1fr)]")}>
      {result && <>
        <div className={cn("min-w-0", pair && "sticky top-0")}>
          <Card level={3} title={t("ui.analysis.calendar.detail.windows")} actions={detail.results.length > 1 && <Segmented value={result.symbol}
            label={t("ui.analysis.calendar.detail.code")} onValue={(value) => { onSymbol(value); setPicked(null); }}
            options={detail.results.map((item) => ({ value: item.symbol, label: item.symbol }))} />}>
            <WindowList result={result} chosen={shown?.label ?? null} onChoose={choose} /></Card></div>
        {slots.length ? <div data-calendar-slot className="min-w-0">
          {placed && slots.map((Slot, index) => <Slot key={index} detail={detail} symbol={result.symbol} picked={pick} />)}
        </div> : <div className="flex min-w-0 flex-col gap-blocks">
          <Card level={3} title={path} info={t("ui.analysis.calendar.detail.path_note")}>
            {result.path.length ? <CalendarPathChart result={result} title={path!} /> : nothing}</Card>
          <Card level={3} info={t("ui.analysis.calendar.detail.kline_note")} title={shown
            ? t("ui.analysis.calendar.detail.kline", { label: `${result.symbol} ${shown.label}` }) : t("ui.analysis.calendar.detail.kline_title")}>
            {shown ? <CalendarKline window={shown} /> : nothing}</Card>
        </div>}
      </>}
    </div>
  </div>;
}

/** The event in full: each code's statistics, its windows, their paths and a window's candles. */
export function CalendarLargeView({ event, tickers, symbol, onSymbol, onClose }: {
  event: string | null; tickers: string[]; symbol: string; onSymbol: (symbol: string) => void; onClose: () => void;
}) {
  // Kept while the view goes away.
  const last = useRef(event);
  if (event) last.current = event;
  const shown = last.current;
  const read = useCalendarEvent(shown, tickers);
  return <LargeView open={event !== null} onOpenChange={(open) => { if (!open) onClose(); }} title={shown ? eventName(shown) : ""}>
    <ReadState key={shown} read={read} skeleton="chart" fill>
      {(detail) => <DetailBody detail={detail} symbol={symbol} onSymbol={onSymbol} />}</ReadState>
  </LargeView>;
}
