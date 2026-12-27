import { useContext, useLayoutEffect, useRef, type ReactNode } from "react";
import { PageFrame } from "@/lib/pageWidth";
import { cn } from "@/lib/utils";
import { Cells } from "@/components/layout/cells";
import { Frame, Slot } from "@/components/layout/frame";

/** Stays under the top bar. As high as what is in it (many stocks wrap), so what stays in view
 * below it is told where it ends. */
function Bar({ children }: { children?: ReactNode }) {
  const frame = useContext(PageFrame);
  const bar = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = bar.current;
    if (!frame || !element) return;
    const tell = () =>
      frame.style.setProperty("--bar-height", `calc(var(--topbar-h) + ${element.offsetHeight}px)`);
    tell();
    const resized = new ResizeObserver(tell);
    resized.observe(element);
    return () => { resized.disconnect(); frame.style.removeProperty("--bar-height"); };
  }, [frame]);
  return (
    <div ref={bar} data-slot="bar"
      className="sticky top-(--topbar-h) z-20 min-w-0 bg-background py-2 empty:hidden">{children}</div>
  );
}

/**
 * A study, or anything read from top to bottom over the whole width: its conditions, the answer in
 * a sentence, then the blocks that carry it (`Cell`s). `bar` stays under the top bar while the
 * blocks scroll by. Before there is an answer, `start` holds the form in the middle of the page.
 */
export function StudyLayout({ head, tags, filters, notice, answer, bar, fill, start, startAside, children }: {
  head?: ReactNode;
  /** A row of marks under the head: the parameters of a run. */
  tags?: ReactNode;
  /** The conditions. */
  filters?: ReactNode;
  /** Lines over the page: what went wrong, how far it is. */
  notice?: ReactNode;
  /** A Conclusion. */
  answer?: ReactNode;
  /** Stays in view: which stock, the parts of the page, the measure. */
  bar?: ReactNode;
  /** The blocks reach down to the end of the window. */
  fill?: boolean;
  /** The form, while there is no result. */
  start?: ReactNode;
  /** Beside it, or below: what was saved before. */
  startAside?: ReactNode;
  /** Cells. */
  children?: ReactNode;
}) {
  return (
    <Frame layout="study">
      <Slot name="head">{head}</Slot>
      <Slot name="tags" className="flex flex-wrap items-center gap-2">{tags}</Slot>
      <Slot name="filters">{filters}</Slot>
      <Slot name="notice" className="flex flex-col gap-2">{notice}</Slot>
      <Slot name="answer">{answer}</Slot>
      <Bar>{bar}</Bar>
      {start && (
        <div className={cn("flex min-w-0 flex-col items-center gap-blocks page-wide:flex-row",
          "page-wide:items-start page-wide:justify-center")}>
          <Slot name="start" className="w-full max-w-[640px]">{start}</Slot>
          <Slot name="start-aside" className="w-full max-w-[640px] page-wide:max-w-[380px]">{startAside}</Slot>
        </div>
      )}
      {children && <Cells fill={fill}>{children}</Cells>}
    </Frame>
  );
}
