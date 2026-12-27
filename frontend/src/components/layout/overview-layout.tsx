import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Frame, Slot } from "@/components/layout/frame";

/**
 * Many kinds of news at a glance. `main` and `side` in columns: with room they fill the window and
 * each scrolls inside; with less the side goes below, and on a narrow page all of it follows the
 * window. Or, without them, any blocks in `Cells`.
 */
export function OverviewLayout({ head, notice, strip, lead, main, side, children }: {
  head?: ReactNode;
  notice?: ReactNode;
  /** One line over the page, set off by a rule: the indexes. */
  strip?: ReactNode;
  /** Over the whole width, before the columns. */
  lead?: ReactNode;
  /** One or two Cards with `scroll`. */
  main?: ReactNode;
  /** Cards as high as what is in them; a single one is as high as the column. */
  side?: ReactNode;
  /** Cells, in place of `main` and `side`. */
  children?: ReactNode;
}) {
  return (
    <Frame layout="overview">
      <Slot name="head">{head}</Slot>
      <Slot name="notice">{notice}</Slot>
      <Slot name="strip" className="border-b pb-block-y">{strip}</Slot>
      <Slot name="lead">{lead}</Slot>
      {(main || side) && (
        <div className={cn("group/columns flex min-w-0 flex-col gap-blocks page-roomy:min-h-[440px]",
          "page-roomy:flex-[1_1_0] page-roomy:flex-row",
          // Without a side, two columns have the window to themselves sooner.
          "page-wide:has-[>[data-slot=side]:empty]:min-h-[440px]",
          "page-wide:has-[>[data-slot=side]:empty]:flex-[1_1_0]")}>
          <Slot name="main" className={cn("flex flex-col gap-blocks page-wide:min-h-0 page-wide:flex-row",
            "page-wide:h-[max(560px,calc(var(--page-h)-96px))] page-wide:*:min-h-0 page-wide:*:flex-1",
            "page-wide:group-has-[>[data-slot=side]:empty]/columns:h-auto",
            "page-wide:group-has-[>[data-slot=side]:empty]/columns:flex-1",
            "page-wide:*:first:flex-[1.12] page-roomy:h-auto page-roomy:flex-[2.55]")}>
            {main}
          </Slot>
          {/* A row that comes out short is filled, so the last of an odd number takes it whole. */}
          <Slot name="side" className={cn("flex flex-wrap gap-blocks *:flex-[1_1_100%]",
            "page-mid:*:flex-[1_1_calc(50%-var(--block-gap))] page-wide:*:flex-[1_1_280px]",
            "page-roomy:min-w-[270px] page-roomy:flex-[0.8] page-roomy:flex-col page-roomy:flex-nowrap",
            "page-roomy:overflow-y-auto page-roomy:[scrollbar-width:thin] page-roomy:*:flex-none",
            "page-roomy:*:only:min-h-0 page-roomy:*:only:flex-1",
            "page-huge:has-[>:nth-child(2)]:grid page-huge:has-[>:nth-child(2)]:flex-[1.35]",
            "page-huge:has-[>:nth-child(2)]:grid-cols-2 page-huge:has-[>:nth-child(2)]:content-start",
            "page-huge:has-[>:nth-child(3)]:*:first:row-span-2")}>
            {side}
          </Slot>
        </div>
      )}
      {children}
    </Frame>
  );
}
