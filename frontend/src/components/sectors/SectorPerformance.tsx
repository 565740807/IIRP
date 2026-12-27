import { useMemo } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { ListLayout } from "@/components/layout/list-layout";
import { TodayBasis } from "@/components/home/SectorBasis";
import { SectionHead } from "@/components/shell/SectionHead";
import { Explain } from "@/components/ui/info";
import { PreviewPane } from "@/components/ui/preview-pane";
import { ReadState } from "@/components/ui/read-state";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { RefreshError } from "@/components/ui/states";
import { formatDay, formatEt } from "@/lib/format";
import { rankedGroups, useSectorCandles } from "@/lib/sectors";
import { GroupList, groupOf, useGroupColumns, useGroupRows } from "./GroupList";
import { PerformanceFilters } from "./PerformanceFilters";
import { SectorCharts } from "./SectorCharts";
import { SectorHeatmap } from "./SectorHeatmap";
import { SectorList, useSectorColumns, type ListState } from "./SectorList";
import { FetchProgress } from "./SectorNotes";
import { GroupPreview, SectorPreview, useEtfLink } from "./SectorPreview";
import { usePerformance, type Performance } from "./usePerformance";

const NONE: never[] = [];

/** When the prices are from, how far the periods reach, and what is on its way or failed. */
function Status({ page }: { page: Performance }) {
  const { t } = useTranslation();
  const shown = page.grouped ? page.groupData : page.data;
  return <div role="status" data-sector-status
    className="flex min-h-lh flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-foreground">
    {!shown ? !page.read.error && <Skeleton className="h-3 w-48" /> : <>
      <TodayBasis data={shown} />
      <span>{t("ui.sectors.periods_through", { day: formatDay(shown.last_completed_session) })}</span>
      {page.pending > 0 && <span className="inline-flex items-center gap-1.5">
        <LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden />{t("ui.sectors.fetching", { count: page.pending })}</span>}
      <span>{t("ui.sectors.read_at", { time: formatEt(shown.as_of) })}</span>
      {page.late && !page.read.error && <RefreshError error={page.late} className="text-destructive" />}
    </>}
  </div>;
}

/** What is on the page and how its numbers come about, on one line that opens. */
function Rules({ page }: { page: Performance }) {
  const { t } = useTranslation();
  const { view } = page.state;
  return <Explain summary={t(page.grouped ? "ui.sectors.group_scope" : "ui.sectors.scope")}>
    {view === "heatmap" && <p>{t("ui.sectors.heatmap_rule")}</p>}
    {page.grouped && <p>{t("ui.sectors.group_method")}</p>}
    <p>{t("ui.sectors.method")}</p>
  </Explain>;
}

/**
 * The eleven S&P 500 sectors, or their industry groups, as a list, a heatmap or stacked K-lines,
 * and the chosen one beside them. Every choice but the chosen row lives in the address.
 */
export function SectorPerformance() {
  const { t } = useTranslation();
  const page = usePerformance();
  const { state, grouped, groupItems, sectors, insider, toggle, drill, choose, preview } = page;
  const historyYears = (grouped ? page.groupData : page.data)?.history_years ?? 0;
  const { selected, onlySelected } = state;
  const sectorColumns = useSectorColumns({ items: sectors, sort: page.sort, historyYears, selected, toggle, drill, insider });
  const { rows, fold } = useGroupRows({ items: groupItems, sort: state.sort, desc: state.desc, selected, onlySelected, insider });
  const groupColumns = useGroupColumns({ items: groupItems, historyYears, selected, toggle, onlySelected,
    showSector: !state.sector, insider, fold });
  const priced = useMemo(() => rankedGroups(groupItems), [groupItems]);
  const candles = useSectorCandles(state.range, state.interval, state.view === "kline", state.level, state.sector);

  // Without a choice, or with one no longer listed, the first row of the list as it is ordered.
  const ids: readonly string[] = grouped ? rows.map((row) => row.key) : sectorColumns.rows.map((item) => item.id);
  const chosen = page.choice && ids.includes(page.choice) ? page.choice : ids[0] ?? null;
  const list: ListState = { sort: page.sort, setSort: page.setSort, chosen, choose, preview };
  const pick = (id: string) => { choose(id); preview.show(); };
  const name = useMemo(() => (id: string) => t(grouped ? `ui.sectors.group.${id}` : `ui.sectors.name.${id}`), [t, grouped]);
  const link = useEtfLink();
  const etf = grouped ? groupItems.find((item) => item.id === groupOf(chosen))?.etf : sectors.find((item) => item.id === chosen)?.etf;
  const fetches = grouped ? (page.groupData?.items ?? NONE).flatMap((item) =>
    [...(item.etf ? [{ etf: item.etf, fetch: item.fetch }] : []), ...item.alternates]) : NONE;

  return (
    <ListLayout head={<SectionHead />}
      filters={<PerformanceFilters page={page}
        settings={state.view === "table" && (grouped ? groupColumns.settings : sectorColumns.settings)} />}
      summary={<div className="space-y-1">
        <Status page={page} />
        {fetches.length > 0 && <FetchProgress rows={fetches} />}
        {state.view === "kline" && candles.data && <p className="text-caption text-muted-foreground">
          {t("ui.sectors.chart_rule", { start: formatDay(candles.data.start_date, { year: true }), end: formatDay(candles.data.end_date, { year: true }) })}</p>}
        <Rules page={page} />
      </div>}
      preview={<PreviewPane preview={preview} id={grouped ? groupOf(chosen) : chosen} label={t("ui.sectors.preview")}
        head={etf && <Button asChild variant="outline" size="control"><Link {...link(etf)} data-sector-open>{t("ui.sectors.open", { etf })}</Link></Button>}>
        {(id) => grouped ? <GroupPreview page={page} row={id} /> : <SectorPreview page={page} id={id} />}
      </PreviewPane>}>
      {/* A level or a drawing comes in afresh, so nothing of the last one shows under its name. */}
      <div key={`${state.level}-${state.sector ?? ""}-${state.view}`}
        className="flex min-h-0 flex-1 animate-in flex-col duration-page ease-settle fade-in-0" data-sector-view={state.view}>
        <ReadState<unknown> read={page.read} skeleton="list" fill>
          {() => state.view === "table" ? grouped ? <GroupList rows={rows} columns={groupColumns.columns} state={list} />
            : <SectorList items={sectorColumns.rows} columns={sectorColumns.columns} state={list} />
            : state.view === "heatmap" ? <SectorHeatmap items={grouped ? priced : sectors} period={state.period} name={name}
              label={t(`ui.sectors.level.${state.level}`)} chosen={groupOf(chosen)} onSelect={pick} />
              : <SectorCharts items={grouped ? priced : sectors} read={candles} name={name} chosen={groupOf(chosen)} onSelect={pick} />}
        </ReadState>
      </div>
    </ListLayout>
  );
}
