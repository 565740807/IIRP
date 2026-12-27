import { useMemo, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { distribution, pct } from "@/lib/analysis";
import { WINDOWS, windowLabel, type WindowKey } from "@/lib/events";
import { sortNumber } from "@/lib/tableSort";
import {
  boxRow, Change, groupings, groupsOf, keyOf, useStatsColumns, useUpCount, windowOptions,
  type Group, type GroupBy, type StatsRow,
} from "@/components/events/eventColumns";
import type { EventStudy } from "@/components/events/eventStudy";
import { SignedBars } from "@/components/ui/bars";
import { BoxChart } from "@/components/ui/box-chart";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn, type ListSort } from "@/components/ui/data-list";
import { LargeView } from "@/components/ui/large-view";
import { useListColumns } from "@/components/ui/list-columns";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { SignedValue } from "@/components/ui/signed-value";

const byMedian: ListSort = { id: "median", desc: true };

/** The points of each group, all their statistics in one window, and their medians in all four. */
function GroupDetails({ study, by, window, groups, name }: {
  study: EventStudy; by: GroupBy; window: WindowKey; groups: Group[]; name: string;
}) {
  const { t } = useTranslation();
  const count = useUpCount();
  const [sort, setSort] = useState<ListSort>(byMedian);
  const { result, benchmark, sector, basis, selected, select } = study;
  const rows = useMemo((): StatsRow[] => groups.map((group) =>
    ({ key: group.key, label: group.label, stats: group.summary[window], ranks: group.ranks })), [groups, window]);
  const boxes = useMemo(() => groups.map((group) =>
    boxRow(group.key, `${group.label} (${group.count})`, group.summary[window], window, group.rows, basis)), [groups, window, basis]);
  const list = useListColumns(`events.groups.${by}`, useStatsColumns({ first: name, benchmark, sector: !!sector, basis,
    ranked: by === "quarter" ? { window, sort } : undefined }), true);
  const across = useMemo((): ListColumn<Group>[] => [
    { id: "name", head: name, min: 110, wrap: true, cell: (group) => <span className="font-medium">{group.label}</span> },
    ...WINDOWS.map((key): ListColumn<Group> => ({
      id: key, head: windowLabel(key, result.n), min: 150, numeric: true, priority: 0,
      sort: (group) => sortNumber(distribution(group.summary[key], basis).median),
      cell: (group) => {
        const stats = distribution(group.summary[key], basis);
        return stats.n ? <>
          <Change value={stats.median} />
          <span className="block text-caption text-muted-foreground">N {stats.n} · {t("ui.events.group.cell", { up: count(group.summary[key]) })}</span>
        </> : "—";
      },
    })),
  ], [name, result.n, basis, t]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="space-y-4">
      <BoxChart label={`${name} · ${windowLabel(window, result.n)}`} groups={boxes} selected={selected} onSelect={select} />
      <div className="flex justify-end">{list.settings}</div>
      <DataList label={`${name} · ${windowLabel(window, result.n)}`} rows={rows} rowId={keyOf} columns={list.columns}
        dense height="page" sort={sort} onSort={(next) => setSort(next ?? byMedian)} />
      <Card plain level={3} title={t("ui.events.group.windows")}>
        <DataList label={t("ui.events.group.windows")} rows={groups} rowId={(group) => group.key} columns={across} height="page" />
      </Card>
    </div>
  );
}

/**
 * The events set apart by what the report brought (surprise, guidance), by fiscal quarter or by
 * ticker: the median of each group in the window chosen. A line opens the points and all windows.
 */
export function GroupsCard({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const count = useUpCount();
  const { result, results, basis } = study;
  const ways = groupings(result, results);
  // Reports without estimates or guidance say nothing apart: start with a way that does.
  const [chosen, setChosen] = useState(() => ways.find((way) =>
    (way !== "surprise" && way !== "guidance") || result.groups![way].some((group) => group.key !== "no_data" && group.event_count)));
  const [window, setWindow] = useState<WindowKey>("reaction");
  const [large, setLarge] = useState(false);
  const by: GroupBy | undefined = chosen && ways.includes(chosen) ? chosen : ways[0];
  const groups = useMemo(() => by ? groupsOf(by, result, results, (key) => t(`ui.events.group.${by}.${key}`)) : [],
    [by, result, results, t]);
  if (!by) return null;
  const whole = distribution(result.summary[window], basis);
  const name = t(`ui.events.group.by_${by}`);
  const title = t("ui.events.group.title", { ticker: result.symbol });
  const controls = <>
    {ways.length > 1 && <Segmented label={t("ui.events.group.by")} value={by} onValue={setChosen}
      options={ways.map((value) => ({ value, label: t(`ui.events.group.by_${value}`) }))} />}
    <Select aria-label={t("ui.events.col.window")} value={window} options={windowOptions(result.n)} onValue={setWindow} />
  </>;
  const threshold = by === "surprise" && (
    <p className="mt-2 text-caption text-muted-foreground">
      {t("ui.events.group.threshold", { threshold: pct(result.groups?.inline_threshold ?? "0.01", 0).replace(/^\+/, "") })}
    </p>
  );
  return (
    <Card id="e-groups" title={title} onZoom={() => setLarge(true)}>
      <div className="mb-2 flex flex-wrap items-center gap-2">{controls}</div>
      <SignedBars label={`${name} · ${windowLabel(window, result.n)}`} onPick={() => setLarge(true)}
        rows={groups.map(({ key, label, summary }) => ({ key, name: label, value: distribution(summary[window], basis).median,
          note: t("ui.events.group.cell", { up: count(summary[window]) }) }))} />
      {by !== "ticker" && !!whole.n && (
        <p className="mt-2 text-caption text-muted-foreground">
          <Trans t={t} i18nKey="ui.events.group.all" count={whole.n}
            values={{ median: pct(whole.median), up: count(result.summary[window]) }}
            components={{ tone: <SignedValue as="ratio" digits={1} value={whole.median} /> }} />
        </p>
      )}
      {threshold}
      <LargeView open={large} onOpenChange={setLarge} title={title} actions={controls}>
        <GroupDetails key={by} study={study} by={by} window={window} groups={groups} name={name} />
        {threshold}
      </LargeView>
    </Card>
  );
}
