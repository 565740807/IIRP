import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { SESSIONS, sessionLabel, type EventItem } from "@/lib/events";
import { formatDay, formatLocal } from "@/lib/format";
import { tm } from "@/i18n";
import { cn } from "@/lib/utils";
import type { EarningsDateRow, useEarningsDates } from "@/components/events/useEarningsDates";
import { Button } from "@/components/ui/button";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { InfoTip } from "@/components/ui/info";
import { wholeNumber } from "@/components/ui/draft-input";
import { Input, NumberInput } from "@/components/ui/input";
import { SignedValue } from "@/components/ui/signed-value";
import { Select } from "@/components/ui/select";
import { TimeInput } from "@/components/ui/time-input";
import { etDay } from "@/lib/watchlist";

type Props = Pick<ReturnType<typeof useEarningsDates>, "events" | "manualAllowed" | "edit" | "remove">;

/** Where a date comes from, how far its filing has been read and what is doubtful about it. */
function Source({ row }: { row: EarningsDateRow }) {
  const { t } = useTranslation();
  const provider = t(`ui.events.dates.provider.${row.date_source ?? "yahoo"}`);
  const doubt = ["review", "failed"].includes(row.header_status ?? "");
  return (
    <div className="space-y-0.5">
      <p className="flex items-center gap-1">
        {row.source_url ? (
          <Button asChild variant="link" size="control" className="-my-1 px-0 font-normal text-inherit underline">
            <a href={row.source_url} target="_blank" rel="noreferrer">{provider}</a>
          </Button>
        ) : provider}
        {row.source_warning && <InfoTip>{tm(row.source_warning)}</InfoTip>}
      </p>
      {row.header_status && <p className={cn("text-caption", doubt ? "text-doubt" : "text-muted-foreground")}>
        {t(`ui.events.dates.header.${row.header_status}`)}</p>}
      {row.note && <p className="text-caption text-doubt">{tm(row.note)}</p>}
      {row.uncertain && <p className="text-caption text-doubt">{t("ui.events.preview.uncertain")}</p>}
      {row.yahoo_fetched_at && <p className="text-caption text-muted-foreground" title={formatLocal(row.yahoo_fetched_at)}>
        {formatDay(etDay(row.yahoo_fetched_at), { numeric: true })}</p>}
    </div>
  );
}

/** The columns; all of them stay in a narrow window, where the list scrolls sideways. */
function columnsOf(t: TFunction, { edit, remove, manualAllowed }: Omit<Props, "events">):
  ListColumn<EarningsDateRow>[] {
  const column = (id: string, min: number, cell: ListColumn<EarningsDateRow>["cell"],
    more: Partial<ListColumn<EarningsDateRow>> = {}): ListColumn<EarningsDateRow> =>
    ({ id, head: t(`ui.events.dates.${id}`), min, priority: 0, wrap: true, cell, ...more });
  const change = (row: EarningsDateRow, next: Partial<EventItem>) => edit(row.originalKey, next);
  return [
    column("date", 142, (row) => (
      <Input type="date" aria-label={t("ui.events.col.date")} className="w-full"
        disabled={row.date_pending && !manualAllowed(row)} value={row.date_pending ? "" : row.date}
        onChange={({ target }) => change(row, { date: target.value, date_pending: false, announced_at: null })} />
    ), { grow: 0 }),
    column("session", 158, (row) => (
      <div className="space-y-1">
        <Select className="w-full" aria-label={t("ui.events.col.session")}
          disabled={row.timing_pending && !manualAllowed(row)}
          value={row.timing_pending ? "unknown" : row.session}
          options={SESSIONS.map((value) => ({ value, label: sessionLabel(value) }))}
          onValue={(session) => change(row, { session, timing_pending: false, announced_at: null })} />
        {row.timing_pending ? (
          <p className="text-caption text-doubt">{t("ui.events.dates.timing_pending")}</p>
        ) : (
          <span className="flex items-center gap-1.5 text-caption text-muted-foreground">
            <TimeInput aria-label={t("ui.events.dates.time")} hint={t("ui.events.dates.time_format")}
              value={row.announced_at?.slice(11, 16) ?? ""}
              onValue={(value) => change(row, { announced_at: value ? `${row.date}T${value}:00` : null })} />
            {t("ui.events.daily.eastern")}
          </span>
        )}
      </div>
    ), { grow: 0 }),
    column("fiscal", 164, (row) => (
      <div className="flex gap-1.5">
        <NumberInput type="number" aria-label={t("ui.events.dates.fiscal_year")} placeholder="FY" className="w-20"
          value={row.fiscal_year ?? ""} accepts={(value) => !value || wholeNumber(value, 1900, 2999)}
          onValue={(value) => change(row, { fiscal_year: value ? Number(value) : null })} />
        <Select aria-label={t("ui.events.dates.quarter")} value={String(row.fiscal_quarter ?? "")}
          options={[{ value: "", label: "—" }, ...[1, 2, 3, 4].map((q) => ({ value: String(q), label: `Q${q}` }))]}
          onValue={(value) => change(row, { fiscal_quarter: value ? Number(value) : null })} />
      </div>
    ), { grow: 0 }),
    column("eps", 172, (row) => (
      <div className="flex gap-1.5">
        {(["eps_estimate", "eps_actual"] as const).map((key) => (
          <NumberInput key={key} type="number" step="any" aria-label={t(`ui.events.dates.${key}`)}
            title={t(`ui.events.dates.${key}`)} className="w-20" value={row.earnings?.[key] ?? ""}
            accepts={(value) => Number.isFinite(Number(value))}
            onValue={(value) => change(row, { earnings: { [key]: value ? Number(value) : null } })} />
        ))}
      </div>
    ), { grow: 0 }),
    column("surprise", 76, (row) => <SignedValue plain value={row.eps_surprise} />, { numeric: true, grow: 0 }),
    column("source", 170, (row) => <Source row={row} />, { grow: 2 }),
    column("remove", 72, (row) => (
      <Button variant="ghost" size="control" className="px-2" disabled={row.timing_pending && !manualAllowed(row)}
        onClick={() => remove(row.originalKey)}>{t("ui.events.dates.remove")}</Button>
    ), { grow: 0, head: <span className="sr-only">{t("ui.events.dates.remove")}</span> }),
  ];
}

/** The dates found, each field open to a correction until its filing is being read. */
export function EarningsDateList({ events, manualAllowed, edit, remove }: Props) {
  const { t, i18n } = useTranslation();
  const columns = useMemo(() => columnsOf(t, { edit, remove, manualAllowed }),
    [t, i18n.language, edit, remove, manualAllowed]);
  return (
    // At least a few rows high in a low window, where the whole view scrolls.
    <div data-testid="earnings-date-list" className="flex min-h-60 flex-1 [--list-ground:var(--popover)]">
      <DataList label={t("ui.events.dates.title")} rows={events} rowId={(row) => row.originalKey} columns={columns} />
    </div>
  );
}
