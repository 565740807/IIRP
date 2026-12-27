import { useContext, type HTMLAttributes, type ReactNode } from "react";
import * as m from "motion/react-m";
import { directionClass } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Figure, InConclusion, type FigureProps } from "@/components/ui/figure";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export type StatTileItem = Omit<FigureProps, "id"> & {
  key: string;
  /** A range of two figures: one size smaller, on one line that shrinks with a narrow tile. */
  range?: boolean;
};

// A truncated label or detail stays readable on hover.
const text = (value: ReactNode) => (typeof value === "string" ? value : undefined);

type StatTileProps = Omit<StatTileItem, "key"> & { id?: string };

/** One key figure: label, large value with its unit, and a grey line for the sample. */
export function StatTile(props: StatTileProps) {
  return useContext(InConclusion) ? <Figure {...props} /> : <BoxedTile {...props} />;
}

function BoxedTile(
  { id, label, value, unit, detail, info, tone, range, onSelect }: StatTileProps,
) {
  const Element = onSelect ? "button" : "div";
  const tile = (
    <Element
      // The row's tiles carry their key here, so tests and extensions can pick one out.
      data-stat-tile={id ?? ""}
      type={onSelect ? "button" : undefined}
      onClick={onSelect}
      tabIndex={info && !onSelect ? 0 : undefined}
      className={cn(
        "min-w-0 rounded-md border bg-background px-3 py-2",
        range && "@container",
        onSelect && "text-left hover:bg-accent/40",
        info && !onSelect && "cursor-help",
        (info || onSelect) && "focus-visible:ring-2 focus-visible:ring-ring/40",
        (info || onSelect) && "focus-visible:outline-none",
      )}
    >
      {/* Spans, so the tile may also be a button. */}
      <span className="block truncate text-xs text-muted-foreground" title={text(label)}>
        {label}
      </span>
      <span className="mt-0.5 flex items-baseline gap-1 whitespace-nowrap">
        {/* A range runs about nine ems: an em of a tenth of the tile keeps it on one line. */}
        <span className={cn(
          "leading-7 font-semibold tabular-nums",
          range ? "text-[length:clamp(0.75rem,10cqw,1rem)]" : "text-xl",
          directionClass(tone),
        )}>
          {value}
        </span>
        {unit && <span className="text-xs text-muted-foreground">{unit}</span>}
      </span>
      {detail && (
        <span
          className="block truncate text-xs text-muted-foreground tabular-nums"
          title={text(detail)}
        >
          {detail}
        </span>
      )}
    </Element>
  );
  if (!info) return tile;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{tile}</TooltipTrigger>
      <TooltipContent side="bottom" className="max-w-sm text-left leading-relaxed">
        {info}
      </TooltipContent>
    </Tooltip>
  );
}

// Every tile starts at 9rem and a line shares its width equally, so a wrapped line has no gaps.
const sizing = "*:min-w-0 *:flex-[1_1_9rem]";

/**
 * Two tiles added to the row together (``extra``). They wrap as one item, so a
 * pair never splits across lines and a line of its own shares its width equally.
 */
export function StatTileGroup({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  if (useContext(InConclusion)) return <div className="flex flex-wrap gap-x-7 gap-y-3" {...props} />;
  return <div className={cn("flex gap-2 flex-[2_1_calc(18rem+0.5rem)]!", sizing, className)}
    {...props} />;
}

/**
 * A row of key figures that wraps on narrow screens. ``extra`` adds further
 * tiles (``StatTile`` elements, or a ``StatTileGroup``) to the same row.
 */
export function StatTiles(
  { items, extra }: { items: readonly StatTileItem[]; extra?: ReactNode },
) {
  if (!items.length && !extra) return null;
  // Hidden when ``extra`` renders nothing either, so the headline keeps no gap under it.
  return (
    <div data-stat-tiles="" className={cn("flex flex-wrap gap-2 empty:hidden", sizing)}>
      {items.map(({ key, ...item }) => (
        <StatTile key={key} id={key} {...item} />
      ))}
      {extra}
    </div>
  );
}

/**
 * The answer first: one sentence on the first line, the key figures under it
 * (with any ``extra`` tiles in the same row) and anything else (``children``)
 * after them. Each figure appears once.
 */
export function ResultHeadline({ id, headline, items, extra, children }: {
  id: string;
  headline: ReactNode;
  items: readonly StatTileItem[];
  extra?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <m.section
      key={id}
      initial={{ opacity: 0.4 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.2 }}
      className="space-y-3 rounded-lg border bg-card px-4 py-3"
    >
      <p data-result-headline="" className="text-lg leading-7 font-medium">
        {headline}
      </p>
      <StatTiles items={items} extra={extra} />
      {children}
    </m.section>
  );
}
