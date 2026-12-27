import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatEt, formatNumber } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Details } from "@/components/ui/details";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";

type Action = Schemas["ManagementInput"]["action"];
type State = Schemas["LongPricesOutput"];
const ACTIONS: Action[] = ["all", "year", "half_year", "quarter", "refill"];

/** Series that need a word, opened by their count. */
function Listed({ summary, children }: { summary: string; children: ReactNode }) {
  return (
    <Details summary={summary} className="border-t">
      <div className="pb-2 text-caption break-words text-muted-foreground">{children}</div>
    </Details>
  );
}

function Kept({ data }: { data: State }) {
  const { t } = useTranslation();
  return (
    <>
      <FactList facts={[
        { key: "symbols", label: t("ui.long_prices.symbols"), value: `${formatNumber(data.ready_symbols, 0)} / ${formatNumber(data.active_symbols, 0)} (${t("ui.long_prices.total", { count: data.symbols })})` },
        { key: "bars", label: t("ui.long_prices.bars"), value: formatNumber(data.bars, 0) },
        { key: "range", label: t("ui.long_prices.range"), value: `${data.start_date ?? "—"} – ${data.end_date ?? "—"}` },
        { key: "size", label: t("ui.long_prices.size"), value: t("ui.long_prices.megabytes", { value: formatNumber(data.bytes / 1024 / 1024, 2) }) },
        { key: "updated", label: t("ui.long_prices.updated"), value: formatEt(data.updated_at) },
        { key: "status", label: t("ui.long_prices.status"), value: t(`ui.long_prices.state.${data.status}`) },
      ]} />
      {data.gap_symbols > 0 && (
        <Listed summary={t("ui.long_prices.gaps", { symbols: data.gap_symbols, days: data.gap_days })}>
          {data.gaps.map((row) => <p key={row.symbol}>{row.symbol} · {row.dates.join(", ")} · {t(row.accepted ? "ui.long_prices.gaps_accepted" : "ui.long_prices.gaps_pending")}</p>)}
        </Listed>
      )}
      {data.removed.length > 0 && (
        <Listed summary={t("ui.long_prices.removed_list", { count: data.removed.length })}>
          {data.removed.map((row) => <p key={row.symbol}>{row.symbol} · {t("ui.long_prices.removed", { date: row.removed_on })}</p>)}
        </Listed>
      )}
      {data.silent.length > 0 && (
        <Listed summary={t("ui.long_prices.silent_list", { count: data.silent.length })}>
          {data.silent.map((row) => <p key={row.symbol}>{row.symbol} · {row.last_bar ? t("ui.long_prices.silent_recent", { date: row.last_bar }) : t("ui.long_prices.silent_never")}</p>)}
        </Listed>
      )}
    </>
  );
}

/** The daily bars kept for years: how many and how much, and deleting or filling them, asked twice. */
export function LongPrices() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [action, setAction] = useState<Action | null>(null);
  const query = useQuery({ queryKey: ["long-prices"], queryFn: () => unwrap(client.GET("/api/v1/long-prices")), refetchInterval: 5000 });
  const save = useMutation({
    mutationFn: (selected: Action) => unwrap(client.POST("/api/v1/long-prices/manage", { body: { action: selected, confirmed: true } })),
    onSuccess: () => { setAction(null); void queryClient.invalidateQueries({ queryKey: ["long-prices"] }); },
  });
  // A refusal belongs to the question it was shown in.
  const dismiss = () => { if (!save.isPending) { setAction(null); save.reset(); } };
  const years = query.data?.history_years ?? 10;
  const name = (selected: Action) => t(`ui.long_prices.action.${selected}`, { years });
  return (
    <Card title={t("ui.long_prices.title")} info={t("ui.long_prices.hint", { years })}>
      <ReadState read={query}>{(data) => <Kept data={data} />}</ReadState>
      <div className="flex flex-wrap gap-2 border-t pt-2.5">
        {ACTIONS.map((selected) => (
          <Button key={selected} size="control" variant="outline" onClick={() => setAction(selected)}>{name(selected)}</Button>
        ))}
      </div>
      {save.isSuccess && <p role="status" className="mt-2 text-caption">{t("ui.long_prices.queued")}</p>}
      <Dialog open={action !== null} onOpenChange={(open) => { if (!open) dismiss(); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("ui.long_prices.confirm_title")}</DialogTitle>
            <DialogDescription>
              {t(action === "refill" ? "ui.long_prices.confirm_refill" : "ui.long_prices.confirm_delete", { action: action ? name(action) : "", years })}
            </DialogDescription>
          </DialogHeader>
          {save.error && <p role="alert" className="text-table text-destructive">{save.error.message}</p>}
          <div className="flex justify-end gap-2">
            <Button size="control" variant="outline" disabled={save.isPending} onClick={dismiss}>{t("ui.long_prices.cancel")}</Button>
            <Button size="control" variant={action === "refill" ? "default" : "destructive"} disabled={save.isPending}
              onClick={() => action && save.mutate(action)}>{t("ui.long_prices.confirm")}</Button>
          </div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
