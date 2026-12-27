import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { ExternalLink, Sparkles } from "lucide-react";
import { tm } from "@/i18n";
import { fiscalLabel, type EventContextItem, type EventResult, type EventRow } from "@/lib/events";
import { formatDay } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Change } from "@/components/events/eventColumns";
import { Button } from "@/components/ui/button";
import { focusStyle } from "@/components/ui/control";
import { Tag } from "@/components/ui/tag";

/** Background and expectations come from the pasted AI answer; every view of them says so. */
export function AiNote({ className }: { className?: string }) {
  const { t } = useTranslation();
  return (
    <p className={cn("flex items-center gap-1 text-caption text-muted-foreground", className)}>
      <Sparkles className="size-3.5 shrink-0" aria-hidden />{t("ui.events.ai_unverified")}
    </p>
  );
}

export function MajorTag({ className }: { className?: string }) {
  const { t } = useTranslation();
  return <Tag tone="strong" className={className}>{t("ui.events.context.major")}</Tag>;
}

function host(url: string) {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

/** One background item: date, category, title, summary and the source link (new window). */
function ContextEntry({ item }: { item: EventContextItem }) {
  const { t } = useTranslation();
  return (
    <div className="min-w-0 space-y-0.5 py-2">
      <p className="flex flex-wrap items-center gap-1.5 text-caption text-muted-foreground">
        <span className="tabular-nums">{formatDay(item.date)}</span>
        <Tag>{t(`ui.events.category.${item.category}`)}</Tag>
        {item.major && <MajorTag />}
      </p>
      <p className="text-table font-medium wrap-break-word">{item.title}</p>
      {item.summary && <p className="text-table text-muted-foreground wrap-break-word">{item.summary}</p>}
      {(item.source || item.url) && (
        <p className="text-caption text-muted-foreground">
          {item.url ? (
            <a href={item.url} target="_blank" rel="noopener noreferrer"
              className={cn("inline-flex min-h-control items-center gap-1 rounded-control underline underline-offset-2 hover:text-foreground", focusStyle)}>
              {item.source || host(item.url)}<ExternalLink className="size-3" aria-hidden />
            </a>
          ) : item.source}
        </p>
      )}
    </div>
  );
}

const byDate = (a: { date: string }, b: { date: string }) => a.date.localeCompare(b.date);

/** The background of one event, in date order. */
export function ContextList({ items }: { items: EventContextItem[] }) {
  const sorted = useMemo(() => [...items].sort(byDate), [items]);
  return <ul className="divide-y">{sorted.map((item, index) => <li key={`${item.date}-${index}`}><ContextEntry item={item} /></li>)}</ul>;
}

/** What is known around an event: the doubt the AI flagged, major news near it, its background. */
export function RowContext({ row }: { row: EventRow }) {
  const { t } = useTranslation();
  if (!row.context.length && !row.uncertain && !row.macro_events.length) return null;
  return (
    <div className="space-y-2">
      {row.uncertain && (
        <p className="text-table text-doubt">{[t("ui.events.preview.uncertain"), row.note && tm(row.note)].filter(Boolean).join(" · ")}</p>
      )}
      {row.macro_events.length > 0 && (
        <p className="text-table font-medium">{t("ui.events.macro.near", { count: row.macro_events.length, sessions: row.macro_window?.sessions ?? 2 })}</p>
      )}
      {row.context.length > 0 && (
        <section>
          <h4 className="text-table font-semibold">{t("ui.events.context.title", { count: row.context.length })}</h4>
          <ContextList items={row.context} />
          <AiNote />
        </section>
      )}
    </div>
  );
}

type TimelineEntry =
  | { kind: "event"; date: string; row: EventRow }
  | { kind: "context"; date: string; item: EventContextItem };

/** Every event of one ticker and all their background, in one column, the latest first. */
export function Timeline({ result, selected, onSelect }: { result: EventResult; selected: string | null; onSelect: (id: string) => void }) {
  const { t } = useTranslation();
  const entries = useMemo(() => {
    const seen = new Set<string>();
    const list: TimelineEntry[] = result.rows.map((row) => ({ kind: "event", date: row.date, row }));
    for (const item of result.rows.flatMap((row) => row.context)) {
      const key = `${item.date}|${item.title}`;
      if (!seen.has(key)) list.push({ kind: "context", date: item.date, item });
      seen.add(key);
    }
    // An event comes after the background of its day, so before it here.
    return list.sort((a, b) => byDate(b, a) || (a.kind === "event" ? 0 : 1) - (b.kind === "event" ? 0 : 1));
  }, [result]);
  return <>
    <div className="max-h-dvh overflow-y-auto pl-1.5 [scrollbar-width:thin]"><ol data-event-timeline className="border-l pl-4">
      {entries.map((entry, index) => (
        <li key={index} className="relative">
          <span aria-hidden className={cn("absolute top-3.5 -left-5 size-2 rounded-full border border-foreground",
            entry.kind === "event" ? "bg-primary" : "bg-card")} />
          {entry.kind === "context" ? <ContextEntry item={entry.item} /> : (
            <Button variant="ghost" size="control" onClick={() => onSelect(entry.row.id)} aria-pressed={selected === entry.row.id}
              className="h-auto min-h-control w-full flex-wrap justify-start gap-x-2 px-2 py-1 font-normal aria-pressed:bg-accent">
              <span className="text-caption text-muted-foreground tabular-nums">{formatDay(entry.row.date)}</span>
              <span className="font-semibold">{entry.row.name}</span>
              <span className="text-caption text-muted-foreground">{fiscalLabel(entry.row)}</span>
              <span>{t("ui.events.window.reaction")} <Change value={entry.row.windows.reaction?.value} digits={2} /></span>
              {entry.row.uncertain && <Tag tone="doubt">{t("ui.events.preview.uncertain")}</Tag>}
            </Button>
          )}
        </li>
      ))}
    </ol></div>
    <AiNote className="mt-2" />
  </>;
}
