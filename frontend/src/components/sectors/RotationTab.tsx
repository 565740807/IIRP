import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { TodayLine } from "@/components/analysis/TodayLine";
import { MonthDay } from "@/components/analysis/Conditions";
import { Cell } from "@/components/layout/cells";
import { StudyLayout } from "@/components/layout/study-layout";
import { SectionHead } from "@/components/shell/SectionHead";
import { Card } from "@/components/ui/card";
import { Conclusion } from "@/components/ui/conclusion";
import { FilterRow } from "@/components/ui/filter-row";
import { Explain } from "@/components/ui/info";
import { PageContents } from "@/components/ui/page-contents";
import { Skeleton } from "@/components/ui/skeleton";
import { ReadState } from "@/components/ui/read-state";
import { Segmented, SegmentedLinks } from "@/components/ui/segmented";
import { RefreshError, RetryButton } from "@/components/ui/states";
import { useRotation, useRotationToday, type Rotation } from "@/lib/rotation";
import { LEVELS, RANK_BASES, ROTATION_YEARS, sectorSearch, type RotationYears, type SectorState } from "@/lib/sectorState";
import { useIncludeToday } from "@/lib/viewPrefs";
import { HEAT_CHOICES, heatChoice, type HeatChoice } from "./rotationHeat";
import { fewerYears, RotationBoxes, rotationAnswer, RotationFacts, rotationFigures, RotationHeat, rotationPeriodName, RotationYearly } from "./Rotation";
import { RotationRanking, type Choice } from "./RotationRanking";
import { RotationYears as YearsView, type OpenCell } from "./RotationYears";
import { useSectorState } from "./usePerformance";

const NONE: never[] = [];
type Update = (changes: Partial<SectorState>) => void;
const KINDS = ["rotation", "interval"] as const;

/** Months or an interval, of which ETFs, by what and over how many years. */
function Conditions({ state, update }: { state: SectorState; update: Update }) {
  const { t } = useTranslation();
  const interval = state.tab === "interval";
  const show = (choice: HeatChoice) => update(choice === "change" ? { heat: "ranked", rank: "absolute" }
    : choice === "excess" ? { heat: "ranked", rank: "relative" } : { heat: choice });
  return <FilterRow label={t("ui.rotation.conditions")}
    lead={<SegmentedLinks label={t("ui.rotation.kind_label")} value={interval ? "interval" : "rotation"}
      options={KINDS.map((tab) => ({ value: tab, label: t(`ui.rotation.kind.${tab}`), to: `/sectors?${sectorSearch({ ...state, tab })}` }))} />}
    primary={<Segmented label={t("ui.sectors.level_label")} value={state.level} onValue={(level) => update({ level, sector: null })}
      options={LEVELS.map((value) => ({ value, label: t(`ui.sectors.level.${value}`) }))} />}
    facets={<>
      {/* What the month table shows; the first two also rank everything on the page. */}
      {interval ? <Segmented label={t("ui.rotation.rank_label")} value={state.rank} onValue={(rank) => update({ rank })}
        options={RANK_BASES.map((value) => ({ value, label: t(`ui.rotation.rank.${value}`) }))} />
        : <Segmented label={t("ui.rotation.heat_label")} value={heatChoice(state.heat, state.rank)} onValue={show}
          options={HEAT_CHOICES.map((value) => ({ value, label: t(`ui.rotation.heat.${value}`) }))} />}
      <Segmented label={t("ui.rotation.years_label")} value={String(state.years)} onValue={(years) => update({ years: Number(years) as RotationYears })}
        options={ROTATION_YEARS.map((years) => ({ value: String(years), label: t("ui.rotation.years", { count: years }) }))} />
      {interval && <span className="flex flex-wrap items-center gap-2">
        <MonthDay value={state.start} label={t("ui.analysis.form.start")} onChange={(start) => { if (start !== state.end) update({ start }); }} />
        <span aria-hidden>→</span>
        <MonthDay value={state.end} label={t("ui.analysis.form.end")} onChange={(end) => { if (end !== state.start) update({ end }); }} />
        {state.end < state.start && <span className="text-caption text-muted-foreground">{t("ui.analysis.form.cross_year")}</span>}
      </span>}
    </>} />;
}

/**
 * The monthly rotation (every month, one shown in full) and that of one interval. Ranks, statistics
 * and leaders are computed by the backend from the long-term daily store; switching anything here
 * never fetches prices.
 */
