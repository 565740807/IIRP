import { useMemo, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TrendChart } from "@/components/ui/trend-chart";
import { SECTOR_VIEWS } from "@/features";
import { useGuestSources } from "@/lib/access";
import { eventName } from "@/lib/calendarEvents";
import { formatDay } from "@/lib/format";
import { sourceContext } from "@/lib/navigation";
import {
  PERIOD_FIELD, PERIODS, periodChange, RANGES, sectorSearch, useSavedSectorGroups, useSectorCandles,
  type SectorGroupItem, type SectorItem,
} from "@/lib/sectors";
import { DEFAULT_STATE } from "@/lib/sectorState";
import { useFold } from "@/lib/viewPrefs";
import { CoverageTag, groupOf } from "./GroupList";
import { INSIDER_DAYS, InsiderNetFacts, InsiderNetValue } from "./InsiderNet";
import { changeNumber } from "./PeriodChange";
import { eventHref, useSectorEvents } from "./SectorEvents";
import { Pick } from "./SectorList";
import { ChangeBasis, FetchMark, SinceNote } from "./SectorNotes";
import type { Performance } from "./usePerformance";

const Small = ({ children }: { children: ReactNode }) => <span className="block text-caption text-muted-foreground">{children}</span>;

/** An ETF's closes in the range the K-lines use, too. */
function Trend({ page, etf, name }: { page: Performance; etf: string; name: string }) {
  const { t } = useTranslation();
  const { state, update } = page;
  const read = useSectorCandles(state.range, "day", true, state.level, state.sector);
  const bars = useMemo(() => read.data?.items.find((item) => item.etf === etf)?.candles ?? [], [read.data, etf]);
  return <Card plain title={t("ui.sectors.trend")} actions={<Segmented label={t("ui.sectors.range_label")} value={state.range}
    onValue={(range) => update({ range })} options={RANGES.map((value) => ({ value, label: t(`ui.sectors.range_short.${value}`) }))} />}>
    <div className="flex h-44 flex-col">
      <ReadState read={read} skeleton="chart" fill empty={() => !bars.length && { title: t("ui.sectors.no_chart") }}>
        {() => <TrendChart bars={bars} label={`${name} · ${etf} · ${t(`ui.sectors.range.${state.range}`)}`} />}
      </ReadState>
    </div>
  </Card>;
}

/** Every period with the close it compares to and the server's rank among those on screen. */
function Periods({ item, of }: { item: SectorItem | SectorGroupItem; of: number }) {
  const { t } = useTranslation();
  const { periods, ranks } = item;
  if (!periods) return <p className="py-2 text-muted-foreground">{t("ui.sectors.data_pending")}</p>;
  return <FactList facts={PERIODS.map((period) => {
    const change = periodChange({ periods }, period);
    const rank = ranks?.[PERIOD_FIELD[period]];
    return { key: period,
      label: <>{t(`ui.sectors.period.${period}`)}
        <Small>{change.status === "available" ? change.start_date && t("ui.sectors.versus_close", { day: formatDay(change.start_date) })
          : t(`ui.sectors.status.${change.status}`)}</Small></>,
      value: <><SignedValue as="ratio" digits={2} value={changeNumber(change)} />
        {rank != null && <Small>{t("ui.sectors.rank_of", { rank, count: of })}</Small>}</> };
  })} />;
}

type EtfRow = { key: string; name: ReactNode; note?: ReactNode; etf: string | null; periods?: SectorItem["periods"] | null };

