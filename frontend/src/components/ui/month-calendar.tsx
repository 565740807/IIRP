import { useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { formatDay } from "@/lib/format";
import { dateFormat } from "@/lib/intl";
import { locale } from "@/i18n";

const WEEKS = 6;
const DAY_MS = 86_400_000;
const iso = (time: number) => new Date(time).toISOString().slice(0, 10);

/** The Sunday on or before the month's first day, and the days of six weeks from it. */
export function monthGrid(month: string) {
  const first = Date.parse(`${month}-01T00:00:00Z`);
  const start = first - new Date(first).getUTCDay() * DAY_MS;
  return Array.from({ length: WEEKS * 7 }, (_, index) => iso(start + index * DAY_MS));
}

/** ``month`` ("YYYY-MM") moved by a number of months. */
export function shiftMonth(month: string, by: number) {
  const [year, number] = month.split("-").map(Number);
  return iso(Date.UTC(year, number - 1 + by, 1)).slice(0, 7);
}

/** The day a key moves to: the arrows by a day or a week, Page Up and Page Down by a month (its
 * last day where that is shorter), Home and End to the ends of the week; null for other keys. */
export function dayAfterKey(day: string, key: string) {
  const at = Date.parse(`${day}T00:00:00Z`);
  const weekday = new Date(at).getUTCDay();
  const days = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7, Home: -weekday, End: 6 - weekday }[key];
  if (days !== undefined) return iso(at + days * DAY_MS);
  if (key !== "PageUp" && key !== "PageDown") return null;
  const month = shiftMonth(day.slice(0, 7), key === "PageUp" ? -1 : 1);
  const last = Number(iso(Date.parse(`${shiftMonth(month, 1)}-01T00:00:00Z`) - DAY_MS).slice(8));
  return `${month}-${String(Math.min(Number(day.slice(8)), last)).padStart(2, "0")}`;
}

// A day's number and one line of what is on it, as drawn below (px).
const NUMBER = 26;
const LINE = 21;

/**
 * A month as six weeks of days, what is on each in it: as many lines as the day's box holds, then
 * how many more; where the boxes are too narrow for words, how many there are. A press or the
 * arrow keys choose a day, Page Up and Page Down another month. The days beside the month are
 * faint; choosing one goes to its month. ``busy``: another month's lines are being read.
 */
export function MonthCalendar({ month, today, chosen, onChoose, lines, more, label, busy = false, className }: {
  month: string;
  today: string;
  chosen: string;
  onChoose: (day: string) => void;
  /** What is on a day, a short line each. */
  lines: (day: string) => readonly { key: string; text: string; muted?: boolean; struck?: boolean }[];
  /** "+n", in words. */
  more: (count: number) => ReactNode;
  label: string;
  busy?: boolean;
  className?: string;
}) {
  const days = monthGrid(month);
  const grid = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(3);
  useLayoutEffect(() => {
    const element = grid.current;
    if (!element) return;
    const measure = () => {
      const height = element.querySelector<HTMLElement>("[data-calendar-day]")?.clientHeight ?? 0;
      setRoom(Math.max(1, Math.floor((height - NUMBER) / LINE)));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  // The keyboard's focus goes with the chosen day, also when its month is drawn a moment later.
  const moved = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (moved.current !== chosen) return;
    moved.current = null;
    grid.current?.querySelector<HTMLElement>(`[data-calendar-day="${chosen}"]`)?.focus({ preventScroll: true });
  }, [chosen, month]);
  const press = (event: KeyboardEvent) => {
    // Alt+Left and the like are the browser's.
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const next = dayAfterKey(chosen, event.key);
    if (!next) return;
    event.preventDefault();
    moved.current = next;
    onChoose(next);
  };
  const reach = days.includes(chosen) ? chosen : days.find((day) => day.startsWith(month))!;
  return (
    <div ref={grid} role="group" aria-label={label} aria-busy={busy} onKeyDown={press} data-slot="month-calendar"
      className={cn("@container/month grid min-h-0 flex-1 grid-cols-7 grid-rows-[auto_repeat(6,minmax(3.5rem,1fr))]",
        "gap-px overflow-hidden rounded-control border bg-border", busy && "opacity-60", className)}>
      {days.slice(0, 7).map((day) => (
        <div key={day} className="truncate bg-card px-1.5 py-1 text-caption text-muted-foreground">
          {dateFormat(locale(), { weekday: "short", timeZone: "UTC" }).format(new Date(`${day}T00:00:00Z`))}
        </div>
      ))}
      {days.map((day) => {
        const listed = lines(day);
        const shown = listed.length > room ? listed.slice(0, Math.max(1, room - 1)) : listed;
        return (
          <button key={day} type="button" data-calendar-day={day} tabIndex={day === reach ? 0 : -1}
            aria-pressed={day === chosen} aria-current={day === today ? "date" : undefined}
            aria-label={[formatDay(day), ...listed.map((line) => line.text)].join(", ")} onClick={() => onChoose(day)}
            className={cn("flex min-h-0 min-w-0 flex-col gap-px overflow-hidden bg-card p-1 text-left outline-none",
              "transition-colors duration-press hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
              !day.startsWith(month) && "text-muted-foreground", day === chosen && "bg-accent ring-2 ring-foreground ring-inset")}>
            <span className={cn("grid h-6 min-w-6 place-items-center self-start rounded-full px-1 text-table tabular-nums",
              day === today && "bg-primary font-semibold text-primary-foreground")}>{Number(day.slice(8))}</span>
            {shown.map((line) => (
              <span key={line.key} title={line.text} className={cn("hidden truncate rounded-sm bg-muted px-1 text-caption leading-5 @min-[36rem]/month:block",
                line.struck && "line-through", line.muted && "text-muted-foreground")}>{line.text}</span>
            ))}
            {listed.length > shown.length && (
              <span className="hidden truncate px-1 text-caption text-muted-foreground @min-[36rem]/month:block">
                {more(listed.length - shown.length)}</span>
            )}
            {listed.length > 0 && (
              <span className="self-start rounded-full bg-muted px-1.5 text-caption tabular-nums @min-[36rem]/month:hidden">{listed.length}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
