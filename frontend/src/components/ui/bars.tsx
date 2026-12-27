import type { ReactNode } from "react";
import { Link, type To } from "react-router-dom";
import type { ChartTone } from "@/lib/chartTheme";
import { useFlash } from "@/lib/flash";
import { known, unitFormat, type ChartUnit } from "@/lib/chartUnit";
import { directionClass } from "@/lib/format";
import { cn } from "@/lib/utils";
import { InfoTip } from "@/components/ui/info";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

const FILL: Record<ChartTone, string> = {
  up: "bg-up", down: "bg-down", ink: "bg-foreground", muted: "bg-neutral-mark",
  accent: "bg-(--chart-accent)",
};
/** A part that is neither one thing nor the other: lighter than `muted` beside it. */
const FAINT = "bg-border";
type Value = number | string | null | undefined;

export type SignedBar = {
  key: string;
  name: ReactNode;
  value: Value;
  /** The number as shown, with its sign; by default the value in the bars' unit. */
  text?: ReactNode;
  /** A short gray remark after the number, such as how many it counts. */
  note?: ReactNode;
  /** A few gray characters before the name, such as its rank. */
  lead?: ReactNode;
  /** Where the row leads: the whole row is the link. */
  to?: To;
  state?: unknown;
  /** More about a row that leads somewhere: on hover, and behind an ⓘ for a finger. */
  tip?: ReactNode;
};

/** How far a bar reaches, in percent of its track: half of it from a zero in the middle. */
export function barLength(value: number, max: number, from: "center" | "start") {
  const whole = from === "center" ? 50 : 100;
  return max > 0 ? Math.min(whole, (Math.abs(value) / max) * whole) : 0;
}

/** A row's name, its link when the row leads somewhere, and what more there is to say of it. */
function RowName({ row }: { row: SignedBar }) {
  const lead = row.lead != null && <span data-bar-lead className="mr-1.5 inline-block min-w-4 text-muted-foreground tabular-nums">{row.lead}</span>;
  if (!row.to) return <>{lead}{row.name}</>;
  const link = (
    <Link to={row.to} state={row.state}
      className="outline-none after:absolute after:inset-0 after:rounded-control focus-visible:after:ring-2 focus-visible:after:ring-ring">
      {lead}{row.name}
    </Link>
  );
  if (!row.tip) return link;
  return <>
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent className="block max-w-sm">{row.tip}</TooltipContent>
    </Tooltip>
    <InfoTip className="relative z-10 ml-2 hidden touch-input:inline-grid">{row.tip}</InfoTip>
  </>;
}

const LINE = "col-span-3 grid grid-cols-subgrid items-center text-left";

function BarRow({ row, full, say, from, selected, onPick, flash, dense }: {
  row: SignedBar; full: number; say: (value: number) => string; from: "center" | "start";
  selected?: string | null; onPick?: (key: string) => void; flash: boolean; dense: boolean;
}) {
  const value = known(row.value);
  const changed = useFlash(flash ? value : null);
  const signed = from === "center";
  // For a finger a row to press is as high as a control, however tight the list.
  const height = dense ? "min-h-6 touch-input:min-h-control" : "min-h-control";
  const content = <>
    <span className={cn("min-w-0 wrap-break-word", !dense && "py-1")}><RowName row={row} /></span>
    <span aria-hidden className="relative h-2 min-w-0">
      {signed && <span className="absolute -inset-y-1 left-1/2 w-px bg-border" />}
      {value !== null && value !== 0 && (
        <span data-bar className={cn("absolute inset-y-0 rounded-sm",
          FILL[!signed ? "muted" : value < 0 ? "down" : "up"])}
          style={{ width: `${barLength(value, full, from)}%`,
            [signed && value < 0 ? "right" : "left"]: signed ? "50%" : 0 }} />
      )}
    </span>
    <span className="text-right whitespace-nowrap tabular-nums">
      <span className={signed ? directionClass(value) : undefined}>
        {row.text ?? (value === null ? "—" : say(value))}
      </span>
      {row.note != null && <span className="ml-1.5 text-muted-foreground">{row.note}</span>}
    </span>
  </>;
  return (
    <li className={cn(LINE, "relative rounded-control", row.to && "hover:bg-accent",
      flash && "transition-colors duration-1000",
      changed === "up" && "bg-up-flash duration-pop", changed === "down" && "bg-down-flash duration-pop")}
      data-bar-row={row.key}>
      {onPick ? (
        <button type="button" onClick={() => onPick(row.key)}
          aria-pressed={selected === undefined ? undefined : selected === row.key}
          className={cn(LINE, height, "rounded-control hover:bg-accent", selected === row.key && "bg-accent")}>
          {content}
        </button>
      ) : <span className={cn(LINE, height)}>{content}</span>}
    </li>
  );
}