/** Groups or reference ETFs, as saved: nothing is asked for them here. */
function EtfTable({ label, rows }: { label: string; rows: readonly EtfRow[] }) {
  const { t } = useTranslation();
  const shown = ["today", "1m", "ytd"] as const;
  return <Table label={label}>
    <TableHeader><TableRow><TableHead name>{label}</TableHead>
      {shown.map((period) => <TableHead key={period} numeric>{t(`ui.sectors.period.${period}`)}</TableHead>)}</TableRow></TableHeader>
    <TableBody>{rows.map((row) => <TableRow key={row.key}>
      <TableCell name>{row.name}<Small>{row.etf ?? "—"}{row.note}</Small></TableCell>
      {shown.map((period) => <TableCell key={period} numeric>
        <SignedValue as="ratio" digits={1} value={row.periods ? changeNumber(periodChange({ periods: row.periods }, period)) : null} /></TableCell>)}
    </TableRow>)}</TableBody>
  </Table>;
}

function Groups({ sector, count }: { sector: string; count: number }) {
  const { t } = useTranslation();
  const read = useSavedSectorGroups(sector);
  return <Card plain title={t("ui.sectors.drill", { count })}
    more={{ to: `/sectors?${sectorSearch({ ...DEFAULT_STATE, level: "group", sector })}`, label: t("ui.sectors.level.group") }}>
    <ReadState read={read} skeleton="list">{(data) => <EtfTable label={t("ui.sectors.column.group")} rows={data.items.map((item) => ({
      key: item.id, name: t(`ui.sectors.group.${item.id}`), etf: item.etf ?? null, periods: item.periods,
    }))} />}</ReadState>
  </Card>;
}

