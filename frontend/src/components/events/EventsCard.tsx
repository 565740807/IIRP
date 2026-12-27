import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { benchmarkName, pct } from "@/lib/analysis";
import {
  fiscalLabel, sessionLabel, windowFormula, windowLabel, WINDOWS, type EventRow, type WindowKey,
} from "@/lib/events";
import { formatDay } from "@/lib/format";
import { sortNumber } from "@/lib/tableSort";
import { ProvisionalTag } from "@/components/analysis/TodayLine";
import { AiNote, MajorTag, Timeline } from "@/components/events/EventBackground";
import { Change } from "@/components/events/eventColumns";
import type { EventStudy, EventView } from "@/components/events/eventStudy";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn, type ListSort } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";
import type { Preview } from "@/components/ui/preview-pane";
import { Segmented } from "@/components/ui/segmented";
import { Checkbox } from "@/components/ui/switch";
import { Tag } from "@/components/ui/tag";

type Column = ListColumn<EventRow>;
/** The name sorts by the date: the latest event, shown beside the list, comes first. */
const byDate: ListSort = { id: "name", desc: true };
const idOf = (row: EventRow) => row.id;
const windowOf = (sort: ListSort): WindowKey => WINDOWS.find((key) => key === sort.id) ?? "reaction";

/** One window of one event, the market and the sector under it; or what it still waits for. */
function WindowCell({ row, window, benchmark, sector }: { row: EventRow; window: WindowKey; benchmark: string | null; sector: string | null }) {
  const { t } = useTranslation();
  const value = row.windows[window];
  if (!value) return <>—</>;
  if (value.status === "pending") return <span className="text-caption text-muted-foreground">{t("ui.events.pending", { day: formatDay(value.end_date, { year: false }) })}</span>;
  if (value.status === "missing_price") return <span className="text-caption text-muted-foreground">{t("ui.events.missing_price")}</span>;
  return (
    <span className="block" title={`${formatDay(value.start_date, { year: true })} → ${formatDay(value.end_date, { year: true })}`}>
      <Change value={value.value} digits={2} />{value.status === "provisional" && <ProvisionalTag />}
      {benchmark && value.benchmark != null && <span className="block text-caption text-muted-foreground">{benchmarkName(benchmark)} {pct(value.benchmark, 2)}</span>}
      {sector && value.sector != null && <span className="block text-caption text-muted-foreground">{sector} {pct(value.sector, 2)}</span>}
    </span>
  );
}

