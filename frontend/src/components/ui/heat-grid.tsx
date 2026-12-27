import { useRef, type ButtonHTMLAttributes, type CSSProperties, type ReactNode } from "react";
import { Link, type To } from "react-router-dom";
import { useReaches } from "@/lib/pageWidth";
import { cn } from "@/lib/utils";

/** A ground in the up or down color, stronger with the size of the number: full at ±``full``. */
export function heatGround(value: number | null, full: number) {
  if (value === null || value === 0) return undefined;
  const strength = Math.min(Math.abs(value) / full, 1);
  return { backgroundColor: `color-mix(in oklab, ${value > 0 ? "var(--up)" : "var(--down)"} `
    + `${Math.round(6 + strength * 38)}%, transparent)` };
}

export type HeatCell = {
  text: ReactNode;
  /** The number behind the ground; without one the cell has none. */
  value: number | null;
  /** The number at which the ground is strongest, when it differs from the grid's. */
  full?: number;
  /** A ground of its own instead, for a number that is neither a rise nor a fall. */
  ground?: CSSProperties;
  /** Not finished yet: in italics with a star. */
  open?: boolean;
  /** A second, smaller line. */
  note?: ReactNode;
  title?: string;
  /** Where the cell leads: it is a link. */
  to?: To;
  /** Of the cell's button; with an ``onClick`` here or ``onCell`` the cell is one. */
  button?: ButtonHTMLAttributes<HTMLButtonElement> & Record<`data-${string}`, string | undefined>;
};
export type HeatColumn = {
  key: string;
  name: ReactNode;
  /** The month that runs now. */
  current?: boolean;
  button?: ButtonHTMLAttributes<HTMLButtonElement> & Record<`data-${string}`, string | undefined>;
};
export type HeatRow = { key: string; name: ReactNode; note?: ReactNode; current?: boolean };

const CELL = "flex h-7 w-full min-w-0 flex-col items-center justify-center rounded-sm px-0.5 whitespace-nowrap pointer-coarse:h-control";
const TALL = "h-11 pointer-coarse:h-14";
const PRESS = "outline-none hover:ring-1 hover:ring-ring focus-visible:ring-2 focus-visible:ring-ring";
const GROUND = "bg-(--list-ground,var(--background))";
const OVER_GAPS = "shadow-[0_0_0_3px_var(--list-ground,var(--background))]";
const STAY = `sticky left-0 z-[1] ${GROUND}`;
/** The size of the mouse's caption: `least` is in pixels at it, and a finger's larger one widens all. */
const TEXT = 12;

/**
 * Numbers in rows and columns on grounds that say how large they are: years by months. A column
 * is chosen by its name or any of its cells (``onColumn``). ``foot`` rows sum up and stay in view
 * at the bottom of a window tall enough. Too narrow a place scrolls it sideways, the names in view.
 */
export function HeatGrid({ label, corner, columns, rows, cell, full, foot = [], selected, onColumn, least = 44, tall = false, names, className }: {
  label: string;
  /** Over the names of the rows. */
  corner: ReactNode;
  columns: readonly HeatColumn[];
  rows: readonly HeatRow[];
  cell: (row: HeatRow, column: HeatColumn) => HeatCell;
  /** The number at which the ground is strongest. */
  full: number;
  foot?: readonly { key: string; name: ReactNode; cell: (column: HeatColumn) => { text: ReactNode; value?: number | null } }[];
  selected?: string | null;
  onColumn?: (key: string) => void;
  /** The least width of a column, in pixels at the mouse's text. */
  least?: number;
  /** Cells with a second line. */
  tall?: boolean;
  /** The width of the rows' names, in pixels at the mouse's text, where they are more than a word. */
  names?: number;
  className?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const name = names ?? (tall ? 112 : 56);
  const width = columns.length * (least + 3) + name + 12;
  // Only where it scrolls sideways: a box that scrolls would keep the last rows from the window.
  const fits = useReaches(box, width, TEXT);
  return (
    <div ref={box} data-slot="heat-grid" data-fits={fits || undefined}
      className={cn("-mx-1 min-w-0 text-caption", !fits && "overflow-x-auto", className)}>
      <table aria-label={label} style={{ minWidth: `${width / TEXT}em` }}
        className="w-full table-fixed border-separate border-spacing-[3px] tabular-nums">
        <colgroup><col style={{ width: `${name / TEXT}em` }} />{columns.map((column) => <col key={column.key} />)}</colgroup>
        <thead>
          <tr>
            <th scope="col" className={cn(STAY, "text-left font-normal text-muted-foreground")}>{corner}</th>
            {columns.map((column) => {
              const chosen = selected === column.key;
              const look = cn("inline-flex min-h-7 w-full items-center justify-center rounded-sm pointer-coarse:h-control",
                chosen ? "bg-accent font-semibold text-foreground" : "text-muted-foreground",
                column.current && "underline decoration-2 underline-offset-4");
              return (
                <th key={column.key} scope="col" className="p-0 font-normal">
                  {onColumn || column.button ? (
                    <button type="button" aria-pressed={selected === undefined ? undefined : chosen}
                      aria-current={column.current ? "date" : undefined} onClick={() => onColumn?.(column.key)}
                      {...column.button} className={cn(look, PRESS, "hover:text-foreground", column.button?.className)}>
                      {column.name}
                    </button>
                  ) : <span className={look}>{column.name}</span>}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} data-heat-row={row.key} data-current={row.current || undefined}>
              <th scope="row" className={cn(STAY, "text-left font-normal text-muted-foreground")}>
                {row.name}{row.note && <span className="block">{row.note}</span>}
              </th>
              {columns.map((column) => {
                const { text, value, full: own, ground = heatGround(value, own ?? full), open, note, title, to, button } = cell(row, column);
                const look = cn(CELL, tall && TALL, open && "italic", value === null && "text-muted-foreground");
                const content = (
                  <>
                    <span>{text}{open && <span className="align-super">*</span>}</span>
                    {note}
                  </>
                );
                const act = button?.onClick ?? (onColumn && (() => onColumn(column.key)));
                return (
                  <td key={column.key} className={cn("rounded-sm p-0", selected === column.key && "ring-1 ring-ring")}>
                    {to !== undefined ? (
                      <Link to={to} title={title} aria-label={title} style={ground} className={cn(look, PRESS)}>{content}</Link>
                    ) : act ? (
                      <button type="button" title={title} {...button} onClick={act}
                        style={ground} className={cn(look, PRESS, button?.className)}>
                        {content}
                      </button>
                    ) : <span className={look} title={title} style={ground}>{content}</span>}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
        {foot.length > 0 && (
          // The ground also covers the gaps between the cells, or the rows under it show through.
          <tfoot className={cn("bottom-0 z-[2]", GROUND, OVER_GAPS, fits && "[@media(min-height:560px)]:sticky")}>
            {foot.map((line, index) => (
              <tr key={line.key} data-heat-foot={line.key}>
                <th scope="row" className={cn(STAY, OVER_GAPS, "text-left font-normal text-muted-foreground")}>{line.name}</th>
                {columns.map((column) => {
                  const { text, value = null } = line.cell(column);
                  return (
                    <td key={column.key} className={cn("p-0", GROUND, OVER_GAPS)}>
                      <span className={cn("relative flex h-7 items-center justify-center rounded-sm whitespace-nowrap",
                        index ? "text-muted-foreground" : "font-semibold")}
                        style={heatGround(value, full)}>{text}</span>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tfoot>
        )}
      </table>
    </div>
  );
}