/**
 * One bar a row: signed numbers from a zero in the middle, in the up and down colors, or counts
 * from the left (``from="start"``) in gray. The names share one column and the numbers another.
 * With ``onPick`` every row is a button; a row with ``to`` is a link.
 */
export function SignedBars({ rows, label, unit = "ratio", format, max, from = "center", selected,
  onPick, flash = false, dense = false, className }: {
  rows: readonly SignedBar[];
  label: string;
  unit?: ChartUnit;
  format?: (value: number) => string;
  /** The number a full bar stands for; the largest of the rows by default. */
  max?: number;
  from?: "center" | "start";
  selected?: string | null;
  onPick?: (key: string) => void;
  /** A row lights up for a moment when its number changes: for quotes read again and again. */
  flash?: boolean;
  /** Rows close together, for a block beside others. */
  dense?: boolean;
  className?: string;
}) {
  const full = max ?? Math.max(0, ...rows.map((row) => Math.abs(known(row.value) ?? 0)));
  const say = format ?? ((value: number) => unitFormat(unit)(value));
  return (
    <ul aria-label={label} data-signed-bars={from}
      className={cn("grid grid-cols-[minmax(0,max-content)_minmax(3rem,1fr)_max-content]",
        "gap-x-3 text-table", className)}>
      {rows.map((row) => <BarRow key={row.key} row={row} full={full} say={say} from={from}
        selected={selected} onPick={onPick} flash={flash} dense={dense} />)}
    </ul>
  );
}

export type StackedPart = {
  key: string; name: ReactNode; value: Value; text?: ReactNode; tone: ChartTone | "faint";
};
const partFill = (tone: StackedPart["tone"]) => tone === "faint" ? FAINT : FILL[tone];

/**
 * One whole in its parts, each as wide as its share, with a gap between two. A part without a
 * number, or of zero, takes no width but is still named. ``names`` lists the parts under the bar.
 * ``thin``: for a cell of a table, beside its figure.
 */
export function StackedBar({ parts, label, unit = "count", format, names = false, thin = false, className }: {
  parts: readonly StackedPart[];
  label: string;
  unit?: ChartUnit;
  format?: (value: number) => string;
  names?: boolean;
  thin?: boolean;
  className?: string;
}) {
  const say = (part: StackedPart) => {
    const value = known(part.value);
    return part.text ?? (value === null ? "—" : format ? format(value) : unitFormat(unit)(value));
  };
  return (
    <div className={cn("min-w-0", className)} data-stacked-bar>
      <div role="img" aria-label={label} className={cn("flex", thin ? "h-1.5 gap-px" : "h-3 gap-0.5")}>
        {parts.filter((part) => (known(part.value) ?? 0) > 0).map((part) => (
          <span key={part.key} data-part={part.key} style={{ flex: `${known(part.value)} 1 0` }}
            className={cn("min-w-0.5 rounded-sm", partFill(part.tone))} />
        ))}
      </div>
      {names && (
        <ul className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-caption">
          {parts.map((part) => (
            <li key={part.key} className="inline-flex items-center gap-1.5">
              <span aria-hidden className={cn("size-2 rounded-xs", partFill(part.tone))} />
              <span className="text-muted-foreground">{part.name}</span>
              <span className="tabular-nums">{say(part)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
