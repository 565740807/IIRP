import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import { Maximize2 } from "lucide-react";
import { tm } from "@/i18n";
import { formatDay } from "@/lib/format";
import { useMaySave } from "@/lib/access";
import { rememberAnalysis } from "@/lib/navigation";
import { ListLayout } from "@/components/layout/list-layout";
import { SectionHead } from "@/components/shell/SectionHead";
import { Button } from "@/components/ui/button";
import { FilterRow } from "@/components/ui/filter-row";
import { InfoTip } from "@/components/ui/info";
import { Input } from "@/components/ui/input";
import { useListColumns } from "@/components/ui/list-columns";
import { Notice } from "@/components/ui/notice";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { CalendarLargeView } from "@/components/calendar/CalendarDetail";
import { CalendarList, orderEvents, useCalendarColumns, useCalendarRoom } from "@/components/calendar/CalendarList";
import { CalendarPreview } from "@/components/calendar/CalendarPreview";
import {
  SORTS, differsFrom, eventName, saveCalendarConditions, savedCalendarConditions, sortOf, tickersOf,
  useCalendarOverview, type CalendarConditions, type Sort,
} from "@/lib/calendarEvents";

function Method() {
  const { t } = useTranslation();
  return (
    <InfoTip side="bottom" label={t("ui.analysis.calendar.method_label")}>
      {(["change", "vol", "amplitude", "years", "prices", "many"] as const).map((key) => (
        <p key={key}>{t(`ui.analysis.calendar.method.${key}`)}</p>
      ))}
    </InfoTip>
  );
}

/** A sort as the link writes it: the first one goes without. */
const written = (sort: Sort) => sort === SORTS[0] ? null : sort;

function updated(current: URLSearchParams, updates: Record<string, string | null>) {
  const next = new URLSearchParams(current);
  for (const [key, value] of Object.entries(updates)) {
    if (value == null) next.delete(key);
    else next.set(key, value);
  }
  return next;
}

/**
 * Calendar events: holidays, seasons and options expirations for a few codes kept long-term, by
 * what begins next or ranked in their groups by one code's figure, the chosen one beside them. The
 * codes, the order, the event and its large view are in the link.
 */
