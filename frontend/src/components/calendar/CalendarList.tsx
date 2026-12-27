import { useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";
import {
  comingFirst, eventName, eventWindow, groupName, groupNote, ranked, sortValue, times,
  type CalendarEventRow, type CalendarOverview, type Sort,
} from "@/lib/calendarEvents";
import { useReaches } from "@/lib/pageWidth";
import { DataList, type ListColumn, type ListGroups } from "@/components/ui/data-list";
import { NextWindow, Signed, SmallSample } from "@/components/calendar/parts";

const keyOf = (event: CalendarEventRow) => event.key;
const cellOf = (event: CalendarEventRow, code: string) => event.cells.find((cell) => cell.symbol === code);
/** From this width the next window has a column of its own beside so many codes. */
const roomFor = (codes: number) => 380 + 110 * codes;

const groups: ListGroups<CalendarEventRow> = {
  of: (event) => event.group,
  head: (key) => <div data-calendar-group={key} className="flex flex-wrap items-baseline gap-x-2">
    <h2 className="text-table font-semibold">{groupName(key)}</h2>
    {groupNote(key) && <span className="text-caption text-muted-foreground">{groupNote(key)}</span>}
  </div>,
};

/** The events in the page's order: a list of all by what begins next, or ranked within each group. */
export function orderEvents(overview: CalendarOverview, sort: Sort, by: string) {
  return sort === "next" ? comingFirst(overview.groups.flatMap((group) => group.events))
    : overview.groups.flatMap((group) => ranked(group.events, sort, by));
}

/** A code's median change with how often the window rose below it. */
function Outcome({ event, code, rank }: { event: CalendarEventRow; code: string; rank?: number | null }) {
  const stats = cellOf(event, code)?.stats;
  if (!stats) return <span data-sort-value={rank === undefined ? undefined : ""} className="text-muted-foreground">—</span>;
  return <span data-calendar-code={code} data-sort-value={rank === undefined ? undefined : rank ?? ""} className="grid justify-items-end">
    <Signed value={stats.median} />
    <span className="text-caption text-muted-foreground">{stats.up}/{stats.n}</span>
    {stats.small_sample && <SmallSample />}
  </span>;
}

/** The columns: the event, its next window, the ranked code's figures, then each other code. */
export function useCalendarColumns({ codes, by, sort, cutoff, wide }: {
  /** The codes with prices, the ranked one first. */
  codes: readonly string[]; by: string; sort: Sort; cutoff: string | undefined; wide: boolean;
}) {
  const { t } = useTranslation();
  const list = codes.join(",");
  return useMemo((): ListColumn<CalendarEventRow>[] => {
    const next = (event: CalendarEventRow) => <NextWindow next={event.next} cutoff={cutoff} change={cellOf(event, by)?.running?.change} />;
    const code = (symbol: string): ListColumn<CalendarEventRow> => ({
      id: `code:${symbol}`, label: symbol, min: 72, grow: 0.6, priority: 0, numeric: true, wrap: true,
      head: <span className="grid justify-items-end leading-tight">
        <span className="font-semibold text-foreground">{symbol}</span>
        <span className="whitespace-nowrap">{t("ui.analysis.calendar.col.median_up")}</span></span>,
      cell: (event) => <Outcome event={event} code={symbol} rank={symbol === by ? sortValue(cellOf(event, by)?.stats, sort) : undefined} />,
    });
    const multiple = (id: "vol" | "amplitude", priority: number): ListColumn<CalendarEventRow> => ({
      id, head: t(`ui.analysis.calendar.col.${id}`), min: 60, grow: 0.5, priority, numeric: true, info: t(`ui.analysis.calendar.method.${id}`),
      cell: (event) => times(cellOf(event, by)?.stats?.[`${id}_ratio`]),
    });
    return [
      { id: "event", head: t("ui.analysis.calendar.col.event"), min: 130, grow: 2, wrap: true,
        cell: (event) => <span data-calendar-event={event.key} data-of={event.group} className="block leading-snug">
          <span className="font-medium">{eventName(event.key)}</span>
          <span className="block text-caption text-muted-foreground">{eventWindow(event.key)}</span>
          {!wide && <span className="block text-caption" data-calendar-next>{next(event)}</span>}
        </span> },
      ...(wide ? [{ id: "next", head: t("ui.analysis.calendar.col.next"), min: 120, priority: 0, wrap: true,
        cell: (event: CalendarEventRow) => <span data-calendar-next>{next(event)}</span> }] : []),
      ...list.split(",").filter(Boolean).flatMap((symbol) => symbol !== by ? [code(symbol)] : [code(symbol),
        { id: "worst", head: t("ui.analysis.calendar.detail.worst"), min: 64, grow: 0.5, priority: 2, numeric: true,
          cell: (event: CalendarEventRow) => <Signed value={cellOf(event, by)?.stats?.worst.change} /> },
        multiple("amplitude", 3), multiple("vol", 2)]),
    ];
  }, [list, by, sort, cutoff, wide, t]);
}

/** Whether the list has room for the next window's column, and where to measure it. */
export function useCalendarRoom(codes: number) {
  const box = useRef<HTMLDivElement>(null);
  return { box, wide: useReaches(box, roomFor(codes)) };
}

/** Every event of the calendar, one row each, the chosen one beside it. */
export function CalendarList({ rows, sort, columns, selected, onSelect, onOpen }: {
  rows: readonly CalendarEventRow[]; sort: Sort; columns: readonly ListColumn<CalendarEventRow>[];
  selected: string | null; onSelect: (key: string) => void; onOpen: (event: CalendarEventRow, how: "click" | "enter") => void;
}) {
  const { t } = useTranslation();
  return <DataList height="fit" label={t("ui.nav.tab.calendar")} rows={rows} rowId={keyOf} columns={columns}
    groups={sort === "next" ? undefined : groups} selected={selected} onSelect={onSelect} onOpen={onOpen} />;
}
