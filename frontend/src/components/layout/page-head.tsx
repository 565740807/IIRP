import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Link, type To } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { revealInRow } from "@/lib/revealInRow";
import { titled } from "@/lib/bodyMark";
import { cn } from "@/lib/utils";

export type PageTab = { key: string; label: ReactNode; to: To; state?: unknown };
/** The time of the data in full, and shorter for where that does not fit on the line. */
export type PageTime = ReactNode | { full: ReactNode; short: ReactNode };

const isPair = (time: PageTime): time is { full: ReactNode; short: ReactNode } =>
  typeof time === "object" && time !== null && "full" in time;

/** Tabs in one row that scrolls sideways when it is too short, with the current one in view. */
function Tabs({ tabs, current, label }: { tabs: readonly PageTab[]; current?: string; label?: string }) {
  const row = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (row.current) return revealInRow(row.current);
  }, [current, tabs.length]);
  return (
    <nav ref={row} aria-label={label} data-section-tabs
      className={cn("no-scrollbar flex max-w-full min-w-0 gap-4.5 overflow-x-auto",
        "@max-[700px]/page:order-last @max-[700px]/page:basis-full")}>
      {tabs.map((tab) => (
        <Link key={tab.key} to={tab.to} state={tab.state} data-section-tab={tab.key}
          aria-current={tab.key === current ? "page" : undefined}
          className={cn("flex h-control min-w-control shrink-0 items-center justify-center border-b-2",
            "border-transparent text-body whitespace-nowrap text-muted-foreground outline-none",
            "transition-colors duration-press hover:text-foreground",
            "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
            tab.key === current && "border-foreground font-semibold text-foreground")}>
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}

/**
 * The time of the page's data on one line. Of two wordings the full one shows where it fits: on
 * a line of its own right behind the short one, of which it leaves a pixel; where the two do not
 * fit, it falls to a second line, out of sight, and the short one takes the first.
 */
function Time({ time }: { time: PageTime }) {
  const look = "min-w-0 flex-[1_1_5rem] text-caption text-muted-foreground";
  if (!isPair(time)) return <div data-page-time className={cn(look, "truncate")}>{time}</div>;
  return (
    <div data-page-time className={cn(look, "flex h-[1lh] flex-wrap overflow-hidden")}>
      <span aria-hidden title={typeof time.full === "string" ? time.full : undefined}
        className="min-w-0 flex-[1_1_1px] truncate">{time.short}</span>
      <span className="max-w-full flex-[99999_0_auto] truncate">{time.full}</span>
    </div>
  );
}

/**
 * The first lines of a page: the way back, its name (the only h1), the pages beside it, marks and
 * the time of its data from the left, what can be done with it at the right, and a gray line
 * below. Tabs that do not fit beside the name take a line of their own, as they always do on a
 * phone; what can be done stays on the first.
 */
export function PageHead({ title, back, tabs = [], current, tabsLabel, after, time, actions, note, className }: {
  title: ReactNode;
  back?: { to: To; label: ReactNode; state?: unknown };
  /** The pages beside this one; fewer than two are not drawn. */
  tabs?: readonly PageTab[];
  current?: string;
  tabsLabel?: string;
  /** Right after the name and the tabs: marks, a price. */
  after?: ReactNode;
  time?: PageTime;
  actions?: ReactNode;
  note?: ReactNode;
  className?: string;
}) {
  return (
    <div data-page-head className={cn("flex min-w-0 flex-col gap-1", className)}>
      <div className="flex min-w-0 flex-wrap items-start gap-x-3.5 gap-y-1">
        <div className="flex min-h-control min-w-0 flex-[1_1_min(24rem,60%)] flex-wrap items-center gap-x-3.5 gap-y-1">
          {back && (
            <Link to={back.to} state={back.state} data-page-back
              className={cn("-ml-1 inline-flex h-control min-w-control items-center gap-1 rounded-control",
                "px-1 text-caption text-muted-foreground transition-colors duration-press",
                "hover:text-foreground")}>
              <ArrowLeft className="size-3.5 shrink-0" aria-hidden />{back.label}
            </Link>
          )}
          <h1 data-page-title ref={titled} className="min-w-0 text-heading font-semibold tracking-tight">{title}</h1>
          {tabs.length > 1 && <Tabs tabs={tabs} current={current} label={tabsLabel} />}
          {after}
          {time && <Time time={time} />}
        </div>
        {actions && <div className="flex min-w-0 flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {note && <p data-page-note className="text-caption text-muted-foreground">{note}</p>}
    </div>
  );
}
