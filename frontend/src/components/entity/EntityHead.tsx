import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { useTranslation } from "react-i18next";
import { titled } from "@/lib/bodyMark";
import { formatDay, formatFixed } from "@/lib/format";
import { useChartPart } from "@/lib/entityChart";
import { cn } from "@/lib/utils";
import type { Crumb } from "@/lib/pages";
import { Tag } from "@/components/ui/tag";

/**
 * The head of a stock's or an instrument's page: the way back, its name with its marks; the
 * price; a line of when the price is from and what is new. The switches of the chart and the page's
 * actions stand at the right, below when there is no room beside.
 */
export function EntityHead({ back, name, marks, time, price, news, controls, actions }: {
  back: Crumb;
  name: ReactNode;
  /** After the name: the code, the indexes, the star. */
  marks?: ReactNode;
  /** When the price is from, with what trades beside it now. */
  time?: ReactNode;
  price: ReactNode;
  news?: ReactNode;
  controls?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header data-entity-head className="flex min-w-0 flex-wrap items-start gap-x-4 gap-y-1.5">
      <div className="min-w-0 flex-[999_1_20rem]">
        {/* ui-ok: beside a topic the chart fills the window, so there neither this line nor the last becomes two. */}
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 text-table text-muted-foreground page-wide:flex-nowrap page-wide:*:shrink-0">
          <Link to={back.to ?? "/"} state={back.state} data-page-back
            className="touch-hit [--touch-hit-y:12px] -ml-1 inline-flex items-center gap-1 rounded-control px-1 text-caption transition-colors
              duration-press hover:text-foreground">
            <ArrowLeft className="size-3.5" aria-hidden />{back.label}
          </Link>
          <h1 data-page-title ref={titled} title={typeof name === "string" ? name : undefined}
            // ui-ok: as above; a long name is cut there, whole on hover.
            className="min-w-16 text-body font-semibold text-foreground page-wide:shrink! page-wide:truncate">{name}</h1>
          {marks}
        </div>
        {price}
        {/* The line keeps its place without a time or news, so the chart does not move when they come. */}
        {/* ui-ok: as above. */}
        <div data-head-line className="flex min-h-5.5 min-w-0 flex-wrap items-baseline gap-x-3.5 text-table page-wide:flex-nowrap
          text-muted-foreground">{time}{news}</div>
      </div>
      {/* Beside the name two rows at the right, the switches and the actions, as wide as the wider one: today's
        price adds an action at the left, and neither the others nor the chart moves. Below the name one row. */}
      <div data-entity-switches className={cn("flex min-w-0 grow basis-86 flex-wrap items-center gap-x-4 gap-y-1.5 touch-input:basis-108",
        // ui-ok: beside a topic the head has the chart's width, as above.
        "page-wide:grow-0 page-wide:basis-auto page-wide:flex-col page-wide:flex-nowrap page-wide:items-end")}>
        {controls}
        {actions && <div data-stock-actions className="flex min-h-control min-w-0 flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </header>
  );
}

/** While a session is read off the chart: its close in the price's place, with its day and range. */
export function ReadPrice({ children, format }: {
  children: ReactNode;
  /** The price as the page writes it. */
  format: (value: number) => string;
}) {
  const { t } = useTranslation();
  const read = useChartPart("read");
  // The line keeps its height, so the chart under the pointer does not move: short of room beside the
  // chart's switches, the day and its range take two lines beside the price.
  return (
    <div data-price-line className={cn("flex min-h-[1.12em] min-w-0 flex-wrap items-baseline gap-x-3 text-price",
      // ui-ok: only there the switches stand beside the price and leave it less than a line.
      read && "page-wide:flex-nowrap page-wide:items-baseline-last")}>
      {read && read.close !== null ? <>
        <b className="font-semibold tracking-tight tabular-nums" data-read-price>{format(read.close)}</b>
        {/* ui-ok: as above; two such lines are as high as the price. */}
        <span className="flex min-w-0 flex-wrap items-baseline gap-x-3 text-table text-muted-foreground tabular-nums page-wide:leading-4.5">
          <span className="font-medium text-foreground">{formatDay(read.date, { year: true })}</span>
          {(["open", "high", "low"] as const).map((key) => read[key] !== null
            && <span key={key}>{t(`ui.chart.read.${key}`)} {formatFixed(read[key], 2)}</span>)}
          {read.provisional && <Tag>{t("ui.today.tag")}</Tag>}
        </span>
      </> : children}
    </div>
  );
}
