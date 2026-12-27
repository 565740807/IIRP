import { useMemo, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp, ArrowUpRight } from "lucide-react";
import i18n from "@/i18n";
import { EMPTY_DISTRIBUTION, monthDay, monthName, pct } from "@/lib/analysis";
import { BoxChart, type BoxRow } from "@/components/ui/box-chart";
import { Button } from "@/components/ui/button";
import { HeatGrid } from "@/components/ui/heat-grid";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDay, formatEt } from "@/lib/format";
import { rankedValue, rotationName, yearPlace, yearValue, type Rotation, type RotationDetail, type RotationLeader, type RotationRow } from "@/lib/rotation";
import { rotationAnalysisLink, type HeatMetric, type Level, type RankBasis } from "@/lib/sectorState";
import { heatCell, times } from "./rotationHeat";
import type { Choice } from "./RotationRanking";
import type { OpenCell } from "./RotationYears";

/** The change at which a month's ground is strongest. */
const FULL = 0.1;

/** "XLK · Tech": the ETF, then the sector's short name or the group's name. */
const labelOf = (level: Level, row: { id: string; etf: string }) => `${row.etf} · ${rotationName(level, row.id, true)}`;

/** Name of the period: a month, or the interval's month-days. */
export function rotationPeriodName(period: { month?: number | null; start_mmdd: string; end_mmdd: string }) {
  return period.month ? monthName(period.month) : `${monthDay(period.start_mmdd)} → ${monthDay(period.end_mmdd)}`;
}

/**
 * One sentence on the chosen period: the first and the last ETF by the ranked basis, with the
 * backend's median (or median excess) and up (or beat) count.
 */
export function rotationAnswer(data: Rotation, detail: RotationDetail, choice: Choice) {
  const period = rotationPeriodName(detail);
  const best = detail.rows.find((row) => row.id === detail.best);
  const worst = detail.rows.find((row) => row.id === detail.worst);
  if (!best?.stats) return i18n.t("ui.rotation.summary_empty", { period });
  const relative = choice.rank === "relative";
  return i18n.t(relative ? "ui.rotation.summary_relative" : "ui.rotation.summary", {
    period, years: data.years,
    best: labelOf(choice.level, best), best_value: pct(rankedValue(best.stats, choice.rank)),
    up: relative ? best.stats.beat : best.stats.up, n: relative ? best.stats.paired_n : best.stats.n,
    worst: worst ? labelOf(choice.level, worst) : "—",
    worst_value: worst?.stats ? pct(rankedValue(worst.stats, choice.rank)) : "—",
  });
}

/** This year against the past ones: who leads the period now, and who stands furthest above and
 * below its usual place in it. */
export function rotationFigures(data: Rotation, detail: RotationDetail, choice: Choice, choose: (id: string) => void) {
  const placed = detail.rows.flatMap((row) => { const place = yearPlace(row); return place ? [{ row, ...place }] : []; });
  if (!placed.length) return [];
  const year = data.current_year;
  const first = placed.reduce((a, b) => b.rank < a.rank ? b : a);
  const up = placed.reduce((a, b) => b.moved > a.moved ? b : a);
  const down = placed.reduce((a, b) => b.moved < a.moved ? b : a);
  const figure = (key: string, { row, rank, moved }: (typeof placed)[number]) => ({
    key, label: i18n.t(`ui.rotation.figure.${key}`, { year }),
    // A group's name is too long for a figure: its ETF, with the name behind the ⓘ.
    value: choice.level === "group" ? row.etf : rotationName(choice.level, row.id, true),
    info: choice.level === "group" ? rotationName(choice.level, row.id) : undefined,
    detail: key === "first" ? pct(yearValue(row.years.find((entry) => entry.current) ?? {}, choice.rank))
      : i18n.t("ui.rotation.figure.place", { rank, usual: row.rank, places: `${moved > 0 ? "▲" : "▼"}${Math.abs(moved)}` }),
    onSelect: () => choose(row.id),
  });
  return [figure("first", first), ...(up.moved > 0 ? [figure("up", up)] : []), ...(down.moved < 0 ? [figure("down", down)] : [])];
}

/** When and from what the ranks were computed, and what is missing. */
export function RotationFacts({ data }: { data: Rotation }) {
  const { t } = useTranslation();
  const missing = data.items.filter((item) => item.status === "no_prices").map((item) => item.etf);
  // The local history may begin within the first counted year; months before it have no value.
  const starts = data.items.map((item) => item.first_date).filter((day): day is string => day != null).sort();
  const late = starts.length > 0 && starts[0] > `${data.historical_years[0]}-01-31` ? starts[0] : null;
  return <>
    <span>{t("ui.rotation.years_span", { first: data.historical_years[0], last: data.historical_years.at(-1), current: data.current_year })}</span>
    <span>{t("ui.rotation.computed", { time: formatEt(data.computed_at), day: formatDay(data.cutoff_date) })}</span>
    {late && <span>{t("ui.rotation.local_start", { day: formatDay(late) })}</span>}
    {missing.length > 0 && <span className="text-warn">{t("ui.rotation.no_prices", { etfs: missing.join(", ") })}</span>}
    {data.benchmark_status !== "available" && <span className="text-warn">{t("ui.rotation.no_benchmark")}</span>}
  </>;
}