export function CalendarEventsPage() {
  const { t } = useTranslation();
  const [params, changeLink] = useLink();
  const tickers = tickersOf(params.get("tickers"));
  const sort = sortOf(params.get("sort"));
  const event = params.get("event");
  const full = event !== null && params.get("view") === "full";
  const read = useCalendarOverview(tickers);
  const overview = read.data;
  const available = overview?.symbols.filter((item) => item.status === "available").map((item) => item.symbol) ?? [];
  const by = available.includes(params.get("by") ?? "") ? params.get("by")! : available[0] ?? tickers[0];
  const codes = [by, ...available.filter((code) => code !== by)];
  const [draft, setDraft] = useState(tickers.join(", "));
  useEffect(() => setDraft(tickers.join(", ")), [params.get("tickers")]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => rememberAnalysis("calendar", params.toString()), [params]);

  const change = (updates: Record<string, string | null>, replace = true) =>
    changeLink((current) => updated(current, updates), { replace });
  // The reader's own choices are kept for "restore last conditions" (not a guest who cannot save).
  const maySave = useMaySave();
  const [saved, setSaved] = useState(savedCalendarConditions);
  const keep = (values: CalendarConditions) => {
    if (!maySave) return;
    saveCalendarConditions(values);
    setSaved(values);
  };
  const submit = (form: FormEvent) => {
    form.preventDefault();
    const chosen = tickersOf(draft);
    changeLink((current) => {
      keep({ tickers: chosen, sort: sortOf(current.get("sort")), by: null });
      return updated(current, { tickers: chosen.join(","), by: null });
    }, { replace: false });
  };
  const choose = (updates: { sort?: Sort; by?: string }) => changeLink((current) => {
    const next = {
      tickers: tickersOf(current.get("tickers")),
      sort: updates.sort ?? sortOf(current.get("sort")),
      by: updates.by ?? (current.get("by") || null),
    };
    keep(next);
    return updated(current, { sort: written(next.sort), by: next.by && next.by !== available[0] ? next.by : null });
  }, { replace: true });
  const restore = maySave && saved && overview && differsFrom(saved, { tickers, sort, by }) ? (
    <Button variant="outline" size="control" data-restore-conditions
      onClick={() => change({ tickers: saved.tickers.join(","), sort: written(saved.sort), by: saved.by }, false)}
      title={t("ui.analysis.restore_last_title", { tickers: saved.tickers.join(", ") })}>
      {t("ui.analysis.restore_last")}
    </Button>
  ) : null;

  const rows = useMemo(() => overview ? orderEvents(overview, sort, by) : [], [overview, sort, by]);
  const { box, wide } = useCalendarRoom(codes.length);
  const list = useListColumns("calendar", useCalendarColumns({ codes, by, sort, cutoff: overview?.cutoff_date, wide }));
  // Beside the list the first event stands until one is chosen. Where the preview is a sheet, the
  // link names the event only while the sheet is out, so Back and Escape put it away.
  const [last, setLast] = useState<string | null>(null);
  const selected = event ?? last ?? rows[0]?.key ?? null;
  const opened = useRef<string | null>(null);
  const [sheet, setSheet] = useState(true);
  const preview = usePreview({ open: sheet && event !== null && !full, onOpenChange: (open) => {
    setSheet(open);
    change({ event: open ? opened.current ?? selected : null, view: null }, !open);
  } });
  const pick = (key: string) => {
    setLast(key);
    if (preview.beside.current) change({ event: key });
  };
  const byCode = (symbol: string) => choose({ by: symbol });
  const notes = overview?.symbols.filter((item) => item.message) ?? [];

  return (
    <>
      <ListLayout
        head={<SectionHead time={overview && t("ui.analysis.calendar.through", { date: formatDay(overview.cutoff_date) })} />}
        notice={notes.length > 0 && notes.map((item) => (
          <div key={item.symbol} data-calendar-note={item.symbol} className="not-first:mt-2"><Notice title={item.symbol}>{tm(item.message)}</Notice></div>
        ))}
        filters={<FilterRow label={t("ui.analysis.calendar.sort_label")} count={overview && rows.length}
          search={<form onSubmit={submit} className="flex items-center gap-1.5" data-calendar-tickers>
            <Input id="calendar-tickers" aria-label={t("ui.analysis.calendar.tickers")} value={draft} onChange={(input) => setDraft(input.target.value)}
              title={t("ui.analysis.calendar.tickers_hint")} spellCheck={false} autoComplete="off" className="w-44 uppercase" />
            <Button type="submit" size="control" variant="secondary">{t("ui.analysis.calendar.apply")}</Button>
          </form>}
          primary={<div data-calendar-sort className="flex max-w-full min-w-0"><Segmented label={t("ui.analysis.calendar.sort_label")} value={sort}
            onValue={(value) => choose({ sort: value })} options={SORTS.map((value) => ({ value, label: t(`ui.analysis.calendar.sort.${value}`) }))} /></div>}
          facets={<>
            {available.length > 1 && <div data-calendar-by className="flex max-w-full min-w-0"><Segmented label={t("ui.analysis.calendar.by")} value={by}
              onValue={byCode} options={available.map((value) => ({ value, label: value }))} /></div>}
            {restore}
          </>}
          end={<><Method />{list.settings}</>} />}
        summary={<p className="flex flex-wrap gap-x-3 text-caption text-muted-foreground">
          <span>{t("ui.analysis.calendar.lead")}</span>
          <span>{t("ui.analysis.calendar.not_advice")}</span>
          {overview && sort === "next" && !rows.some((row) => row.next?.upcoming) && <span data-calendar-none>{t("ui.analysis.calendar.upcoming_none")}</span>}
        </p>}
        preview={<PreviewPane preview={preview} id={selected} label={selected ? eventName(selected) : t("ui.analysis.calendar.preview.none")}
          head={selected && <>
            <h2 className="mr-auto text-block font-semibold in-data-preview-sheet:hidden">{eventName(selected)}</h2>
            <Button variant="outline" size="control" data-calendar-full onClick={() => change({ event: selected, view: "full" }, false)}>
              <Maximize2 aria-hidden />{t("ui.analysis.calendar.preview.full")}</Button></>}>
          {(key) => <CalendarPreview event={key} tickers={tickers} symbol={by} onSymbol={byCode} />}
        </PreviewPane>}>
        <div ref={box} data-calendar-groups data-codes={overview && codes.join(",")} className="flex min-h-0 min-w-0 flex-1 flex-col">
          <ReadState read={read} skeleton="list">
            {() => <CalendarList rows={rows} sort={sort} columns={list.columns} selected={selected} onSelect={pick}
              onOpen={(row, how) => { opened.current = row.key; preview.show(row, how); }} />}
          </ReadState>
        </div>
      </ListLayout>
      <CalendarLargeView event={full ? event : null} tickers={tickers} symbol={by} onSymbol={byCode}
        onClose={() => change({ view: null })} />
    </>
  );
}
