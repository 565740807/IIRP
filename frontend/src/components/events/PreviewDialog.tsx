import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { LoaderCircle, TriangleAlert } from "lucide-react";
import { tm } from "@/i18n";
import { SESSIONS, earliestAiDate, fiscalLabel, sessionLabel, type EventItem, type EventKind } from "@/lib/events";
import { formatDay } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { InfoTip } from "@/components/ui/info";
import { LargeView } from "@/components/ui/large-view";
import { Select } from "@/components/ui/select";
import { Tag } from "@/components/ui/tag";
import { applyDraft } from "@/lib/earningsDraft";
import { DateSource, uncompared } from "@/components/events/DateSource";

type Session = EventItem["session"];
/** An event of the list with the session chosen here; ``verify``: the first of its ticker without an 8-K to compare. */
type Row = { id: string; index: number; source: EventItem; event: EventItem; changed: boolean; verify: boolean };

/** What was found around the event, on a tap or hover. */
function Background({ event }: { event: EventItem }) {
  const { t } = useTranslation();
  if (!event.context?.length) return <>—</>;
  return (
    <span className="inline-flex items-center gap-1">
      {t("ui.events.preview.context", { count: event.context.length })}
      <InfoTip>
        <ul className="space-y-1">
          {event.context.map((item, index) => <li key={index}>{formatDay(item.date)} · {item.title}</li>)}
        </ul>
      </InfoTip>
    </span>
  );
}

/** The columns; all of them stay in a narrow window, where the list scrolls sideways. */
function columnsOf(t: TFunction, { kind, since, onSession, onChecked }: {
  kind: EventKind; since: (ticker: string) => string | undefined;
  onSession?: (index: number, session: Session) => void; onChecked?: () => void;
}): ListColumn<Row>[] {
  const eps = ({ earnings }: EventItem) => earnings?.eps_actual != null || earnings?.eps_estimate != null
    ? t("ui.events.preview.eps", { actual: earnings?.eps_actual ?? "—", estimate: earnings?.eps_estimate ?? "—" }) : "—";
  return [
    { id: "place", head: "#", min: 22, grow: 0, cell: ({ index }) => <span className="text-muted-foreground tabular-nums">{index + 1}</span> },
    { id: "date", head: t("ui.events.dates.date"), min: 82, grow: 0, priority: 0, cell: ({ event }) => formatDay(event.date, { numeric: true }) },
    { id: "ticker", head: t("ui.analysis.col.ticker"), min: 56, grow: 0, priority: 0,
      cell: ({ event }) => <span className="font-semibold">{event.ticker}</span> },
    { id: "event", head: t("ui.events.col.event"), min: 150, grow: 2, priority: 0, wrap: true, cell: ({ event, verify }) => (
      <div className="space-y-0.5 [overflow-wrap:anywhere]">
        <p>
          {event.name}
          {kind === "earnings" && <span className="ml-1.5 text-caption text-muted-foreground">{fiscalLabel(event)}</span>}
          {event.uncertain && <Tag tone="doubt" className="ml-1.5"><TriangleAlert />{t("ui.events.preview.uncertain")}</Tag>}
        </p>
        {kind === "earnings" && <DateSource event={event} since={since(event.ticker)} onChecked={onChecked} verify={verify} />}
        {event.note && <p className="text-caption text-muted-foreground">{tm(event.note)}</p>}
      </div>
    ) },
    { id: "session", head: t("ui.events.col.session"), min: 150, grow: 0, priority: 0, cell: ({ event, index, changed }) =>
      onSession ? (
        <Select className="w-full" aria-label={t("ui.events.col.session")} data-changed={changed || undefined}
          value={event.session} options={SESSIONS.map((value) => ({ value, label: sessionLabel(value) }))}
          onValue={(session) => onSession(index, session)} />
      ) : sessionLabel(event.session) },
    { id: "reaction", head: t("ui.events.window.reaction"), min: 88, grow: 0, priority: 0, info: t("ui.events.preview.hint"),
      cell: ({ source, changed }) => changed ? t("ui.events.preview.after_save")
        : source.reaction_date ? formatDay(source.reaction_date, { numeric: true }) : "—" },
    ...(kind === "earnings" ? [{ id: "eps", head: t("ui.events.col.eps"), min: 116, grow: 0, priority: 0,
      cell: ({ event }: Row) => eps(event) }] : []),
    { id: "context", head: t("ui.events.col.context"), min: 72, grow: 0, priority: 0, cell: ({ event }) => <Background event={event} /> },
  ];
}

/** The events of a pasted list or a saved set; the session of each can be changed here. */
export function PreviewDialog({ kind, open, onOpenChange, title, events, saving, error, onSave, onChecked }: {
  kind: EventKind;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  events: EventItem[];
  saving?: boolean;
  error?: Error | null;
  onSave?: (events: EventItem[]) => void;
  onChecked?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [sessions, setSessions] = useState<Record<number, Session>>({});
  useEffect(() => setSessions({}), [events, open]);
  const rows = useMemo((): Row[] => {
    const asked = new Set<string>();
    return events.map((source, index) => {
      const session = sessions[index] ?? source.session;
      const verify = uncompared(source) && !asked.has(source.ticker);
      if (verify) asked.add(source.ticker);
      return { id: String(index), index, source, event: applyDraft(source, { session }), changed: session !== source.session, verify };
    });
  }, [events, sessions]);
  const changed = rows.filter((row) => row.changed).length;
  const editable = !!onSave;
  const columns = useMemo(() => columnsOf(t, {
    kind, onChecked, since: (ticker) => earliestAiDate(events, ticker),
    onSession: editable ? (index, session) => setSessions((now) => ({ ...now, [index]: session })) : undefined,
  }), [t, i18n.language, kind, events, editable, onChecked]);
  return (
    <LargeView open={open} onOpenChange={onOpenChange} title={title} keepOpen={changed > 0}>
      <div className="flex min-h-0 flex-1 flex-col gap-3">
        <div className="flex min-h-60 flex-1 [--list-ground:var(--popover)]">
          <DataList label={title} rows={rows} rowId={(row) => row.id} columns={columns} dense />
        </div>
        {events.some((event) => event.context?.length || event.earnings) && (
          <p className="text-caption text-muted-foreground">{t("ui.events.ai_unverified")}</p>
        )}
        {error && <p role="alert" className="text-table text-destructive">{error.message}</p>}
        {onSave && (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span role="status" className="mr-auto text-caption text-muted-foreground">
              {t("ui.events.preview.changed", { count: changed })}
            </span>
            <Button size="control" variant="secondary" onClick={() => onOpenChange(false)}>{t("ui.cancel")}</Button>
            <Button size="control" disabled={!changed || saving} onClick={() => onSave(rows.map((row) => row.event))}>
              {saving && <LoaderCircle className="motion-safe:animate-spin" />}
              {t("ui.events.preview.save")}
            </Button>
          </div>
        )}
      </div>
    </LargeView>
  );
}