/** The sector's median excess over SPY in each calendar event; read once it is unfolded. */
function Events({ sector, etf }: { sector: string; etf: string }) {
  const { t } = useTranslation();
  const read = useSectorEvents();
  return <ReadState read={read} skeleton="list">{(data) => {
    const place = data.items.findIndex((item) => item.id === sector);
    const rows = data.groups.flatMap((group) => group.events.flatMap((event) => {
      const cell = event.cells[place];
      return cell ? [{ key: event.key, cell }] : [];
    }));
    return <>
      <p className="text-caption text-muted-foreground">{t("ui.sector_events.not_advice")} {t("ui.sector_events.small_note")}</p>
      <Table label={t("ui.sector_events.title")}>
        <TableHeader><TableRow><TableHead name>{t("ui.sector_events.event")}</TableHead>
          <TableHead numeric>{t("ui.sectors.events_excess")}</TableHead><TableHead numeric>{t("ui.sectors.events_beat")}</TableHead></TableRow></TableHeader>
        <TableBody>{rows.map(({ key, cell }) => <TableRow key={key}>
          <TableCell name><Link to={eventHref(etf, key)}
            className="flex min-h-control items-center hover:underline">{eventName(key)}</Link></TableCell>
          <TableCell numeric><SignedValue as="ratio" digits={2} value={cell.median} />{cell.small_sample && "*"}</TableCell>
          <TableCell numeric>{cell.beat}/{cell.n}</TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </>;
  }}</ReadState>;
}

/** Folded until it is asked for, as this browser remembers. */
function EventsCard({ sector, etf }: { sector: string; etf: string }) {
  const { t } = useTranslation();
  const [open, toggle] = useFold("sectors.events", false);
  return <Card plain title={t("ui.sectors.events")} actions={<Button variant="ghost" size="control" aria-expanded={open}
    data-sector-events-toggle onClick={() => toggle()}>{t(open ? "ui.view.less" : "ui.view.show_section")}</Button>}>
    {open && <Events sector={sector} etf={etf} />}
  </Card>;
}

function Insider({ page, id, sector }: { page: Performance; id: string; sector?: string }) {
  const { t } = useTranslation();
  return <Card plain title={t("ui.sectors.column.insider", { count: INSIDER_DAYS })} info={t("ui.sectors.insider_rule", { count: INSIDER_DAYS })}>
    <ReadState read={page.insiderRead}>{(insider) => {
      const totals = (sector ? insider.groups : insider.sectors).find((row) => row.id === id);
      return <div className="space-y-0.5 text-table text-muted-foreground">
        <InsiderNetValue totals={totals} className="text-figure text-foreground" />
        <InsiderNetFacts totals={totals} data={insider} group={sector ? { sector } : undefined} />
      </div>;
    }}</ReadState>
  </Card>;
}

function Head({ page, name, etf, item, children }: {
  page: Performance; name: string; etf: string | null; item: SectorItem | SectorGroupItem; children?: ReactNode;
}) {
  const { t } = useTranslation();
  const today = item.periods?.today;
  return <div data-sector-preview={etf ?? ""}>
    <h2 className="text-block font-semibold">{name} <span className="font-normal text-muted-foreground">{etf}</span></h2>
    {children}
    {today && <p><SignedValue as="ratio" digits={2} value={changeNumber(today)} className="text-figure font-semibold" /></p>}
    {today && <div className="text-caption text-muted-foreground"><ChangeBasis change={today} period="today" />
      <SinceNote item={item} years={page.data?.history_years} /></div>}
    {etf && <Pick etf={etf} label={name} selected={page.state.selected} toggle={page.toggle}>{t("ui.sectors.pick")}</Pick>}
  </div>;
}

/** The ETF's own page, for the preview's head. */
export function useEtfLink() {
  const location = useLocation();
  return (etf: string) => ({ to: `/market/${encodeURIComponent(etf)}`, state: sourceContext(location) });
}

/** The chosen sector: its trend, every period, Insider trades, its groups, what features add, and events. */
export function SectorPreview({ page, id }: { page: Performance; id: string }) {
  const { t } = useTranslation();
  const views = useGuestSources(SECTOR_VIEWS);
  const item = page.data?.items.find((row) => row.id === id);
  if (!item) return null;
  const name = t(`ui.sectors.name.${id}`);
  return <>
    <Head page={page} name={name} etf={item.etf} item={item} />
    <Trend page={page} etf={item.etf} name={name} />
    <Card plain title={t("ui.sectors.periods")}><Periods item={item} of={page.data!.items.length} /></Card>
    <Insider page={page} id={id} />
    <Groups sector={id} count={item.groups} />
    {views.map(({ id: view, Preview }) => Preview && <Preview key={view} sector={id} />)}
    <EventsCard sector={id} etf={item.etf} />
  </>;
}

/** The chosen industry group: how its ETF covers it, its trend and periods, Insider trades, its other ETFs. */
export function GroupPreview({ page, row }: { page: Performance; row: string }) {
  const { t } = useTranslation();
  const item = page.groupData?.items.find((group) => group.id === groupOf(row));
  if (!item) return null;
  const name = t(`ui.sectors.group.${item.id}`);
  const etf = item.etf ?? null;
  return <>
    <Head page={page} name={name} etf={etf} item={item}>
      <p className="flex flex-wrap items-center gap-1.5 py-1 text-caption text-muted-foreground">
        {t(`ui.sectors.name.${item.sector}`)} <CoverageTag coverage={item.coverage} same={item.same_as_sector} />
        <FetchMark fetch={item.fetch} /></p>
      <p className="text-caption text-muted-foreground">{t(`ui.sectors.coverage_rule.${item.coverage}`)}</p>
    </Head>
    {etf && <Trend page={page} etf={etf} name={name} />}
    <Card plain title={t("ui.sectors.periods")}>
      <Periods item={item} of={page.groupData!.items.filter((group) => group.ranks?.today != null).length} /></Card>
    <Insider page={page} id={item.id} sector={item.sector} />
    {item.alternates.length > 0 && <Card plain title={t("ui.sectors.reference_etfs")}>
      <EtfTable label={t("ui.sectors.column.etf")} rows={item.alternates.map((other) => {
        const note = t(`ui.sectors.etf_note.${other.etf}`, { defaultValue: "" });
        return { key: other.etf, name: other.etf, etf: note || t("ui.sectors.reference_row"), periods: other.periods };
      })} /></Card>}
  </>;
}
