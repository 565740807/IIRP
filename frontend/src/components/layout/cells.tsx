import type { CSSProperties, ReactNode } from "react";
import { cn } from "@/lib/utils";

type Span = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12;

/**
 * Blocks side by side in rows of twelve columns, in the order they are written. A row that comes
 * out short is filled by what is in it, so a block left alone takes the whole row, and one that
 * draws nothing leaves no hole. `fill`: the rows share what is left of the window's height.
 */
export function Cells({ fill = false, className, children }: {
  fill?: boolean; className?: string; children: ReactNode;
}) {
  return (
    <div data-slot="cells" className={cn("flex min-w-0 flex-wrap gap-blocks empty:hidden",
      fill ? "page-wide:flex-1" : "content-start", className)}>
      {children}
    </div>
  );
}

/** One place in Cells: how many of the twelve columns it takes at each width of the page. Several
 * blocks in one place stand under each other, beside a single one as high as all of them. */
export function Cell({ span, mid = span <= 4 ? 6 : 12, huge = span, from, chart = false, pane = false, id, children }: {
  /** With room for blocks beside each other. */
  span: Span;
  /** With room for two; 4 or fewer of twelve share a row there. */
  mid?: Span;
  /** In the widest windows. */
  huge?: Span;
  /** The whole row until the page has 1600px: for a table of many columns. */
  from?: 1600;
  /** It holds a chart, which needs a height of its own. */
  chart?: boolean;
  /** It holds a PreviewPane, which opens from the side where this place is hidden. */
  pane?: boolean;
  id?: string;
  children?: ReactNode;
}) {
  return (
    <div id={id} data-slot="cell" data-span={span}
      style={{ "--mid": mid, "--wide": from ? 12 : span, "--late": span, "--huge": huge } as CSSProperties}
      className={cn("flex min-w-0 flex-col gap-blocks empty:hidden *:flex-1 [--of:12]",
        "page-mid:[--of:var(--mid)] page-wide:[--of:var(--wide)]",
        from && "page-wide:@min-[1600px]/page:[--of:var(--late)]", "page-huge:[--of:var(--huge)]",
        // A little under its share: rounding must not push the last of a row to the next.
        "flex-[var(--of)_1_calc((100%+var(--block-gap))*var(--of)/12-var(--block-gap)-0.5px)]",
        chart && "min-h-[300px]", pane && "hidden page-wide:flex page-wide:empty:hidden")}>
      {children}
    </div>
  );
}
