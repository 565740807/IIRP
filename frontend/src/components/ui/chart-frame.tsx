import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { InfoTip } from "@/components/ui/info";
import { usePalette } from "@/lib/colors";
import { cn } from "@/lib/utils";

/** How a series is drawn, repeated as its legend swatch. */
export type LegendMark =
  | "line" | "dash" | "dot" | "band" | "box" | "up" | "down" | "point" | "diamond" | "hollow"
  | "tick";

export type LegendItem = {
  key: string;
  label: string;
  /** The swatch; an item without one is a note such as "* in progress". */
  mark?: LegendMark;
  /** The series color; the up and down marks use the palette. */
  color?: string;
  /** The item can be clicked to show or hide its series. */
  toggle?: boolean;
  /** The pressed state of an item whose click does something else, such as pinning a path. */
  pressed?: boolean;
  /** The item shows or hides more legend items rather than a series. */
  expanded?: boolean;
  /** The hint shown when pointing at the item. */
  hint?: string;
};

// A diamond without its own color stands for points drawn in the up or down color.
const SPLIT = "linear-gradient(90deg, var(--up) 50%, var(--down) 50%)";

export function Swatch({ mark, color }: { mark: LegendMark; color?: string }) {
  const colors = usePalette();
  const tone = mark === "up" ? "var(--up)" : mark === "down" ? "var(--down)" : color ?? colors.ink;
  const split = mark === "diamond" && !color;
  const style: Record<LegendMark, string> = {
    line: "h-0 w-4 border-t-[3px]",
    dash: "h-0 w-4 border-t-2 border-dashed",
    dot: "h-0 w-4 border-t-2 border-dotted",
    band: "h-2.5 w-4 rounded-sm opacity-40",
    box: "h-2.5 w-3 border",
    up: "h-2.5 w-2 rounded-[1px]",
    down: "h-2.5 w-2 rounded-[1px]",
    point: "size-2 rounded-full",
    diamond: "size-2 rotate-45",
    hollow: "h-2.5 w-2 border border-dashed",
    tick: "h-3 w-0.5 rounded",
  };
  const filled = ["band", "up", "down", "point", "diamond", "tick"].includes(mark);
  const box = mark === "box" ? colors.box : undefined;
  return (
    <span
      aria-hidden
      className={cn("inline-block shrink-0 align-middle", style[mark])}
      style={split ? { backgroundImage: SPLIT }
        : filled ? { backgroundColor: tone } : { borderColor: tone, backgroundColor: box }}
    />
  );
}

function LegendEntry({ item, off, onToggle }: {
  item: LegendItem; off: boolean; onToggle?: (key: string) => void;
}) {
  const { t } = useTranslation();
  const content = (
    <>
      {item.mark && <Swatch mark={item.mark} color={item.color} />}
      <span title={item.label} className={cn("max-w-64 truncate", off && "line-through")}>
        {item.label}
      </span>
    </>
  );
  if (!item.toggle || !onToggle)
    return <span className="inline-flex items-center gap-1.5 px-1">{content}</span>;
  const series = item.pressed == null && item.expanded == null;
  return (
    <button type="button" onClick={() => onToggle(item.key)}
      aria-pressed={item.expanded == null ? item.pressed ?? !off : undefined}
      aria-expanded={item.expanded}
      title={item.hint ?? (series ? t("ui.chart.toggle") : undefined)}
      className={cn("inline-flex items-center gap-1.5 rounded px-1",
        "hover:bg-accent hover:text-foreground",
        off && "opacity-50", item.pressed && "bg-accent text-foreground",
        item.expanded != null && "underline decoration-dotted underline-offset-2")}>
      {content}
    </button>
  );
}

/**
 * The frame every public chart sits in: the title, a short conclusion from
 * server numbers, the unit and the legend on one line, wrapping when narrow.
 * Legend items with ``toggle`` show or hide their series; hovering any item
 * reports its key so the chart can highlight that series. With ``table`` a
 * chart / table switch shows the same numbers as a table; ``views`` puts
 * further drawings of them in the same switch, the first one shown first.
 */
export function ChartFrame({
  id, title, conclusion, unit, info, legend = [], hidden = [], onToggle, onHover, actions, table,
  views, children, className,
}: {
  id?: string;
  title?: ReactNode;
  conclusion?: ReactNode;
  unit?: string;
  info?: ReactNode;
  legend?: LegendItem[];
  hidden?: readonly string[];
  onToggle?: (key: string) => void;
  onHover?: (key: string | null) => void;
  actions?: ReactNode;
  table?: ReactNode;
  /** Views of the same numbers that replace ``children``, each with its own legend. */
  views?: ChartView[];
  children?: ReactNode;
  className?: string;
}) {
  const { t } = useTranslation();
  const drawings: ChartView[] = views ?? [
    { key: "chart", label: t("ui.chart.view_chart"), content: children, legend }];
  const choices = table
    ? [...drawings, { key: "table", label: t("ui.chart.view_table"), content: table }]
    : drawings;
  const [view, setView] = useState(choices[0].key);
  const shown = choices.find((choice) => choice.key === view) ?? choices[0];
  const keys = shown.legend ?? [];
  return (
    <section id={id} className={cn("scroll-mt-28 rounded-lg border bg-card", className)}>
      <header className="flex flex-wrap items-baseline gap-x-2 gap-y-1 px-3 pt-2.5">
        {title && <h2 className="section-title">{title}</h2>}
        {conclusion && <span className="text-sm">{conclusion}</span>}
        {unit && (
          <span data-chart-unit className="text-xs text-muted-foreground">
            {t("ui.chart.unit", { unit })}
          </span>
        )}
        {info && <InfoTip>{info}</InfoTip>}
        {keys.length > 0 && (
          <ul data-chart-legend aria-label={t("ui.chart.legend")}
            onMouseLeave={() => onHover?.(null)}
            className={cn("flex flex-wrap items-center gap-x-2 gap-y-1 self-center",
              "text-xs text-muted-foreground")}>
            {keys.map((item) => (
              <li key={item.key} onMouseEnter={() => onHover?.(item.key)}>
                <LegendEntry item={item} off={hidden.includes(item.key)} onToggle={onToggle} />
              </li>
            ))}
          </ul>
        )}
        <div className="ml-auto flex items-center gap-2 self-center">
          {actions}
          {choices.length > 1 && (
            <div role="group" aria-label={t("ui.chart.view")}
              className="inline-flex overflow-hidden rounded-md border text-xs">
              {choices.map((choice) => (
                <button key={choice.key} type="button" aria-pressed={shown.key === choice.key}
                  data-chart-view={choice.key} onClick={() => setView(choice.key)}
                  className={cn("h-7 border-r px-2.5 last:border-r-0 hover:bg-accent",
                    shown.key === choice.key
                      && "bg-primary text-primary-foreground hover:bg-primary")}>
                  {choice.label}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>
      <div className="px-2 pt-1 pb-2">{shown.content}</div>
    </section>
  );
}

/** One drawing a chart frame can switch to, with the legend shown beside the title. */
export type ChartView = { key: string; label: string; content: ReactNode; legend?: LegendItem[] };

/** Adds or removes one key, for the legend's hidden list. */
export function toggled(list: readonly string[], key: string) {
  return list.includes(key) ? list.filter((item) => item !== key) : [...list, key];
}