/**
 * Month × sector table: each cell is the median (or median excess) of the complete past years and
 * its rank that month, or the month's median activity or volume ratio. This month is underlined;
 * a month's name chooses it, a cell also opens that ETF's month year by year.
 */
export function RotationHeat({ data, choice, metric, selected, onSelect, onOpen }: {
  data: Rotation; choice: Choice; metric: HeatMetric; selected: number; onSelect: (month: number) => void;
  onOpen: (cell: OpenCell) => void;
}) {
  const { t } = useTranslation();
  const months = new Map(data.periods.map((period) => [period.key, period]));
  const center = metric === "activity" ? data.activity_center : data.volume_center;
  const chosen = data.periods.find((period) => period.month === selected)?.key ?? null;
  return <>
    <HeatGrid label={t(`ui.rotation.heat_title.${metric === "ranked" ? choice.rank : metric}`)} full={FULL} tall
      corner={t(`ui.sectors.level.${choice.level}`)} selected={chosen} onColumn={(key) => onSelect(months.get(key)!.month!)}
      columns={data.periods.map((period) => ({ key: period.key, name: monthName(period.month!, "short"), current: period.month === data.current_month,
        button: period.month === data.current_month ? { title: t("ui.rotation.this_month") } : undefined }))}
      rows={data.items.map((item) => ({ key: item.id,
        name: <span className="line-clamp-2 leading-tight text-foreground" title={rotationName(choice.level, item.id)}>{rotationName(choice.level, item.id, true)}</span>,
        note: <Link to={rotationAnalysisLink(item.etf, data.years, { month: selected })} title={t("ui.rotation.open_monthly", { etf: item.etf })}
          aria-label={t("ui.rotation.open_monthly", { etf: item.etf })}
          className="touch-hit inline-flex items-center gap-0.5 [--touch-hit-x:8px] [--touch-hit-y:13px] hover:text-foreground hover:underline">{item.etf}<ArrowUpRight className="size-3" /></Link> }))}
      cell={(row, column) => {
        const period = months.get(column.key)!;
        const cell = period.cells.find((entry) => entry.id === row.key);
        const { value, text, ground } = heatCell(data, cell, metric, choice.rank);
        const counted = metric === "ranked" ? cell?.n : cell?.[`${metric}_n`];
        const about = { name: rotationName(choice.level, row.key), month: monthName(period.month!) };
        return { text, ground, value: value == null || metric !== "ranked" ? null : Number(value),
          note: metric === "ranked" && cell?.rank != null ? <span className="text-foreground">#{cell.rank}</span> : undefined,
          title: !counted ? t("ui.rotation.cell_empty") : metric === "ranked"
            ? t("ui.rotation.cell_tip", { ...about, value: pct(value, 2), rank: cell!.rank ?? "—", total: data.items.length, up: cell!.up, n: cell!.n })
            : t("ui.rotation.ratio_tip", { ...about, value: text, n: counted }),
          button: { onClick: () => { onSelect(period.month!); onOpen({ id: row.key, month: period.month! }); },
            className: value == null ? undefined : "text-foreground" } };
      }} />
    {metric !== "ranked" && <p className="pt-1 text-caption text-muted-foreground" data-rotation-center>{t("ui.rotation.center", { value: times(center) })}</p>}
  </>;
}

/**
 * Rows with fewer complete years than asked: "XLC 8/10", or, when most rows share a shortfall (the
 * local history starts within the first year), that count once for the others.
 */
export function fewerYears(rows: RotationRow[]) {
  const counted = rows.filter((row) => row.stats).map((row) => ({ etf: row.etf, n: row.stats!.n, target: row.stats!.target_n }));
  if (!counted.some((row) => row.n < row.target)) return null;
  const tally = new Map<number, number>();
  for (const row of counted) tally.set(row.n, (tally.get(row.n) ?? 0) + 1);
  const common = [...tally.entries()].sort((a, b) => b[1] - a[1])[0][0];
  const target = counted[0].target;
  const listed = counted.filter((row) => row.n !== common && row.n < row.target).map((row) => `${row.etf} ${row.n}/${row.target}`).join(", ");
  if (common === target) return i18n.t("ui.rotation.fewer_years", { items: listed });
  return i18n.t(listed ? "ui.rotation.fewer_years_others" : "ui.rotation.fewer_years_all", { items: listed, n: common, target });
}

