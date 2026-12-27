import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Frame, Slot } from "@/components/layout/frame";

/**
 * A long list and the chosen row in full. With room for both, they fill the window and each scrolls
 * inside (a window too low for that scrolls as well); with less there is only the list, which
 * goes on with the window, and PreviewPane finds its place hidden and opens from the side.
 * An empty list takes the whole width where the PreviewPane has nothing to show without a row.
 * `stay`: what is at the right is always in view, for a form with a summary: the window scrolls,
 * the right part stays beside it, and follows the form where there is no room beside it.
 */
export function ListLayout({ head, notice, filters, summary, preview, stay = false, children }: {
  head?: ReactNode;
  /** A line across the page: late quotes, a closed market. */
  notice?: ReactNode;
  filters?: ReactNode;
  /** One line below the filters: totals. */
  summary?: ReactNode;
  /** A PreviewPane; with `stay`, anything. */
  preview?: ReactNode;
  stay?: boolean;
  /** The list, for example a DataList with `height="fit"`. */
  children: ReactNode;
}) {
  return (
    <Frame layout="list">
      <Slot name="head">{head}</Slot>
      <Slot name="notice">{notice}</Slot>
      <Slot name="filters">{filters}</Slot>
      <Slot name="summary">{summary}</Slot>
      <div className={cn("group/body flex min-w-0 flex-col gap-blocks page-wide:flex-row",
        !stay && "page-wide:min-h-[420px] page-wide:flex-[1_1_0]")}>
        <Slot name="list" className="flex flex-col page-wide:min-h-0 page-wide:flex-1 page-huge:flex-[1.25]">
          {children}
        </Slot>
        <Slot name="preview" className={cn("flex-col page-wide:w-[380px] page-wide:shrink-0",
          "page-roomy:w-[max(320px,30cqw)] page-huge:w-auto page-huge:flex-1",
          "*:min-h-0 *:flex-1",
          // Not a list that is still read: its rows are about to come.
          "group-has-[[data-list-empty]:not([data-loading]_*)]/body:has-[[data-preview-none]]:hidden",
          stay
            ? cn("flex page-wide:sticky page-wide:top-[calc(var(--topbar-h)+var(--page-py))]",
              "page-wide:max-h-[calc(var(--page-h)-var(--page-py)-var(--page-pb))] page-wide:self-start",
              "page-wide:overflow-y-auto page-wide:[scrollbar-width:thin]")
            : "hidden page-wide:flex page-wide:min-h-0")}>
          {preview}
        </Slot>
      </div>
    </Frame>
  );
}
