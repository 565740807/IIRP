import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { ChartTone } from "@/lib/chartTheme";
import { known, unitFormat, type ChartUnit } from "@/lib/chartUnit";
import { columnScale, namedColumns, nameStep } from "@/lib/columnScale";
import { cn } from "@/lib/utils";

type Value = number | string | null | undefined;

export type ColumnBar = {
  key: string;
  /** Under the column: a month, a year. Columns too narrow for every name show every other one. */
  name: string;
  value: Value;
  /** The number over the column where it fits; by default the value in the bars' unit. */
  text?: string;
  /** A thin line behind the column, from the lowest to the highest observation. */
  low?: Value;
  high?: Value;
  /** A short stroke across the column: the market over the same time. */
  tick?: Value;
  /** Not finished yet: an outline instead of a filled column. */
  open?: boolean;
  /** The one the reader is asked to look at ("now"), in the color of the text. */
  current?: boolean;
  /** Everything about the column in words, on hover, focus or a tap. */
  title?: string;
};

const FILL: Record<ChartTone, string> = {
  up: "var(--up)", down: "var(--down)", ink: "var(--foreground)", muted: "var(--neutral-mark)",
  accent: "var(--chart-accent)",
};
/** A digit of the smallest text is about this share of its size. */
const DIGIT = 0.62;
const longest = (texts: readonly string[]) => Math.max(0, ...texts.map((text) => [...text]
  .reduce((sum, letter) => sum + (letter.charCodeAt(0) > 0x2e7f ? 1 / DIGIT : 1), 0)));

/**
 * Columns side by side from a common zero: signed numbers in the up and down colors, or counts
 * (``counts``) in gray. As high as its place, at least enough to read. Names and numbers show where
 * they fit; every number is in the column's own words (``title``). With ``onPick`` a column is a
 * button over its whole height. Nothing is computed from the numbers but the scale.
 */
export function ColumnBars({ rows, label, unit = "ratio", digits = 0, format, counts = false, selected, onPick, className }: {
  rows: readonly ColumnBar[];
  label: string;
  unit?: ChartUnit;
  /** Decimals of the numbers over the columns. */
  digits?: number;
  format?: (value: number) => string;
  counts?: boolean;
  selected?: string | null;
  onPick?: (key: string) => void;
  className?: string;
}) {
  const box = useRef<HTMLUListElement>(null);
  const [room, setRoom] = useState({ column: 0, font: 12 });
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => {
      const column = Math.floor(element.clientWidth / Math.max(1, rows.length));
      const font = parseFloat(getComputedStyle(element).fontSize) || 12;
      setRoom((now) => now.column === column && now.font === font ? now : { column, font });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [rows.length]);
  const say = format ?? ((value: number) => unitFormat(counts ? "count" : unit)(value, digits));
  const texts = rows.map((row) => {
    const value = known(row.value);
    return row.text ?? (value === null ? "" : say(value));
  });
  const { at, zero } = columnScale(rows.flatMap((row) =>
    [row.value, row.low, row.high, row.tick].map(known)));
  const width = (text: number) => text * room.font * DIGIT + 6;
  const numbered = room.column >= width(longest(texts));
  const named = namedColumns(rows.length, nameStep(room.column, width(longest(rows.map((row) => row.name)))),
    rows.flatMap((row, index) => row.key === selected || row.current ? [index] : []));
  return (
    <ul ref={box} aria-label={label} data-column-bars={rows.length}
      style={{ gridTemplateColumns: `repeat(${Math.max(1, rows.length)}, minmax(0, 1fr))` }}
      className={cn("grid h-full min-h-48 w-full text-caption tabular-nums", className)}>
      {rows.map((row, index) => {
        const value = known(row.value);
        const [low, high, tick] = [row.low, row.high, row.tick].map(known);
        const tone: ChartTone = row.current ? "ink" : counts || !value ? "muted" : value < 0 ? "down" : "up";
        const [top, bottom] = value === null ? [zero, zero] : [Math.min(at(value), zero), Math.max(at(value), zero)];
        const chosen = row.key === selected;
        const title = row.title ?? (texts[index] ? `${row.name}: ${texts[index]}` : row.name);
        const content = (
          <>
            <span aria-hidden className="relative my-5 block min-h-0 flex-1">
              <span className="absolute inset-x-0 h-px bg-border" style={{ top: `${zero}%` }} />
              {low !== null && high !== null && (
                <span data-range className="absolute left-1/2 w-px -translate-x-1/2 bg-neutral-mark"
                  style={{ top: `${at(high)}%`, bottom: `${100 - at(low)}%` }} />
              )}
              {value !== null && (
                <span data-bar={row.key} data-tone={tone}
                  className="absolute inset-x-[18%] mx-auto min-h-0.5 max-w-14 rounded-sm"
                  style={{ top: `${top}%`, bottom: `${100 - bottom}%`,
                    ...(row.open ? { border: `1.5px dashed ${FILL[tone]}` } : { backgroundColor: FILL[tone] }) }} />
              )}
              {tick !== null && (
                <span data-tick className="absolute inset-x-[10%] mx-auto h-0.5 max-w-16 -translate-y-1/2 rounded bg-foreground"
                  style={{ top: `${at(tick)}%` }} />
              )}
              {numbered && value !== null && (
                <span className="absolute inset-x-0 text-center leading-4 whitespace-nowrap"
                  style={value < 0 ? { top: `calc(${at(Math.min(value, low ?? value, tick ?? value))}% + 3px)` }
                    : { bottom: `calc(${100 - at(Math.max(value, high ?? value, tick ?? value))}% + 3px)` }}>
                  {texts[index]}
                </span>
              )}
            </span>
            <span aria-hidden className={cn("block h-5 text-center leading-5 whitespace-nowrap",
              chosen || row.current ? "font-semibold text-foreground" : "text-muted-foreground")}>
              {named.has(index) && <span className="-mx-8 inline-block">{row.name}</span>}
            </span>
          </>
        );
        const look = cn("flex size-full min-w-0 flex-col rounded-control", chosen && "bg-accent");
        return (
          <li key={row.key} data-column={row.key} className="min-w-0">
            {onPick ? (
              <button type="button" onClick={() => onPick(row.key)} aria-pressed={chosen} aria-label={title} title={title}
                data-layout-ok={room.column > 0 && room.column < 40 ? "many columns share a narrow width, each its full height to tap" : undefined}
                className={cn(look, "transition-colors duration-press hover:bg-accent focus-visible:outline-2",
                  "focus-visible:-outline-offset-2 focus-visible:outline-ring")}>
                {content}
              </button>
            ) : (
              <span className={look} title={title}>
                <span className="sr-only">{title}</span>
                {content}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** What the marks of the columns stand for, under or beside the title. */
export function ColumnKey({ items }: { items: readonly { mark: "range" | "tick" | "open"; label: ReactNode }[] }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-foreground">
      {items.map(({ mark, label }) => (
        <span key={mark} data-column-key={mark} className="inline-flex items-center gap-1.5">
          <span aria-hidden className={cn("shrink-0", {
            range: "h-3 w-px bg-neutral-mark",
            tick: "h-0.5 w-3 rounded bg-foreground",
            open: "size-2.5 rounded-xs border border-dashed border-muted-foreground",
          }[mark])} />
          {label}
        </span>
      ))}
    </span>
  );
}
