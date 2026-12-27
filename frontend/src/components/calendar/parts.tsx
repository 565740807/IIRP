import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { FEATURES } from "@/features";
import { groupNote, eventWindow, windowEnds, type CalendarDetail, type CalendarNext } from "@/lib/calendarEvents";
import { SignedValue } from "@/components/ui/signed-value";
import { Tag } from "@/components/ui/tag";

/** Fewer than 10 windows: a neutral tag, no up or down color. */
export function SmallSample() {
  const { t } = useTranslation();
  return <Tag data-small-sample title={t("ui.analysis.calendar.small_tip")}>{t("ui.analysis.calendar.small")}</Tag>;
}

export const Signed = ({ value }: { value: number | null | undefined }) => <SignedValue as="ratio" digits={2} value={value} />;

/** "Dec 22 – Dec 30" and when it begins: running (with its change so far), today, or in how many days. */
export function NextWindow({ next, cutoff, change }: {
  next: CalendarNext | null | undefined;
  /** The data's last day: a window beginning more than a year after it shows its years. */
  cutoff: string | null | undefined;
  /** A running window's change so far. */
  change?: number | null;
}) {
  const { t } = useTranslation();
  if (!next) return <span className="text-muted-foreground">—</span>;
  const [start, end] = windowEnds(next, cutoff);
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-1.5">
      {/* A narrow column breaks the span after the dash, never inside a date. */}
      <span className="tabular-nums" data-window-span>
        <span className="whitespace-nowrap" data-window-end>{`${start} –`}</span>{" "}
        <span className="whitespace-nowrap" data-window-end>{end}</span>
      </span>
      {next.running ? <Tag tone="strong">{t("ui.analysis.calendar.running")}</Tag>
        : next.upcoming && (next.starts_in_days === 0
          ? <span className="font-medium">{t("ui.analysis.calendar.starts_today")}</span>
          : <span className="text-muted-foreground">{t("ui.analysis.calendar.in_days", { days: next.starts_in_days })}</span>)}
      {next.running && change != null && <Signed value={change} />}
    </span>
  );
}

/** The installed features' pages on the same event. */
const linksOf = (key: string) => FEATURES.flatMap((feature) => feature.calendarLinks?.[key] ?? []);
const link = "inline-flex min-h-control min-w-control items-center underline underline-offset-2";

/** An event's rule, its next window and where to read on. */
export function EventFacts({ detail }: { detail: CalendarDetail }) {
  const { t } = useTranslation();
  const { event } = detail;
  const note = groupNote(event.group);
  return (
    <div className="space-y-0.5 text-caption text-muted-foreground">
      <p>{eventWindow(event.key)}{note && <> · {note}</>}</p>
      <p>{t("ui.analysis.calendar.detail.next")}<NextWindow next={event.next} cutoff={detail.cutoff_date} /></p>
      <p className="flex flex-wrap items-center gap-x-3">
        <span>{t("ui.analysis.calendar.not_advice")}</span>
        {event.source && <a href={event.source} target="_blank" rel="noreferrer" className={link}>{t("ui.analysis.calendar.detail.source")}</a>}
        {linksOf(event.key).map(({ to, label }) => <Link key={to} to={to} data-calendar-link className={`${link} font-medium text-foreground`}>{t(label)} →</Link>)}
      </p>
    </div>
  );
}