/** Each ETF's distribution of the chosen period over the complete past years, by rank. */
export function RotationBoxes({ title, detail, choice, selected, onSelect }: {
  title: string; detail: RotationDetail; choice: Choice; selected: string | null; onSelect: (id: string) => void;
}) {
  const groups = useMemo<BoxRow[]>(() => detail.rows
    .filter((row) => row.stats && row.rank != null)
    .sort((a, b) => (a.rank ?? 0) - (b.rank ?? 0))
    .map((row) => ({
      key: row.id, name: labelOf(choice.level, row),
      stats: choice.rank === "relative" ? row.stats!.benchmark_excess_box : { ...EMPTY_DISTRIBUTION, ...row.stats! },
      // Every point of a row has the row's name, so that a chosen row lights all of them.
      points: row.years.filter((entry) => entry.status === "complete" || entry.status === "in_progress").map((entry) => ({
        id: row.id, name: String(entry.year), value: yearValue(entry, choice.rank), current: entry.current,
      })),
    })), [detail.rows, choice.rank, choice.level]);
  return groups.length ? <BoxChart groups={groups} label={title} selected={selected} onSelect={onSelect} onGroup={onSelect} /> : null;
}

/** A year's first or last: the name on one line, the value under it. Industry groups' names are too
 * long for a month's column: they show their ETF, and the full name in the tip. */
function Leader({ leader, level, rank, up, etf }: {
  leader: RotationLeader | null | undefined; level: Level; rank: RankBasis; up: boolean; etf: string;
}) {
  const { t } = useTranslation();
  if (!leader) return <span className="text-muted-foreground">—</span>;
  const value = yearValue(leader, rank);
  const Icon = up ? ArrowUp : ArrowDown;
  return (
    <span className="block" title={`${t(up ? "ui.rotation.first" : "ui.rotation.last")}: ${etf} · ${rotationName(level, leader.id)} ${pct(value, 2)}`}>
      <span className="flex items-center gap-0.5"><Icon className="size-2.5 shrink-0 text-muted-foreground" aria-label={t(up ? "ui.rotation.first" : "ui.rotation.last")} />
        {level === "group" ? etf : rotationName(level, leader.id, true)}</span>
      <span className="pl-3"><SignedValue as="ratio" value={value} /></span>
    </span>
  );
}

/** Year × month: each cell names that month's first and last, so the actual order of rotation can
 * be read along a row. The current year comes first. */
export function RotationYearly({ title, data, choice, selected, onSelect }: {
  title: string; data: Rotation; choice: Choice; selected: number | null; onSelect: (month: number) => void;
}) {
  const { t } = useTranslation();
  const interval = data.kind === "interval";
  const etfs = useMemo(() => new Map(data.items.map((item) => [item.id, item.etf])), [data.items]);
  const leader = (found: RotationLeader | null | undefined, up: boolean): ReactNode =>
    <Leader leader={found} level={choice.level} rank={choice.rank} up={up} etf={etfs.get(found?.id ?? "") ?? ""} />;
  return (
    <Table label={title}>
      <TableHeader><TableRow>
        <TableHead name className="min-w-16">{t("ui.analysis.col.year")}</TableHead>
        {interval ? [true, false].map((up) => <TableHead key={String(up)}>{t(up ? "ui.rotation.first" : "ui.rotation.last")}</TableHead>)
          : data.periods.map((period) => <TableHead key={period.key} className="pl-2">
            <Button variant="ghost" size="control" aria-pressed={selected === period.month} onClick={() => onSelect(period.month!)}
              className="-ml-2 min-w-control px-2 text-caption font-normal aria-pressed:bg-accent aria-pressed:font-semibold">{monthName(period.month!, "short")}</Button></TableHead>)}
      </TableRow></TableHeader>
      <TableBody>{[...(data.periods[0]?.yearly ?? [])].reverse().map(({ year, current }) => <TableRow key={year}>
        <TableCell name className="min-w-16 align-top">{interval && data.cross_year ? `${year}–${String(year + 1).slice(2)}` : year}
          {current && <span className="block text-caption text-muted-foreground">{t("ui.rotation.not_counted")}</span>}</TableCell>
        {data.periods.flatMap((period) => {
          const entry = period.yearly.find((item) => item.year === year);
          const tip = entry?.start_date ? `${formatDay(entry.start_date, { year: true })} → ${formatDay(entry.end_date, { year: true })} · ${t("ui.rotation.participants", { count: entry.participants })}` : undefined;
          const parts = entry?.participants ? [leader(entry.first, true), leader(entry.last, false)] : interval ? ["—", "—"] : ["—"];
          const look = `align-top whitespace-nowrap ${entry?.in_progress ? "italic" : ""}`;
          return interval ? parts.map((part, place) => <TableCell key={`${period.key}-${place}`} title={tip} className={look}>{part}</TableCell>)
            : [<TableCell key={period.key} title={tip} className={`${look} pl-2 ${selected === period.month ? "bg-accent" : ""}`}>
              <span className="grid gap-1">{parts.map((part, place) => <span key={place}>{part}</span>)}</span></TableCell>];
        })}
      </TableRow>)}</TableBody>
    </Table>
  );
}
