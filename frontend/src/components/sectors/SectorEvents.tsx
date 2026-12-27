import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Cell } from "@/components/layout/cells";
import { StudyLayout } from "@/components/layout/study-layout";
import { SectionHead } from "@/components/shell/SectionHead";
import { Card } from "@/components/ui/card";
import { HeatGrid } from "@/components/ui/heat-grid";
import { Explain } from "@/components/ui/info";
import { ReadState } from "@/components/ui/read-state";
import { pct } from "@/lib/analysis";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { eventName, groupName } from "@/lib/calendarEvents";
import { formatDay } from "@/lib/format";
import { rotationName } from "@/lib/rotation";

type SectorEvents = Schemas["SectorCalendarEvents"];
type SectorEventCell = Schemas["SectorEventCell"];
/** The excess at which a cell's ground is strongest: two points. */
const FULL = 0.02;

/**
 * Calendar events by sector: each sector ETF's median excess over SPY in every calendar event
 * window, computed by the backend from the long-term daily store; this file only reads and draws.
 */
export function useSectorEvents() {
  return useQuery({
    queryKey: ["sector-calendar-events"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/sectors/calendar-events", { signal })),
    staleTime: 5 * 60 * 1000,
  });
}

/** The event for this ETF beside SPY, on the calendar events page. */
export const eventHref = (etf: string, event: string) =>
  `/analysis/calendar?tickers=${encodeURIComponent(`${etf},SPY`)}&event=${encodeURIComponent(event)}`;

/** One group of events: a row each, a column a sector. */
function Group({ data, group }: { data: SectorEvents; group: SectorEvents["groups"][number] }) {
  const { t } = useTranslation();
  const events = new Map(group.events.map((event) => [event.key, event.cells]));
  const places = new Map(data.items.map((item, place) => [item.id, place]));
  const tip = (cell: SectorEventCell, value: number, event: string, etf: string) => t("ui.sector_events.cell_tip", {
    event: eventName(event), etf, value: pct(value, 2), n: cell.n, beat: cell.beat, up: cell.up,
    first: cell.first_year, last: cell.last_year,
  }) + (cell.small_sample ? ` · ${t("ui.sector_events.small")}` : "");
  return <HeatGrid label={groupName(group.key)} corner={<span className="font-semibold text-foreground">{groupName(group.key)}</span>}
    full={FULL} least={60} names={176}
    columns={data.items.map((item) => ({ key: item.id, name: <span className="grid min-w-0 px-1 text-center leading-tight" title={rotationName("sector", item.id)}>
      <span className="text-foreground">{item.etf}</span><span className="truncate">{rotationName("sector", item.id, true)}</span></span> }))}
    rows={group.events.map((event) => ({ key: event.key, name: <span className="line-clamp-2 leading-tight text-foreground" title={eventName(event.key)}>{eventName(event.key)}</span> }))}
    cell={(row, column) => {
      const place = places.get(column.key)!;
      const cell = events.get(row.key)?.[place];
      if (!cell) return { text: "—", value: null };
      // A median that shows as 0.00% at two decimals is drawn as zero: no sign, no color.
      const shown = Math.abs(cell.median) < 0.00005 ? 0 : cell.median;
      return { text: pct(shown, 2), value: shown, open: cell.small_sample,
        title: tip(cell, shown, row.key, data.items[place].etf), to: eventHref(data.items[place].etf, row.key) };
    }} />;
}

/** The sectors page's calendar events tab: one row per event, one column per sector ETF. */
export function SectorCalendarEvents() {
  const { t } = useTranslation();
  const read = useSectorEvents();
  return <StudyLayout head={<SectionHead />}>
    <Cell span={12}><Card id="sector-events" title={t("ui.sector_events.title")} info={t("ui.sector_events.hint")}>
      <ReadState read={read} skeleton="chart">{(data) => {
        const late = data.items.filter((item) => item.comparable_from)
          .map((item) => t("ui.sector_events.from", { etf: item.etf, day: formatDay(item.comparable_from) }));
        return <>
          <p className="flex flex-wrap gap-x-3 gap-y-1 pb-3 text-caption text-muted-foreground">
            <span className="font-semibold text-foreground">{t("ui.sector_events.not_advice")}</span>
            <span>{t("ui.sector_events.span", { first: data.first_year, day: formatDay(data.cutoff_date) })}</span>
            {late.length > 0 && <span>{late.join("; ")}</span>}
            <span>{t("ui.sector_events.small_note")}</span>
            {data.benchmark_status !== "available" && <span className="text-warn">{t("ui.sector_events.no_benchmark")}</span>}
          </p>
          <div className="grid gap-4">{data.groups.map((group) => <Group key={group.key} data={data} group={group} />)}</div>
        </>;
      }}</ReadState>
    </Card></Cell>
    {/* The 11 sectors, whatever level the link keeps. */}
    <Cell span={12}><Explain summary={t("ui.sectors.scope")} /></Cell>
  </StudyLayout>;
}
