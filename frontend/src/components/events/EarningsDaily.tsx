import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLink } from "@/lib/link";
import { tm } from "@/i18n";
import { pct } from "@/lib/analysis";
import { earliestAiDate, fiscalLabel, publicationLabel, type EventRow } from "@/lib/events";
import { directionClass, formatCompact, formatDay, formatPrice } from "@/lib/format";
import { cn } from "@/lib/utils";
import { ProvisionalTag } from "@/components/analysis/TodayLine";
import { DateSource, uncompared } from "@/components/events/DateSource";
import { EarningsDates } from "@/components/events/EarningsDates";
import { axisOffset } from "@/components/events/eventChart";
import { EventKline } from "@/components/events/EventKline";
import type { EventStudy } from "@/components/events/eventStudy";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { InfoTip } from "@/components/ui/info";
import { Segmented } from "@/components/ui/segmented";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const RANGES = [3, 5, 10] as const;
/** The latest reports shown before the rest is asked for. */
const LATEST = 8;

/** Mount small charts only as they approach the viewport; all prices are frozen server data. */
function SmallCandle({ row }: { row: EventRow }) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const { t } = useTranslation();
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) { setVisible(true); observer.disconnect(); } }, { rootMargin: "200px" });
    if (ref.current) observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return (
    <div ref={ref} className="min-w-0" data-testid="earnings-small-candle">
      <h3 className="text-table font-semibold">{formatDay(row.date)} · {fiscalLabel(row)}</h3>
      <p className="text-caption text-muted-foreground">{t("ui.events.daily.small_legend", { publication: publicationLabel(row) })}</p>
      {visible ? <EventKline row={row} publication height={180} /> : <Skeleton className="h-45" />}
    </div>
  );
}

/** When it was published, with what is doubtful about it and why the day 0 is another day. */
function Published({ row }: { row: EventRow }) {
  const { t, i18n } = useTranslation();
  return <>
    {publicationLabel(row)}
    {row.publication?.shifted && <InfoTip>{t("ui.events.daily.shifted", { date: row.publication.zero_date,
      weekday: new Intl.DateTimeFormat(i18n.language, { weekday: "long", timeZone: "UTC" }).format(new Date(`${row.date}T12:00:00Z`)) })}</InfoTip>}
    {row.uncertain && <span className="block text-caption text-doubt">
      {t("ui.events.preview.uncertain")}{row.note && <InfoTip>{tm(row.note)}</InfoTip>}
    </span>}
  </>;
}

/**
 * The change of each session around the day of publication, one line per report, with the median
 * and how many rose under them. Financial values and the footer come from the backend. A line
 * opens its candles and puts it among the paths.
 */
export function EarningsDaily({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const [, changeLink] = useLink();
  const [opened, setOpened] = useState<string | null>(null);
  const [view, setView] = useState<"table" | "grid">("table");
  const [all, setAll] = useState(false);
  const { result, chosen, selected, toggle } = study;
  const { daily, rows } = result;
  if (!daily || !rows.length) return null;
  const setRange = (value: string) => changeLink((previous) => {
    const next = new URLSearchParams(previous);
    next.set("daily_n", value);
    return next;
  }, { replace: true });
  const latest = [...rows].reverse();
  const shown = all ? latest : latest.slice(0, LATEST);
  const row = rows.find((item) => item.id === opened);
  const more = latest.length > LATEST && (
    <Button variant="ghost" size="control" className="mt-1" aria-expanded={all} onClick={() => setAll(!all)}>
      {all ? t("ui.events.daily.latest", { count: LATEST }) : t("ui.events.daily.all", { count: latest.length })}
    </Button>
  );
  return (
    <div data-testid="earnings-daily" className="flex min-w-0 flex-col *:flex-1">
      <Card id="e-daily" title={t("ui.events.daily.title")} info={t("ui.events.daily.method")} note={t("ui.events.daily.eastern_times")}
        actions={<>
          {rows.some(uncompared) && <EarningsDates verifySymbol={rows[0].ticker} verifySince={earliestAiDate(rows, rows[0].ticker)} />}
          <Segmented label={t("ui.events.daily.range")} value={String(daily.n)} onValue={setRange}
            options={RANGES.map((n) => ({ value: String(n), label: `±${n}` }))} />
          <Segmented label={t("ui.chart.view")} value={view} onValue={setView}
            options={(["table", "grid"] as const).map((value) => ({ value, label: t(`ui.events.daily.${value}`) }))} />
        </>}>
        {view === "grid" ? (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,20rem),1fr))] gap-block-x" data-testid="earnings-candle-grid">
            {latest.map((item) => <SmallCandle key={item.id} row={item} />)}
          </div>
        ) : <>
          <Table label={t("ui.events.daily.title")} data-testid="earnings-daily-table">
            <TableHeader>
              <TableRow>
                <TableHead name>{t("ui.events.dates.date")}</TableHead>
                <TableHead>{t("ui.events.dates.session")}</TableHead>
                {daily.summary.map(({ offset }) => (
                  <TableHead key={offset} numeric className={cn(!offset && "bg-accent pr-2")} title={offset ? undefined : t("ui.events.daily.zero_hint")}>
                    {offset ? axisOffset(offset) : t("ui.events.daily.zero")}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((item) => (
                <TableRow key={item.id} current={selected === item.id || chosen.includes(item.id)}>
                  <TableCell name>
                    <Button variant="link" size="control" aria-expanded={opened === item.id} aria-pressed={chosen.includes(item.id)}
                      onClick={() => { setOpened(opened === item.id ? null : item.id); toggle(item.id); }}
                      className="h-auto min-h-control flex-wrap justify-start gap-x-2 px-0 text-left font-medium">
                      {formatDay(item.date, { numeric: true })}<span className="font-normal text-muted-foreground">{fiscalLabel(item)}</span>
                    </Button>
                    <DateSource event={item} />
                  </TableCell>
                  <TableCell className="whitespace-nowrap"><Published row={item} /></TableCell>
                  {item.publication?.days.map((day) => (
                    <TableCell key={day.offset} numeric className={cn(!day.offset && "bg-accent pr-2", directionClass(day.value))}
                      title={t("ui.events.daily.tooltip", { date: day.date, open: formatPrice(day.open), close: formatPrice(day.close),
                        volume: formatCompact(day.volume), gap: pct(day.gap, 2), intraday: pct(day.intraday, 2) })}>
                      {pct(day.value, 2)}{day.provisional && <ProvisionalTag />}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
            <TableFooter>
              <TableRow>
                <TableCell name colSpan={2}>{t("ui.events.daily.footer")}</TableCell>
                {daily.summary.map((day) => (
                  <TableCell key={day.offset} numeric className={cn(!day.offset && "pr-2")}>
                    <span className={directionClass(day.median)}>{pct(day.median, 2)}</span>
                    <span className="block text-caption font-normal text-muted-foreground">{day.up} / {day.n}</span>
                  </TableCell>
                ))}
              </TableRow>
            </TableFooter>
          </Table>
          {more}
          {row && (
            <div data-testid="earnings-expanded-candle" className="mt-block-y">
              <Card plain level={3} title={`${row.ticker} · ${formatDay(row.date)} · ${publicationLabel(row)}`} note={t("ui.events.daily.eastern")}
                info={t("ui.events.daily.candle_legend")}>
                <EventKline row={row} publication height={260} />
              </Card>
            </div>
          )}
        </>}
      </Card>
    </div>
  );
}