export function RotationTab() {
  const { t } = useTranslation();
  const [state, update] = useSectorState(NONE, NONE);
  const interval = state.tab === "interval";
  const asked = { level: state.level, rank: state.rank, years: state.years };
  const shown = { ...asked, month: interval ? null : state.month,
    interval: interval ? { start: state.start, end: state.end } : null };
  const query = useRotation(shown);
  const [withToday, setWithToday] = useIncludeToday();
  const [opened, setOpened] = useState<OpenCell | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const today = useRotationToday(shown, query.data, withToday);
  // With today included, the ranks with today's provisional bar; until those are ready (or
  // when they cannot be), the saved ranks with the today line saying why.
  const current = withToday && query.data?.today?.status === "excluded" ? today.data : undefined;
  const loaded = !query.data || !current ? query.data
    : current.today?.status === "included" ? current : { ...query.data, today: current.today };
  // A failed read of another month keeps the last table of this level and tab on screen, so the
  // year view can say what failed and offer a retry; the line over the answer says it too.
  const [kept, setKept] = useState<Rotation>();
  useEffect(() => { if (query.data) setKept(query.data); }, [query.data]);
  const same = kept?.level === asked.level && kept?.kind === (interval ? "interval" : "monthly");
  const data = loaded ?? (query.error && same ? kept : undefined);
  const detail = data?.periods.length ? data.detail : null;
  // The table on screen names the basis it was ranked by, not one still loading or failed.
  const choice: Choice = { ...asked, rank: data?.rank_by ?? asked.rank };
  const head = { head: <SectionHead />, filters: <Conditions state={state} update={update} /> };
  const rules = <Cell span={12}><Explain summary={t(state.level === "group" ? "ui.sectors.group_scope" : "ui.sectors.scope")}>
    <p>{t("ui.rotation.method")}</p></Explain></Cell>;
  // While it is read, the answer and the bar below it keep their room, so the blocks stay in place.
  if (!data || !detail) return <StudyLayout {...head}
    answer={query.isPending && <Skeleton className="h-[166px] w-full" />}>
    <Cell span={12}><Card title={t("ui.nav.tab.sectors_rotation")}>
      <ReadState read={{ ...query, data }} skeleton="chart" empty={() => ({ title: t("ui.rotation.empty") })}>{() => null}</ReadState></Card></Cell>
    {!query.isPending && rules}
  </StudyLayout>;

  const month = state.month ?? data.current_month;
  const period = rotationPeriodName(detail);
  const mark = (id: string) => setSelected((old) => old === id ? null : id);
  const choose = (next: number) => update({ month: next });
  const metric = state.heat;
  const boxTitle = t("ui.rotation.box_title", { period });
  const yearlyTitle = t("ui.rotation.yearly_title");
  const ranking = <RotationRanking data={data} detail={detail} choice={choice} title={t("ui.rotation.ranking_title", { period })}
    updating={query.isFetching} note={fewerYears(detail.rows)} selected={selected} onSelect={mark} />;
  const boxes = <Card id="r-box" title={boxTitle} info={t(`ui.rotation.box_hint.${choice.rank}`)}>
    <RotationBoxes title={boxTitle} detail={detail} choice={choice} selected={selected} onSelect={mark} /></Card>;
  const yearly = <Card id="r-yearly" title={yearlyTitle} info={t(`ui.rotation.yearly_hint.${choice.rank}`)}>
    <RotationYearly title={yearlyTitle} data={data} choice={choice} selected={interval ? null : month} onSelect={choose} /></Card>;
  return (
    <StudyLayout {...head}
      notice={query.error && <p role="status" className="flex flex-wrap items-center gap-2 text-caption">
        <RefreshError error={query.error} className="text-destructive" />
        <RetryButton size="control" retry={() => void query.refetch()} retrying={query.isFetching} /></p>}
      answer={<div id="r-summary">
        <Conclusion id={`${detail.key}-${choice.rank}-${choice.level}`} figures={rotationFigures(data, detail, choice, mark)}
          note={<RotationFacts data={data} />}>{rotationAnswer(data, detail, choice)}</Conclusion>
        <TodayLine compact today={data.today} on={withToday} onChange={setWithToday} refreshing={!!current?.refreshing} />
      </div>}
      bar={<PageContents className="static mx-0 border-0 bg-transparent p-0 backdrop-blur-none" items={[
        { id: "r-summary", label: t("ui.analysis.toc.summary") },
        ...(!interval ? [{ id: "r-heat", label: t("ui.analysis.toc.heat") }] : []),
        { id: "r-ranking", label: t("ui.analysis.toc.ranking") }, { id: "r-box", label: t("ui.analysis.toc.box") },
        { id: "r-yearly", label: t("ui.rotation.toc.yearly") },
      ]} />}>
      {interval ? <>
        <Cell span={7}>{ranking}</Cell>
        <Cell span={5}>{boxes}</Cell>
        <Cell span={12}>{yearly}</Cell>
      </> : <>
        <Cell span={8} mid={12}><Card id="r-heat" title={t(`ui.rotation.heat_title.${metric === "ranked" ? choice.rank : metric}`)} updating={query.isFetching}
          info={t(metric === "ranked" ? "ui.rotation.heat_hint" : `ui.rotation.heat_hint_${metric}`)}>
          <RotationHeat data={data} choice={choice} metric={metric} selected={month} onSelect={choose} onOpen={setOpened} /></Card></Cell>
        <Cell span={4} mid={12}>{ranking}</Cell>
        <Cell span={12} huge={4}>{boxes}</Cell>
        <Cell span={12} huge={8}>{yearly}</Cell>
      </>}
      {rules}
      {!interval && <YearsView data={data} level={choice.level} open={opened} onClose={() => setOpened(null)} read={query} />}
    </StudyLayout>
  );
}
