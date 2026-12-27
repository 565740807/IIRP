import { useTranslation } from "react-i18next";
import { Swatch, type LegendItem } from "@/components/ui/chart-frame";
import { focusStyle } from "@/components/ui/control";
import { cn } from "@/lib/utils";

const ITEM = "inline-flex min-h-control max-w-full min-w-0 items-center gap-1.5 rounded-control px-2 text-caption";

/**
 * What the lines and marks of a chart are, under or above it. An item with ``toggle`` shows or
 * hides its series, or does its own thing (``pressed``, ``expanded``); pointing at an item reports
 * it, so that the chart can bring that series forward. Lines few enough to be named at their ends
 * need none (CompareChart).
 */
export function ChartLegend({ items, hidden = [], onToggle, onHover, className }: {
  items: readonly LegendItem[];
  hidden?: readonly string[];
  onToggle?: (key: string) => void;
  onHover?: (key: string | null) => void;
  className?: string;
}) {
  const { t } = useTranslation();
  return (
    <ul data-chart-legend aria-label={t("ui.chart.legend")} onMouseLeave={() => onHover?.(null)}
      className={cn("-mx-2 flex min-w-0 flex-wrap items-center gap-x-0.5", className)}>
      {items.map((item) => {
        const off = hidden.includes(item.key);
        const content = <>
          {item.mark && <Swatch mark={item.mark} color={item.color} />}
          <span title={item.label} className={cn("truncate", off && "line-through")}>{item.label}</span>
        </>;
        return (
          <li key={item.key} className="max-w-full min-w-0" onMouseEnter={() => onHover?.(item.key)}>
            {item.toggle && onToggle ? (
              <button type="button" onClick={() => onToggle(item.key)}
                aria-pressed={item.expanded == null ? item.pressed ?? !off : undefined}
                aria-expanded={item.expanded}
                title={item.hint ?? (item.pressed == null && item.expanded == null ? t("ui.chart.toggle") : undefined)}
                className={cn(ITEM, "text-muted-foreground transition-colors duration-press hover:text-foreground",
                  item.pressed ? "bg-accent text-foreground" : "hover:bg-accent",
                  item.expanded != null && "underline decoration-dotted underline-offset-2", focusStyle)}>
                {content}
              </button>
            ) : <span className={cn(ITEM, "text-muted-foreground")}>{content}</span>}
          </li>
        );
      })}
    </ul>
  );
}
