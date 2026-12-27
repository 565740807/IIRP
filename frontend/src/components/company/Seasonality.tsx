import { useEffect, useState, type ComponentProps, ReactNode } from "react";
import { useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import { staleSnapshotInterval, type Schemas, type Snapshot } from "@/lib/api-client";
import { seasonalityQuery } from "@/lib/companyReads";
import { monthName, pct, share } from "@/lib/analysis";
import { directionClass, formatSignedRatio } from "@/lib/format";
import { keepAcross } from "@/lib/keepRead";
import { useStartStudy } from "@/lib/startStudy";
import { todayPoll, type Held } from "@/lib/today";
import { useIncludeToday } from "@/lib/viewPrefs";
import { cn } from "@/lib/utils";
import { tint } from "@/components/analysis/MonthGrid";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { BlockError, LoadingState } from "@/components/ui/states";

type Seasonality = Schemas["SeasonalityOutput"];
type Month = Schemas["MonthSummary"];
type Query = UseQueryResult<Held<Snapshot<Seasonality>>, Error>;

/**
 * This month's pattern and the year × month table: the monthly study of the long-term store,
 * with today's session as a provisional bar while the reader includes it (read again as the
 * chart's quote refreshes).
 */
export function useSeasonality(ticker: string | null | undefined): Query {
  const [withToday] = useIncludeToday();
  const queryClient = useQueryClient();
  const study = seasonalityQuery(queryClient, ticker, withToday);
  return useQuery({
    ...study,
    enabled: !!ticker,
    placeholderData: keepAcross(study.queryKey, 2),
    // Read again as the chart's quote refreshes, also while that quote is still on its way.
    refetchInterval: (state) => (["included", "unavailable"].includes(state.state.data?.today?.status ?? "")
      && todayPoll(state.state.data, document.hidden)) || staleSnapshotInterval(state.state.data),
  });
}

const Note = ({ className, ...props }: ComponentProps<"p">) =>
  <p {...props} className={cn("text-table text-muted-foreground", className)} />;

const Signed = ({ value, title }: { value: string | null | undefined; title?: string }) =>
  <span title={title} className={cn("font-medium tabular-nums", directionClass(value))}>
    {pct(value)}
  </span>;

// A heat cell's change in whole percent, with both direction signs and without the unit; in a
// narrow heat (``short``) a rise without its plus sign.
const whole = (value: string | null | undefined, short = false) =>
  value == null ? "" : formatSignedRatio(value, 0).replace(short ? /[%+]/g : /%/g, "");

/**
 * Loading (``shape``, the card's content in outline), failure with a retry, or a company
 * without a code (null; undefined while its page loads).
 */
function Waiting({ ticker, query, none, shape }:
  { ticker?: string | null; query: Query; none: string; shape: ReactNode }) {
  if (ticker === null) return <Note>{none}</Note>;
  if (query.error && !query.data) {
    return <BlockError fill error={query.error} retry={() => void query.refetch()}
      retrying={query.isFetching} />;
  }
  return <LoadingState read={query}>{shape}</LoadingState>;
}

/** The month card in outline: its two lines and the twelve medians' bars. */
const MONTH_SHAPE = <>
  <Skeleton className="h-4 w-4/5" />
  <Skeleton className="mt-1.5 h-4 w-3/5" />
  <div className="mt-2 flex h-14 items-center gap-1">
    {Array.from({ length: 12 }, (_, index) =>
      <Skeleton key={index} className="h-1/2 flex-1 rounded-sm" />)}
  </div>
</>;

/** The heat in outline: the month row, years of cells and the footer rows. */
const HEAT_SHAPE = <div className="grid content-start gap-1 grid-cols-[3rem_repeat(12,minmax(0,1fr))]">
  {Array.from({ length: 13 * 12 }, (_, index) =>
    <Skeleton key={index} className="h-6 rounded-sm" />)}
</div>;

/**
 * The month note's text: the estimate with its peers' figure, or, when the two are less than one
 * percentage point apart, the estimate alone said to match its peers.
 */
export function estimateKey(estimate: { up_chance: unknown; peer_up_chance: unknown;
  peer: string }) {
  // Compared in millionths so that decimal steps (0.57 − 0.56) are not lost to binary rounding.
  const gap = Math.abs(Math.round(Number(estimate.up_chance) * 1e6)
    - Math.round(Number(estimate.peer_up_chance) * 1e6));
  const same = gap < 10_000 ? "_same" : "";
  return `ui.entity.overview.estimate_${estimate.peer}${same}`;
}

/**
 * The month's estimated chance to rise beside its own count: its up years shrunk toward its
 * sector's (or, without one, every index member's) in that month, with the peers' figure; how it
 * is made on hover.
 */
function UpEstimate({ month }: { month: Month }) {
  const { t } = useTranslation();
  const estimate = month.estimate;
  if (!estimate) return null;
  const full = t(estimateKey(estimate), { chance: share(estimate.up_chance),
    peer: share(estimate.peer_up_chance) });
  const hint = t(`ui.entity.overview.estimate_hint_${estimate.peer}`, { up: month.up, n: month.n });
  return <>{" "}<span data-month-estimate title={hint} className="text-caption text-muted-foreground">
    · {full}</span></>;
}

/** The month's median, with its peers' mean median on hover. */
function MonthMedian({ month }: { month: Month }) {
  const { t } = useTranslation();
  const estimate = month.estimate;
  const title = estimate?.peer_median != null
    ? t(`ui.entity.overview.peer_median_${estimate.peer}`, { value: pct(estimate.peer_median) })
    : undefined;
  return <Signed value={month.median} title={title} />;
}

/** The twelve months' medians as bars from a middle line. */
function MedianBars({ months, current }: { months: Month[]; current: number }) {
  const { t } = useTranslation();
  const largest = Math.max(...months.map((item) => Math.abs(Number(item.median ?? 0)))) || 1;
  return (
    <div role="img" aria-label={t("ui.entity.overview.medians")} className="mt-2">
      <div className="relative flex h-14 gap-0.5">
        <div className="absolute inset-x-0 top-1/2 border-t border-border" />
        {months.map((item) => {
          const value = Number(item.median ?? 0);
          const size = `${(Math.abs(value) / largest) * 50}%`;
          return (
            <div key={item.month} data-median-bar={item.month}
              title={`${monthName(item.month)} ${pct(item.median)} · ${item.up}/${item.n}`}
              className={cn("relative flex-1 rounded-sm", item.month === current && "bg-muted")}>
              <div className="absolute inset-x-[18%]" style={{
                height: size, [value >= 0 ? "bottom" : "top"]: "50%",
                backgroundColor: value >= 0 ? "var(--up)" : "var(--down)",
              }} />
            </div>
          );
        })}
      </div>
    </div>
  );
}

/**
 * This month over the complete past years (up years, median), year to date and the next month,
 * then the twelve months' medians. Without long-term daily prices, the reason and "Compute",
 * which starts the monthly study of this stock.
 */
export function MonthPattern({ ticker, query }: { ticker?: string | null; query: Query }) {
  const { t } = useTranslation();
  const study = useStartStudy();
  const data = query.data;
  if (!ticker || !data) {
    return <Waiting ticker={ticker} query={query} none={t("ui.entity.overview.month_none")}
      shape={MONTH_SHAPE} />;
  }
  if (data.status === "no_prices" || !data.this_month || !data.next_month) {
    return (
      <div className="flex items-start gap-2">
        <Note className="flex-1">{tm(data.reason)}</Note>
        <Button size="control" variant="outline" data-seasonality-compute
          title={t("ui.entity.overview.compute_hint")} disabled={study.pending !== null}
          onClick={() => study.start("monthly", ticker)}>
          {study.pending && <LoaderCircle className="motion-safe:animate-spin" />}
          {t("ui.entity.overview.compute")}
        </Button>
      </div>
    );
  }
  const { this_month: now, next_month: next, year_to_date: ytd } = data;
  // The span year to date covers, and why it has no number when it has none.
  const ytdTitle = [
    ytd?.start_date && ytd.end_date
      && t("ui.entity.overview.ytd_range", { start: ytd.start_date, end: ytd.end_date }),
    ytd && ytd.status !== "available" && t(`ui.entity.overview.ytd_${ytd.status}`),
  ].filter(Boolean).join(" · ");
  const then = t("ui.entity.overview.then_median");
  return (
    <>
      <p data-month-line className="text-table">
        {now.n === 0 ? t("ui.entity.overview.month_empty", { month: monthName(now.month) })
          : <>{t("ui.entity.overview.month_up", { month: monthName(now.month), up: now.up, count: now.n })}
            {then} <MonthMedian month={now} /><UpEstimate month={now} /></>}
      </p>
      <p data-month-next className="mt-0.5 text-table text-muted-foreground">
        {t("ui.entity.overview.ytd")} <Signed value={ytd?.value} title={ytdTitle} />
        {/* Without a complete past year the next month has nothing to say yet. */}
        {next.n > 0 && <>{" · "}{t("ui.entity.overview.next_up",
          { month: monthName(next.month, "short"), up: next.up, n: next.n })}{then}{" "}
          <Signed value={next.median} /></>}
      </p>
      {data.months.some((item) => item.n > 0)
        && <MedianBars months={data.months} current={data.current_month} />}
    </>
  );
}

// The year column (4em of the table's 12px) and the narrowest month column that writes an up count in full
// ("10/10"); a narrower heat writes the years up alone and their count in the row header.
const YEAR_COLUMN = 48;
const FULL_COUNT = 34;
// Below this month column's width a cell's figure ("−16", "+48") no longer keeps clear of its
// neighbors': the heat writes its figures smaller and a rise without its plus sign.
const CLEAR_FIGURE = 28;

/** Whether a heat ``width`` pixels wide (0 before it is measured) writes its figures tight. */
export function tightHeat(width: number, months = 12) {
  return width > 0 && (width - YEAR_COLUMN) / months < CLEAR_FIGURE;
}

/**
 * The years every month's up count is out of, when they are the same and a month
 * column of a table ``width`` pixels wide (0 before it is measured) is too narrow to
 * write the count in full; ``null`` otherwise.
 */
export function upCountOf(months: readonly { n: number }[], width: number) {
  const counts = new Set(months.filter((item) => item.n).map((item) => item.n));
  const column = (width - YEAR_COLUMN) / months.length;
  if (!width || counts.size !== 1 || column >= FULL_COUNT) return null;
  return [...counts][0];
}

const HEAD = "sticky top-0 z-10 bg-card h-6 font-normal text-muted-foreground";
const FOOT = "sticky bg-card h-6 text-center";
const NAME = "pr-1 text-left font-normal whitespace-nowrap text-muted-foreground";
const CELL = "h-6 border-2 border-card p-0 text-center rounded-sm";

/**
 * Year × month open → close changes in whole percent, newest year first, colored by the display
 * settings; the month in progress is framed. In a low block the years scroll between the months
 * and the two rows of the complete past years: their medians and how many rose.
 */
export function MonthHeat({ ticker, query, marked, onMark, since = "" }: {
  ticker?: string | null;
  query: Query;
  /** The month of this year shaded on the page's chart ("2026-10"); a press on its cell changes it. */
  marked?: string | null;
  onMark?: (month: string) => void;
  /** The chart shows no day before this one: a month ending earlier cannot be marked. */
  since?: string;
}) {
  const { t } = useTranslation();
  const data = query.data;
  const [box, setBox] = useState<HTMLTableElement | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!box) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(box);
    return () => observer.disconnect();
  }, [box]);
  if (!ticker || !data) {
    return <Waiting ticker={ticker} query={query} none={t("ui.entity.overview.heat_none")}
      shape={HEAT_SHAPE} />;
  }
  if (data.status === "no_prices") return <Note>{t("ui.entity.overview.heat_none")}</Note>;
  const current = data.current_month;
  const of = upCountOf(data.months, width);
  const tight = tightHeat(width, data.months.length);
  return (
    // ui-ok: a map of colored cells with its own sticky edges, not a table of figures to read down.
    <table ref={setBox} data-heat data-heat-tight={tight || undefined}
      className={cn("w-full table-fixed border-separate border-spacing-0 text-caption tabular-nums",
        tight && "tracking-tighter")}>
      <thead>
        <tr>
          <th className={HEAD} style={{ width: "4em" }} />
          {data.months.map((item) => (
            <th key={item.month} title={monthName(item.month)}
              className={cn(HEAD, item.month === current && "font-semibold text-foreground")}>
              {item.month}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {data.years.map((row) => (
          <tr key={row.year}>
            <th scope="row" className={NAME}>{row.year}</th>
            {row.cells.map((cell) => {
              const running = row.current && cell.month === current;
              const reason = cell.change == null && cell.status !== "not_started"
                ? t(`ui.entity.overview.cell_${cell.status}`) : null;
              const note = cell.status === "in_progress" && !reason
                ? ` · ${t("ui.entity.overview.cell_in_progress")}` : "";
              const month = `${row.year}-${String(cell.month).padStart(2, "0")}`;
              const text = reason ? "·" : whole(cell.change, tight);
              return (
                <td key={cell.month} data-layout-ok="its color sets a cell apart" data-heat-cell={`${row.year}-${cell.month}`}
                  aria-current={running ? "date" : undefined}
                  title={`${monthName(cell.month)} ${row.year}: ${reason ?? pct(cell.change)}${note}`}
                  style={tint(cell.change)}
                  className={cn(CELL, tight && "border-1", running && "outline-2 -outline-offset-2 outline-foreground",
                    reason && "text-muted-foreground")}>
                  {onMark && row.current && cell.change != null && `${month}-31` >= since
                    // ui-ok: a cell of the map that marks its month on the chart, as large as the cell.
                    ? <button type="button" aria-pressed={marked === month} onClick={() => onMark(month)}
                      aria-label={`${monthName(cell.month)} ${row.year} ${pct(cell.change)}: ${t("ui.entity.overview.heat_mark")}`}
                      className={cn("size-full rounded-sm hover:bg-foreground/10",
                        marked === month && "outline-2 -outline-offset-2 outline-ring")}>{text}</button>
                    : text}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr data-heat-median>
          <th scope="row" className={cn(NAME, FOOT, "bottom-6 text-left")}>{t("ui.entity.overview.median_row")}</th>
          {data.months.map((item) => (
            <td key={item.month} className={cn(FOOT, "bottom-6 font-semibold", directionClass(item.median))}>
              {whole(item.median, tight)}
            </td>
          ))}
        </tr>
        <tr data-heat-up={of ? "short" : "full"}>
          <th scope="row" className={cn(NAME, FOOT, "bottom-0 text-left")}>
            {of ? t("ui.entity.overview.up_row_of", { n: of }) : t("ui.entity.overview.up_row")}</th>
          {data.months.map((item) => (
            <td key={item.month} className={cn(FOOT, "bottom-0 text-muted-foreground")}
              title={item.n ? `${monthName(item.month)} ${item.up}/${item.n}` : undefined}>
              {!item.n ? "—" : of ? item.up : `${item.up}/${item.n}`}
            </td>
          ))}
        </tr>
      </tfoot>
    </table>
  );
}
