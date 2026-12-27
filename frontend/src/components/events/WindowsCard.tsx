import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { benchmarkName, distribution, pct } from "@/lib/analysis";
import { WINDOWS, windowFormula, windowLabel } from "@/lib/events";
import { boxRow, keyOf, useStatsColumns, useUpCount, type StatsRow } from "@/components/events/eventColumns";
import type { EventStudy } from "@/components/events/eventStudy";
import { BoxChart } from "@/components/ui/box-chart";
import { Card } from "@/components/ui/card";
import { DataList } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";
import { Segmented } from "@/components/ui/segmented";
import { Checkbox } from "@/components/ui/switch";

const VIEWS = ["chart", "table"] as const;

/** The four windows as box plots with every event on them, the market's beside them on demand. */
function WindowBoxes({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const count = useUpCount();
  const [compare, setCompare] = useState(false);
  const { result, benchmark, basis, selected, select } = study;
  const market = basis === "absolute" && benchmark ? benchmarkName(benchmark) : null;
  const groups = useMemo(() => WINDOWS.flatMap((key) => {
    const stats = result.summary[key];
    const note = t(basis === "absolute" ? "ui.events.windows.note" : "ui.events.windows.note_excess",
      { up: count(stats), mean: pct(distribution(stats, basis).mean) });
    return [
      boxRow(key, windowLabel(key, result.n), stats, key, result.rows, basis, stats.n ? note : undefined),
      ...(compare && market && stats.benchmark_box ? [{ key: `${key}:market`, name: market, stats: stats.benchmark_box }] : []),
    ];
  }), [result, basis, compare, market, t]); // eslint-disable-line react-hooks/exhaustive-deps
  return <>
    <BoxChart label={t("ui.events.windows.title", { ticker: result.symbol })} groups={groups} rowHeight={compare && market ? 48 : 76}
      selected={selected} onSelect={select} />
    {market && <Checkbox checked={compare} onChecked={setCompare} className="mt-1">{t("ui.events.show_benchmark", { benchmark: market })}</Checkbox>}
  </>;
}

/** How the price moved before, at the open of, on and after the first session able to react. */
export function WindowsCard({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const [view, setView] = useState<typeof VIEWS[number]>("chart");
  const { result, benchmark, sector, basis } = study;
  const title = t("ui.events.windows.title", { ticker: result.symbol });
  const shared = { first: t("ui.events.col.window"), benchmark, sector: !!sector, basis };
  const rows = useMemo((): StatsRow[] => WINDOWS.map((key) =>
    ({ key, label: windowLabel(key, result.n), stats: result.summary[key] })), [result]);
  const brief = useStatsColumns({ ...shared, brief: true });
  const all = useListColumns("events.windows", useStatsColumns(shared), true);
  return (
    <Card id="e-box" title={title}
      info={<span className="block space-y-1.5">
        <span className="block">{t("ui.events.box.legend")}</span>
        {WINDOWS.map((key) => <span key={key} className="block"><b>{windowLabel(key, result.n)}</b> {windowFormula(key)}</span>)}
      </span>}
      actions={<Segmented label={t("ui.chart.view")} value={view} onValue={setView}
        options={VIEWS.map((value) => ({ value, label: t(`ui.chart.view_${value}`) }))} />}
      zoom={<div className="space-y-4">
        <WindowBoxes study={study} />
        <div className="flex justify-end">{all.settings}</div>
        <DataList label={title} rows={rows} rowId={keyOf} columns={all.columns} dense height="page" />
      </div>}>
      {view === "chart" ? <WindowBoxes study={study} />
        : <DataList label={title} rows={rows} rowId={keyOf} columns={brief} dense height="page" />}
    </Card>
  );
}