/** An event's name with what is particular about it, and the box that puts it among the paths. */
function useNameColumn(study: EventStudy): Column {
  const { t } = useTranslation();
  const { chosen, toggle } = study;
  return useMemo(() => ({
    id: "name", head: t("ui.events.col.event"), min: 168, grow: 1.6, wrap: true, sort: (row) => row.date,
    cell: (row) => {
      const more = [row.fiscal_quarter ? null : formatDay(row.date), ...row.notes.map((note) => t(`ui.events.note.${note}`))].filter(Boolean);
      return (
        <span className="flex min-w-0 items-start gap-2">
          <Checkbox checked={chosen.includes(row.id)} onChecked={() => toggle(row.id)} className="shrink-0 touch-input:min-w-control touch-input:justify-center"
            aria-label={t("ui.events.paths.toggle", { name: row.name, date: formatDay(row.date) })} />
          <span className="min-w-0 self-center">
            <span className="flex flex-wrap items-center gap-x-1.5">
              <span className="font-medium">{row.name}</span>
              {row.uncertain && <Tag tone="doubt">{t("ui.events.preview.uncertain")}</Tag>}
            </span>
            <span className="block text-caption text-muted-foreground">
              {[fiscalLabel(row), ...more, tm(row.note)].filter(Boolean).join(" · ")}
            </span>
          </span>
        </span>
      );
    },
  }), [t, chosen]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** Fewer events than this are all among the three highest or lowest. */
const TINTED_FROM = 7;
const groundOf = (row: EventRow, sort: ListSort) => {
  const window = windowOf(sort);
  return row.ranks[`${window}_desc`] <= 3 ? "bg-up-soft" : row.ranks[`${window}_asc`] <= 3 ? "bg-down-soft" : "";
};

/**
 * Every event of the ticker as a list: its changes, the report against what was expected, or in
 * one line of time with the background. A line shows the event beside the list; its box puts it
 * among the paths.
 */
export function EventsCard({ study, preview, shown }: { study: EventStudy; preview: Preview; shown: string | null }) {
  const { t } = useTranslation();
  const { kind, result, benchmark, sector, mark, view, setView } = study;
  const [sort, setSort] = useState<ListSort>(byDate);
  const [expectSort, setExpectSort] = useState<ListSort>(byDate);
  const reported = kind === "earnings" && result.rows.some((row) => row.earnings);
  const views: EventView[] = ["changes", ...(reported ? ["expectations"] as const : []),
    ...(result.rows.some((row) => row.context.length) ? ["timeline"] as const : [])];
  const current = views.includes(view) ? view : "changes";
  const name = useNameColumn(study);
  const changes = useMemo((): Column[] => [
    name,
    { id: "rank", head: t("ui.analysis.col.rank"), min: 40, numeric: true, priority: 3,
      cell: (row) => row.ranks[`${windowOf(sort)}_${sort.id === windowOf(sort) && !sort.desc ? "asc" : "desc"}`] ?? "—" },
    ...(["reaction", "gap", "before", "after"] as const).map((key): Column => ({
      id: key, head: windowLabel(key, result.n), min: 104, numeric: true, priority: key === "reaction" ? 0 : 2, info: windowFormula(key),
      sort: (row) => sortNumber(row.windows[key]?.value),
      cell: (row) => <WindowCell row={row} window={key} benchmark={benchmark} sector={sector} />,
    })),
    { id: "date", head: t("ui.events.col.date"), min: 84, priority: 3, wrap: true, asc: true, sort: (row) => row.date,
      cell: (row) => <>{formatDay(row.date, { numeric: true })}<span className="block text-caption text-muted-foreground">{sessionLabel(row.session)}</span></> },
    ...(reported ? [{ id: "surprise", head: t("ui.events.col.surprise"), min: 96, numeric: true, priority: 3,
      sort: (row: EventRow) => sortNumber(row.expectations.eps_surprise),
      cell: (row: EventRow) => row.expectations.eps_surprise != null ? <Change value={row.expectations.eps_surprise} /> : "—" }] : []),
    { id: "r", head: t("ui.events.window.reaction"), label: t("ui.events.col.first_date"), min: 104, priority: 4, hidden: true, asc: true,
      sort: (row) => row.reaction_date, cell: (row) => formatDay(row.reaction_date, { numeric: true }) },
    { id: "context", head: t("ui.events.col.context"), min: 96, hidden: true, numeric: true, info: t("ui.events.context.column_tip"),
      sort: (row) => row.context.length,
      cell: (row) => row.context.length ? <>
        {t("ui.events.preview.context", { count: row.context.length })}{row.macro_events.length > 0 && <MajorTag className="ml-1" />}
      </> : "—" },
  ], [t, name, sort, result.n, benchmark, sector, reported]);
  const list = useListColumns("events.rows", changes);
  const expectations = useMemo((): Column[] => {
    const figure = (id: string, head: string, value: (row: EventRow) => number | null | undefined, digits: number): Column => ({
      id, head, min: 84, numeric: true, sort: (row) => value(row) ?? null,
      cell: (row) => value(row) == null ? "—" : new Intl.NumberFormat(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value(row)!) });
    const surprise = (id: string, value: (row: EventRow) => string | null | undefined, more?: (row: EventRow) => string | null): Column => ({
      id, head: t("ui.events.expect.surprise"), min: 104, numeric: true, priority: id === "eps_surprise" ? 0 : 2, sort: (row) => sortNumber(value(row)),
      cell: (row) => <>
        {value(row) != null ? <Change value={value(row)} /> : "—"}
        {more?.(row) && <span className="block text-caption text-muted-foreground">{more(row)}</span>}
      </> });
    return [
      { ...name, head: t("ui.events.col.quarter"), cell: (row) => <>
        <span className="flex flex-wrap items-center gap-x-1.5">
          <span className="font-medium">{fiscalLabel(row) || row.name}</span>
          {row.uncertain && <Tag tone="doubt">{t("ui.events.preview.uncertain")}</Tag>}
        </span>
        <span className="block text-caption text-muted-foreground tabular-nums">{formatDay(row.date)}</span>
      </>, min: 120, grow: 1 },
      figure("eps_actual", t("ui.events.expect.eps_actual"), (row) => row.earnings?.eps_actual, 2),
      figure("eps_estimate", t("ui.events.expect.eps_estimate"), (row) => row.earnings?.eps_estimate, 2),
      surprise("eps_surprise", (row) => row.expectations.eps_surprise, (row) => row.expectations.surprise_group === "no_data" ? null
        : t(`ui.events.group.surprise.${row.expectations.surprise_group}`)),
      { ...figure("revenue_actual", t("ui.events.expect.revenue_actual"), (row) => row.earnings?.revenue_actual, 0), priority: 2 },
      { ...figure("revenue_estimate", t("ui.events.expect.revenue_estimate"), (row) => row.earnings?.revenue_estimate, 0), priority: 3 },
      surprise("revenue_surprise", (row) => row.expectations.revenue_surprise),
      { id: "guidance", head: t("ui.events.expect.guidance"), min: 80, cell: (row) => row.earnings?.guidance ? t(`ui.events.group.guidance.${row.earnings.guidance}`) : "—" },
      { id: "reaction", head: t("ui.events.window.reaction"), min: 84, numeric: true, priority: 0, sort: (row) => sortNumber(row.windows.reaction?.value),
        cell: (row) => <Change value={row.windows.reaction?.value} digits={2} /> },
    ];
  }, [t, name]);
  const title = t("ui.events.detail_title", { ticker: result.symbol, count: result.event_count });
  const shared = { label: title, rows: result.rows, rowId: idOf, height: "fit" as const, selected: shown, onSelect: mark, onOpen: preview.show };
  return (
    <Card id="e-events" title={title} info={t("ui.events.detail_hint")} actions={<>
      {views.length > 1 && <Segmented label={t("ui.chart.view")} value={current} onValue={setView}
        options={views.map((value) => ({ value, label: t(`ui.events.view.${value}`) }))} />}
      {current === "changes" && list.settings}
    </>}>
      {current === "changes" ? (
        <DataList key="changes" {...shared} columns={list.columns} sort={sort} onSort={(next) => setSort(next ?? byDate)}
          rowClass={(row) => row.id === shown || result.rows.length < TINTED_FROM ? "" : groundOf(row, sort)} />
      ) : current === "expectations" ? <>
        <DataList key="expectations" {...shared} columns={expectations} sort={expectSort} onSort={(next) => setExpectSort(next ?? byDate)} />
        <p className="mt-2 text-caption text-muted-foreground">{t("ui.events.expect.units")} {t("ui.events.expect.source_note")}</p>
        <AiNote className="mt-1" />
      </> : <Timeline result={result} selected={shown} onSelect={(id) => { mark(id); preview.show(); }} />}
    </Card>
  );
}
