import { useId, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { FilterRow } from "@/components/ui/filter-row";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { analysisLinks, INTERVALS, LEVELS, MAX_ANALYSIS_ETFS, PERIODS, RANGES, VIEWS } from "@/lib/sectors";
import { Pick } from "./SectorList";
import type { Performance } from "./usePerformance";

/** The ETFs to analyze: those of the level on screen, then the ones picked on the other level. */
function Picks({ page }: { page: Performance }) {
  const { t } = useTranslation();
  const heading = useId();
  const { selected } = page.state;
  const elsewhere = selected.filter((etf) => !page.levelEtfs.includes(etf));
  const boxes = (etfs: readonly string[], label: string) => <div role="group" aria-label={label} className="grid grid-cols-3 gap-x-3">
    {etfs.map((etf) => <Pick key={etf} etf={etf} label={etf} selected={selected} toggle={page.toggle}>{etf}</Pick>)}
  </div>;
  return <Popover>
    <PopoverTrigger asChild>
      <Chip menu data-sector-picks label={t("ui.sectors.selected")} count={selected.length} changed={selected.length > 0} />
    </PopoverTrigger>
    <PopoverContent align="start" aria-labelledby={heading} className="space-y-2 rounded-control text-table">
      <p id={heading} className="text-caption text-muted-foreground">{t("ui.sectors.select")}</p>
      {boxes(page.levelEtfs, t("ui.sectors.select"))}
      {elsewhere.length > 0 && <>
        <p className="border-t pt-2 text-caption text-muted-foreground">{t("ui.sectors.selected_elsewhere")}</p>
        {boxes(elsewhere, t("ui.sectors.selected_elsewhere"))}
      </>}
      <Button variant="ghost" size="control" disabled={!selected.length}
        onClick={() => page.update({ selected: [], onlySelected: false })}>{t("ui.sectors.clear")}</Button>
    </PopoverContent>
  </Popover>;
}

/** The monthly and interval analysis of the picked ETFs, or of all on screen. */
function Analyze({ page }: { page: Performance }) {
  const { t } = useTranslation();
  const { selected } = page.state;
  const etfs = selected.length ? selected : page.levelEtfs;
  if (!etfs.length) return null;
  if (etfs.length > MAX_ANALYSIS_ETFS)
    return <span role="alert" className="text-warn">{t("ui.sectors.too_many", { count: etfs.length, max: MAX_ANALYSIS_ETFS })}</span>;
  const links = analysisLinks(etfs);
  return <span className="flex flex-wrap items-center gap-x-1">
    {t(selected.length ? "ui.sectors.analyze_selected" : "ui.sectors.analyze_all", { count: etfs.length })}
    {(["monthly", "interval"] as const).map((kind) => (
      <Button key={kind} asChild variant="ghost" size="control">
        <Link to={links[kind]} data-sector-analyze={kind}>{t(`ui.sectors.${kind}`)}</Link></Button>))}
  </span>;
}

/** Which level, how it is drawn, which ETFs are picked and what to do with them. */
export function PerformanceFilters({ page, settings }: {
  page: Performance;
  /** The column settings, while the list is a table. */
  settings?: ReactNode;
}) {
  const { t } = useTranslation();
  const { state, update } = page;
  const choice = <K extends "level" | "view" | "period" | "range" | "interval">(key: K, label: string,
    options: readonly (typeof state)[K][], onValue: (value: (typeof state)[K]) => void = (value) => update({ [key]: value })) =>
    <Segmented label={label} value={state[key] as string} onValue={(value) => onValue(value as (typeof state)[K])}
      options={options.map((value) => ({ value: value as string, label: t(`ui.sectors.${key}.${value}`) }))} />;
  return <FilterRow label={t("ui.sectors.filters")}
    primary={choice("level", t("ui.sectors.level_label"), LEVELS,
      (level) => update({ level, sector: null }, { push: true }))}
    facets={<>
      {page.grouped && <Select aria-label={t("ui.sectors.choose_sector")} value={state.sector ?? ""}
        onValue={(sector) => update({ sector: sector || null }, { push: true })}
        options={[{ value: "", label: t("ui.sectors.all_groups") },
          ...page.sectorIds.map((id) => ({ value: id, label: t(`ui.sectors.name.${id}`) }))]} />}
      {choice("view", t("ui.sectors.view_label"), VIEWS)}
      {state.view === "heatmap" && choice("period", t("ui.sectors.period_label"), PERIODS)}
      {state.view === "kline" && <>
        {choice("range", t("ui.sectors.range_label"), RANGES)}
        {choice("interval", t("ui.sectors.interval_label"), INTERVALS)}
      </>}
      <Picks page={page} />
      <Chip label={t("ui.sectors.only_selected")} pressed={state.onlySelected} disabled={!state.selected.length}
        onClick={() => update({ onlySelected: !state.onlySelected })} />
    </>}
    end={<><Analyze page={page} />{settings}</>} />;
}
