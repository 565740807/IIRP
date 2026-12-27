import { useQuery } from "@tanstack/react-query";
import i18n from "@/i18n";
import { keepAcross } from "@/lib/keepRead";
import { parseTickers, SAVED_CONDITIONS } from "@/lib/analysis";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatDay, formatFixed, formatRatio } from "@/lib/format";

/**
 * Calendar event windows (holidays, seasons, options expirations) computed by the backend from
 * the long-term daily store. Every number comes from the server; this file only reads, picks
 * the value a column shows and labels it.
 */
export type CalendarOverview = Schemas["CalendarOverview"];
export type CalendarEventRow = Schemas["CalendarEventRow"];
export type CalendarStats = Schemas["CalendarStats"];
export type CalendarCell = Schemas["CalendarCell"];
export type CalendarDetail = Schemas["CalendarEventDetail"];
export type CalendarResult = Schemas["CalendarResult"];
export type CalendarWindow = Schemas["CalendarWindow"];
export type CalendarNext = Schemas["CalendarNext"];

export const DEFAULT_TICKERS = ["SPY", "QQQ", "^GSPC"];
/** What begins next comes first, as one list; the others rank each group by one code's figure. */
export const SORTS = ["next", "vol", "amplitude", "up", "median"] as const;
export type Sort = (typeof SORTS)[number];

/** The codes of a link (``?tickers=``), else the defaults; the server checks them. */
export function tickersOf(value: string | null) {
  const found = parseTickers(value ?? "");
  return found.length ? found : DEFAULT_TICKERS;
}

export function sortOf(value: string | null, otherwise: Sort = "next"): Sort {
  return (SORTS as readonly string[]).includes(value ?? "") ? value as Sort : otherwise;
}

export function useCalendarOverview(tickers: string[]) {
  const symbols = tickers.join(",");
  const queryKey = ["calendar-events", symbols];
  return useQuery({
    queryKey,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/calendar-events", {
      params: { query: { symbols } }, signal })),
    placeholderData: keepAcross(queryKey, 1),
    staleTime: 5 * 60 * 1000,
  });
}

export function useCalendarEvent(key: string | null, tickers: string[]) {
  const symbols = tickers.join(",");
  return useQuery({
    queryKey: ["calendar-event", key, symbols],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/calendar-events/{key}", {
      params: { path: { key: key! }, query: { symbols } }, signal })),
    enabled: key != null,
    staleTime: 5 * 60 * 1000,
  });
}

/** The value an event is ranked by for one code; null when the code has no figure. */
export function sortValue(stats: CalendarStats | null | undefined, sort: Sort) {
  if (!stats || sort === "next") return null;
  if (sort === "vol") return stats.vol_ratio ?? null;
  if (sort === "amplitude") return stats.amplitude_ratio ?? null;
  return sort === "up" ? stats.up_ratio : stats.median;
}

/** The events of a group, ranked by the chosen value of one code, largest first; events
 * without a value keep their configured order after the others. */
export function ranked(events: CalendarEventRow[], sort: Sort, symbol: string) {
  const value = (event: CalendarEventRow) =>
    sortValue(event.cells.find((cell) => cell.symbol === symbol)?.stats, sort);
  return events.map((event, index) => ({ event, index, value: value(event) }))
    .sort((a, b) => a.value == null || b.value == null
      ? (a.value == null ? 1 : 0) - (b.value == null ? 1 : 0) || a.index - b.index
      : b.value - a.value || a.index - b.index)
    .map((item) => item.event);
}

/** The windows running now, then by their first day; events without a next window come last. */
export function comingFirst(events: CalendarEventRow[]) {
  const place = (event: CalendarEventRow) => !event.next ? "9" : event.next.running ? "0" : `1${event.next.start}`;
  return events.map((event, index) => ({ event, index, place: place(event) }))
    .sort((a, b) => a.place.localeCompare(b.place) || a.index - b.index).map(({ event }) => event);
}

export const eventName = (key: string) => i18n.t(`ui.analysis.calendar.event.${key}`);
export const eventWindow = (key: string) => i18n.t(`ui.analysis.calendar.window.${key}`);
export const groupName = (key: string) => i18n.t(`ui.analysis.calendar.group.${key}`);
/** The rule every window of a group shares, for the groups that have one. */
export const groupNote = (key: string) =>
  i18n.exists(`ui.analysis.calendar.group_note.${key}`) ? i18n.t(`ui.analysis.calendar.group_note.${key}`) : null;

/** A ratio such as 1.14 as "1.14×". */
export function times(value: number | null | undefined) {
  return value == null ? "–" : `${formatFixed(value, 2)}×`;
}

/** "57/76" and the share as a whole percent. */
export function upShare(stats: Pick<CalendarStats, "up" | "n" | "up_ratio">) {
  return `${stats.up}/${stats.n} · ${formatRatio(stats.up_ratio, 0)}`;
}

/** Whether a window begins more than a year after the data's last day (``cutoff``); both dates
 * come from the server. */
export function beyondAYear(start: string, cutoff: string | null | undefined) {
  if (!cutoff) return false;
  const [year, month, day] = cutoff.slice(0, 10).split("-");
  return start.slice(0, 10) > `${Number(year) + 1}-${month}-${day}`;
}

/** A window's first and last day, each kept on one line: month and day, with the year on both ends when it begins more
 * than a year after ``cutoff``, so a window years away does not read as this year's. */
export function windowEnds(window: Pick<CalendarNext, "start" | "end">, cutoff: string | null | undefined) {
  const year = beyondAYear(window.start, cutoff);
  return [formatDay(window.start, { year }), formatDay(window.end, { year })] as const;
}

/** The codes, ranking and ranked code the reader last chose on this page; ``by`` null is the
 * first code with prices. */
export type CalendarConditions = { tickers: string[]; sort: Sort; by: string | null };
const SAVED = `${SAVED_CONDITIONS}.calendar`;

/** The conditions last chosen here in this browser, or null before the first choice. */
export function savedCalendarConditions(): CalendarConditions | null {
  try {
    const value = JSON.parse(localStorage.getItem(SAVED) ?? "null");
    if (!value || !Array.isArray(value.tickers) || !value.tickers.every((item: unknown) => typeof item === "string")
      || !value.tickers.length) return null;
    return { tickers: value.tickers, sort: sortOf(value.sort, "vol"), by: typeof value.by === "string" ? value.by : null };
  } catch {
    return null;
  }
}

export function saveCalendarConditions(values: CalendarConditions) {
  try {
    localStorage.setItem(SAVED, JSON.stringify(values));
  } catch {
    /* Optional convenience. */
  }
}

/** Whether saved conditions would show something other than the page shows now. */
export function differsFrom(saved: CalendarConditions, shown: { tickers: string[]; sort: Sort; by: string }) {
  return saved.tickers.join(",") !== shown.tickers.join(",") || saved.sort !== shown.sort
    || (saved.by ?? saved.tickers[0]) !== shown.by;
}
