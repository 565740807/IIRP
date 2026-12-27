import { useLayoutEffect, useRef, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { usePageWide } from "@/lib/pageWidth";
import { Frame, Slot } from "@/components/layout/frame";

const PANEL = cn("rounded-block bg-card px-block-x pb-block-y [--list-ground:var(--card)]",
  "page-wide:sticky page-wide:top-[calc(var(--topbar-h)+var(--page-py))]",
  "page-wide:col-start-2 page-wide:row-[1/span_2]",
  "page-wide:h-[calc(var(--page-h)-var(--page-py)-var(--page-pb))] page-wide:self-start page-wide:overflow-y-auto",
  "page-wide:[scrollbar-width:thin]");

/** Another topic beside the first where there is room; elsewhere it is not made, so reads nothing. */
function Second({ children }: { children?: ReactNode }) {
  const huge = usePageWide("huge");
  return (
    <Slot name="second" className={cn("hidden page-huge:block page-huge:empty:hidden", PANEL,
      "page-wide:col-start-3 pt-block-y")}>
      {huge && children}
    </Slot>
  );
}

/**
 * One stock, index or fund: its price and chart stay, and what is told about it changes beside
 * them. With less room the chart stays in view on top, the choice of topics right below it. The
 * chart is the same element at every width and for every topic, so it is never drawn anew for a
 * change of the layout; its place always has a height, whatever is in the head.
 */
export function EntityLayout({ head, chart, chartFoot, topics, topicKey, topic, second, below, pages }: {
  /** The name, the price and the chart's range. */
  head: ReactNode;
  /** As high as its place: `height="100%"`. */
  chart: ReactNode;
  /** A line below the chart: its legend and source. */
  chartFoot?: ReactNode;
  /** The switch between the topics. */
  topics: ReactNode;
  /** The topic's name; another one starts at its top. */
  topicKey?: string;
  /** The topic's blocks: Card with `plain`, as the panel is one card. */
  topic: ReactNode;
  /** Another topic beside it, made only in the widest windows. */
  second?: ReactNode;
  /** One or two Cards under the chart. */
  below?: ReactNode;
  /** The ways to the full pages, at the end of the panel. */
  pages?: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const shown = useRef(topicKey);
  useLayoutEffect(() => {
    if (shown.current === topicKey) return;
    shown.current = topicKey;
    if (!panel.current || !bar.current) return;
    panel.current.scrollTop = 0;
    // Where the panel goes on with the window, its top may have passed under the switch.
    const under = panel.current.getBoundingClientRect().top - parseFloat(getComputedStyle(bar.current).top);
    if (getComputedStyle(panel.current).overflowY === "visible" && under < 0) window.scrollBy(0, under);
  }, [topicKey]);
  return (
    <Frame layout="entity" className={cn(
      "[--topics-h:calc(var(--control-h)+22px)] [--bar-height:calc(var(--topbar-h)+var(--topics-h))]",
      "page-mid:[--hero-h:min(440px,calc(42dvh+40px))]",
      "page-mid:[--bar-height:calc(var(--topbar-h)+var(--hero-h)+var(--topics-h))]",
      "page-wide:[--bar-height:var(--topbar-h)]",
      "page-wide:grid page-wide:grid-cols-[minmax(0,1fr)_400px] page-wide:content-start",
      "page-roomy:grid-cols-[minmax(0,1fr)_max(300px,25cqw)] page-roomy:content-stretch",
      "page-roomy:grid-rows-[minmax(410px,1.35fr)_minmax(330px,1fr)]",
      "page-roomy:[@media(height<760px)]:grid-rows-[minmax(330px,1.35fr)_minmax(330px,1fr)]",
      "page-roomy:has-[>[data-slot=below]:empty]:grid-rows-[minmax(410px,1fr)]",
      // A second topic makes the third column by being there: a ":has()" that asks whether it is
      // filled would have every page styled anew for each element added to it.
      "page-huge:grid-cols-[minmax(0,1fr)_clamp(420px,16cqw,560px)]",
      "page-huge:auto-cols-[clamp(420px,16cqw,560px)]")}>
      <section data-slot="hero" className={cn("flex h-[560px] min-w-0 flex-col",
        "page-mid:sticky page-mid:top-(--topbar-h) page-mid:z-25 page-mid:h-(--hero-h) page-mid:border-b",
        "page-mid:bg-background page-mid:pb-2.5",
        // The rows are shared out by the window's height, not by what is in them.
        "page-wide:col-start-1 page-wide:row-start-1",
        "page-wide:h-[calc(var(--page-h)-76px)] page-roomy:h-auto page-roomy:[contain:size]")}>
        {head}
        <div data-slot="chart" className="relative mt-2 min-h-0 flex-1">
          <div className="absolute inset-0">{chart}</div>
        </div>
        <Slot name="chart-foot">{chartFoot}</Slot>
      </section>
      <div ref={panel} data-slot="topic" className={cn("min-w-0", PANEL)}>
        <div ref={bar} data-slot="topics" className={cn("sticky top-(--topbar-h) z-20 bg-card pt-3 pb-2.5",
          "page-mid:top-[calc(var(--topbar-h)+var(--hero-h))] page-wide:top-0")}>
          {topics}
        </div>
        <div className="page-wide:[--bar-height:var(--topics-h)]">{topic}</div>
        <Slot name="pages" className="border-t pt-block-y">{pages}</Slot>
      </div>
      <Second>{second}</Second>
      <Slot name="below" className={cn("flex flex-col gap-blocks page-wide:col-start-1 page-wide:row-start-2",
        "page-roomy:flex-row page-roomy:[contain:size] page-roomy:*:min-h-0 page-roomy:*:flex-1",
        "page-roomy:*:first:flex-[1.3]")}>
        {below}
      </Slot>
    </Frame>
  );
}
