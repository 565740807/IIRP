import { createContext, type ReactNode } from "react";
import { directionClass } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/** What one key figure shows; the figures of a Conclusion and the tiles of StatTiles share it. */
export type FigureProps = {
  id?: string;
  label: ReactNode;
  /** The figure, already formatted. */
  value: ReactNode;
  /** A short unit after the figure ("years", "events"). */
  unit?: ReactNode;
  /** One gray line under the figure: the sample and the range it covers. */
  detail?: ReactNode;
  /** The explanation that opens on hover, focus or a tap. */
  info?: ReactNode;
  /** A signed number that colors the figure as a rise or a fall. */
  tone?: unknown;
  /** Makes the figure a button, for example to show the row behind it. */
  onSelect?: () => void;
};

/** True under a Conclusion: StatTile elements added there by other features draw as its figures. */
export const InConclusion = createContext(false);

/** One key figure without a box: its label, the large value with its unit, and a gray line. */
export function Figure({ id, label, value, unit, detail, info, tone, onSelect }: FigureProps) {
  const Element = onSelect ? "button" : "div";
  const figure = (
    // Spans, so the figure may also be a button.
    <Element data-stat-tile={id ?? ""} type={onSelect ? "button" : undefined} onClick={onSelect}
      tabIndex={info && !onSelect ? 0 : undefined}
      className={cn("rounded-control text-left outline-none",
        "focus-visible:ring-2 focus-visible:ring-ring",
        info && !onSelect && "cursor-help",
        onSelect && "underline-offset-4 hover:underline")}>
      <span className="block text-caption text-muted-foreground">{label}</span>
      <span className="flex items-baseline gap-1 whitespace-nowrap">
        <span className={cn("text-figure font-semibold tracking-tight tabular-nums",
          directionClass(tone))}>{value}</span>
        {unit && <span className="text-caption text-muted-foreground">{unit}</span>}
      </span>
      {detail && (
        <span className="block text-caption text-muted-foreground tabular-nums">{detail}</span>
      )}
    </Element>
  );
  if (!info) return figure;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{figure}</TooltipTrigger>
      <TooltipContent side="bottom" className="max-w-sm text-left leading-relaxed">
        {info}
      </TooltipContent>
    </Tooltip>
  );
}

/** The place of a figure while it is read, as high as one with its label (and its gray line). */
export function FigureSkeleton({ detail = false }: { detail?: boolean }) {
  return (
    <div aria-hidden className="w-24">
      <div className="text-caption"><Skeleton className="h-[1lh] w-14" /></div>
      <div className="text-figure"><Skeleton className="h-[1lh]" /></div>
      {detail && <div className="text-caption"><Skeleton className="h-[1lh] w-16" /></div>}
    </div>
  );
}
