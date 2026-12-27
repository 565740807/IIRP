import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatEt, formatNumber } from "@/lib/format";
import { usePageVisible } from "@/lib/refresh";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { FactList } from "@/components/ui/fact-list";
import { Field } from "@/components/ui/field";
import { ReadState } from "@/components/ui/read-state";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const KEY = ["guest-overview"];
type Overview = Schemas["GuestOverview"];

/** Pausing guests' saving, and clearing what all of them saved, asked twice. */
function Controls({ data }: { data: Overview }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const keep = (fresh: Overview) => queryClient.setQueryData(KEY, fresh);
  const pause = useMutation({
    mutationFn: (paused: boolean) => unwrap(client.PUT("/api/v1/guest/pause", { body: { paused } })),
    onSuccess: keep,
  });
  const clear = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/guest/clear")),
    onSuccess: keep,
    onSettled: () => setAsking(false),
  });
  return (
    <div className="border-t pt-3">
      <Field name={t("ui.guest.owner.pause")} note={t("ui.guest.owner.pause_tip")} error={pause.error?.message}>
        <Switch data-guest-pause checked={data.paused} disabled={pause.isPending} onChecked={(paused) => pause.mutate(paused)} />
      </Field>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {!asking ? (
          <Button size="control" variant="outline" data-guest-clear disabled={data.guests.length === 0}
            onClick={() => setAsking(true)}>{t("ui.guest.owner.clear")}</Button>
        ) : <>
          <span>{t("ui.guest.owner.clear_confirm")}</span>
          <Button size="control" variant="destructive" data-guest-clear-confirm disabled={clear.isPending}
            onClick={() => clear.mutate()}>{t("ui.guest.owner.clear_yes")}</Button>
          <Button size="control" variant="ghost" onClick={() => setAsking(false)}>{t("ui.guest.owner.clear_no")}</Button>
        </>}
        {clear.error && <span role="alert" className="text-destructive">{clear.error.message}</span>}
        {clear.isSuccess && !asking && data.guests.length === 0 && (
          <span role="status" className="text-muted-foreground">{t("ui.guest.owner.cleared")}</span>
        )}
      </div>
    </div>
  );
}

function Guests({ data }: { data: Overview }) {
  const { t } = useTranslation();
  const of = (count: number, limit: number) =>
    t("ui.guest.owner.of", { count: formatNumber(count, 0), limit: formatNumber(limit, 0) });
  return (
    <div className="grid min-w-0 gap-3 text-table">
      <FactList facts={[
        { key: "saved", label: t("ui.guest.owner.saved_now"), value: of(data.guests.length, data.limits.guests) },
        { key: "today", label: t("ui.guest.owner.col.requests"),
          value: `${t("ui.guest.owner.asked_today", { count: data.asked_today })} · ${t("ui.guest.owner.requests_today", { count: data.requests_today })}` },
        { key: "jobs", label: t("ui.guest.owner.jobs"), value: of(data.jobs, data.limits.jobs) },
      ]} />
      {data.guests.length === 0 ? <p className="text-muted-foreground">{t("ui.guest.owner.empty")}</p> : (
        <Table label={t("ui.guest.owner.title")}>
          <TableHeader>
            <TableRow>
              <TableHead name>{t("ui.guest.owner.col.guest")}</TableHead>
              <TableHead>{t("ui.guest.owner.col.started")}</TableHead>
              <TableHead>{t("ui.guest.owner.col.clears")}</TableHead>
              <TableHead numeric>{t("ui.guest.owner.col.requests")}</TableHead>
              <TableHead numeric>{t("ui.guest.owner.col.open")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.guests.map((guest) => (
              <TableRow key={`${guest.label}|${guest.started_at}`} data-guest-row>
                <TableCell name className="font-mono">{guest.label}</TableCell>
                <TableCell className="whitespace-nowrap">{formatEt(guest.started_at)}</TableCell>
                <TableCell className="whitespace-nowrap">{formatEt(guest.expires_at)}</TableCell>
                <TableCell numeric>{of(guest.requests_today, data.limits.daily)}</TableCell>
                <TableCell numeric>{guest.open_requests}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <Controls data={data} />
    </div>
  );
}

/**
 * The guest entry for the owner: how many guests have saved data, when each one's is cleared and
 * how much they asked for, with the pause switch and clearing it all. Counts only; the server
 * gives no content. One line while the entry is off.
 */
export function GuestAccess() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const query = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/guest/overview", { signal })),
    refetchInterval: visible ? 60_000 : false,
  });
  return (
    <Card title={t("ui.guest.owner.title")} info={t("ui.guest.owner.note")}>
      <ReadState read={query}>
        {(data) => <div data-guest-overview>
          {data.enabled ? <Guests data={data} /> : <p className="text-body text-muted-foreground">{t("ui.guest.owner.off")}</p>}
        </div>}
      </ReadState>
    </Card>
  );
}
