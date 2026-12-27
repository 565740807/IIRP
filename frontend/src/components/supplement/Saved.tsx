import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle, Trash2 } from "lucide-react";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatLocal } from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  ROW_STATES, rowCounts, rowLabel, rowTone, type IndexRowState, type Kind, type RowState, type SavedRow,
} from "@/lib/supplement";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { FilterRow } from "@/components/ui/filter-row";
import { useListColumns } from "@/components/ui/list-columns";
import { ReadState } from "@/components/ui/read-state";
import { SourceLink, Status, amount } from "./parts";

type Import = Schemas["SupplementImportOutput"];
type RowStatus = RowState | IndexRowState;
/** Two cards beside each other where there is room. */
export const PAIR = "grid min-w-0 grid-cols-[repeat(auto-fit,minmax(min(22rem,100%),1fr))] gap-blocks";

/** Saved changes alter the gaps, the rows and the imports; all three are read again. */
export function useSupplementRefresh() {
  const queryClient = useQueryClient();
  return () => {
    // The filled prompt too: saved items leave the open status and so the next batch.
    for (const key of ["supplement-gaps", "supplement-rows", "supplement-imports", "supplement-index-gaps", "supplement-index-rows",
      "supplement-filled"])
      void queryClient.invalidateQueries({ queryKey: [key] });
  };
}

/** The texts of one import: its kind and language, what it holds and what deleting it removes. */
export type ImportTexts = { language: (item: Import) => string; rows: (item: Import) => string; body: (item: Import) => string };

export function Imports({ kind, imports, texts }: { kind: Kind; imports: UseQueryResult<Import[]>; texts: ImportTexts }) {
  const { t } = useTranslation();
  const refresh = useSupplementRefresh();
  const [asked, setAsked] = useState<Import | null>(null);
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(client.DELETE("/api/v1/supplements/{kind}/imports/{import_id}", {
      params: { path: { kind, import_id: id } },
    })),
    onSuccess: () => { setAsked(null); refresh(); },
  });
  return (
    <Card title={t("ui.supplement.saved.imports")}>
      <ReadState read={imports} empty={(data) => !data.length && { title: t("ui.supplement.saved.no_imports") }}>
        {(data) => (
          <ul className="-my-2 divide-y">
            {data.map((item) => (
              <li key={item.id} data-import={item.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                <div className="min-w-0 flex-[1_1_14rem] text-caption text-muted-foreground tabular-nums">
                  <p className="text-body font-semibold text-foreground">{formatLocal(item.created_at)}</p>
                  <p className="text-foreground">{texts.language(item)}</p>
                  <p>{t("ui.supplement.saved.import_counts", {
                    new: item.counts.new ?? 0, same: item.counts.same ?? 0,
                    conflict: item.counts.conflict ?? 0, rejected: item.counts.rejected ?? 0,
                  })}</p>
                  <p>{texts.rows(item)}</p>
                </div>
                <Button size="control" variant="ghost" onClick={() => setAsked(item)}>
                  <Trash2 />{t("ui.supplement.saved.delete_import")}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </ReadState>
      <Dialog open={!!asked} onOpenChange={(open) => { if (!open) { setAsked(null); remove.reset(); } }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("ui.supplement.saved.delete_title")}</DialogTitle>
            <DialogDescription>
              {asked && texts.body(asked)}
            </DialogDescription>
          </DialogHeader>
          {remove.error && <p role="alert" className="text-table text-destructive">{remove.error.message}</p>}
          <DialogFooter>
            <Button size="control" variant="outline" onClick={() => setAsked(null)}>{t("ui.cancel")}</Button>
            <Button size="control" variant="destructive" disabled={remove.isPending} onClick={() => asked && remove.mutate(asked.id)}>
              {remove.isPending && <LoaderCircle className="motion-safe:animate-spin" />}
              {t("ui.supplement.saved.delete_confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

/** Gaps a saved "none" range covers: the AI found that nothing was paid then. */
function ConfirmedNone({ gaps }: { gaps: Schemas["DividendGap"][] }) {
  const { t } = useTranslation();
  const confirmed = gaps.filter((gap) => gap.status === "confirmed_none");
  return (
    <Card title={t("ui.supplement.saved.confirmed_none")}>
      {!confirmed.length && <p className="py-4 text-center text-body text-muted-foreground">{t("ui.supplement.saved.no_confirmed")}</p>}
      <ul className="divide-y text-table">
        {confirmed.map((gap) => (
          <li key={gap.id} data-confirmed={gap.id} className="flex flex-wrap items-baseline gap-x-2 py-1.5">
            <span className="font-semibold">{gap.symbol}</span>
            <span className="tabular-nums">{t("ui.supplement.saved.between", { after: gap.after, before: gap.before })}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-caption text-muted-foreground">{t("ui.supplement.saved.confirmed_note")}</p>
    </Card>
  );
}

/** Turn one saved row off or on, or delete it after asking. */
export function RowActions({ kind, id, enabled, confirm }: { kind: Kind; id: string; enabled: boolean; confirm: string }) {
  const { t } = useTranslation();
  const refresh = useSupplementRefresh();
  const params = { path: { row_id: id } };
  const change = useMutation({
    mutationFn: (next: boolean | null) => {
      if (kind === "index_dates") {
        return next === null ? unwrap(client.DELETE("/api/v1/supplements/index_dates/rows/{row_id}", { params }))
          : unwrap(client.PATCH("/api/v1/supplements/index_dates/rows/{row_id}", { params, body: { enabled: next } }));
      }
      return next === null ? unwrap(client.DELETE("/api/v1/supplements/dividends/rows/{row_id}", { params }))
        : unwrap(client.PATCH("/api/v1/supplements/dividends/rows/{row_id}", { params, body: { enabled: next } }));
    },
    onSuccess: refresh,
  });
  return (
    <div className="flex flex-wrap items-center gap-1">
      <Button size="control" variant="outline" disabled={change.isPending} onClick={() => change.mutate(!enabled)}>
        {t(enabled ? "ui.supplement.saved.turn_off" : "ui.supplement.saved.turn_on")}
      </Button>
      <Button size="control" variant="ghost" disabled={change.isPending}
        onClick={() => window.confirm(confirm) && change.mutate(null)}>
        {t("ui.supplement.saved.delete_row")}
      </Button>
      {change.error && <span role="alert" className="block text-caption text-destructive">{change.error.message}</span>}
    </div>
  );
}

/** What is saved from one kind's answers, filtered by whether it counts. Rows that do not are gray. */
export function SavedRows<T extends { id: string; state: string; uncertain: boolean }>({ name, title, query, states, columns: own }: {
  name: string; title: string; states: readonly RowStatus[]; columns: readonly ListColumn<T>[];
  query: UseQueryResult<{ rows: T[]; counts: Partial<Record<RowStatus, number>> }>;
}) {
  const { t } = useTranslation();
  const [state, setState] = useState<RowStatus | "all">("all");
  const { columns, settings } = useListColumns(name, own, true);
  const rows = query.data?.rows;
  const listed = useMemo(() => rows?.filter((row) => state === "all" || row.state === state) ?? [], [rows, state]);
  return (
    <Card title={title}>
      <div className="grid min-w-0 gap-2.5">
        {query.data && (
          <FilterRow label={t("ui.supplement.saved.filter")} end={settings} facets={[
            { state: "all" as const, count: undefined }, ...rowCounts(query.data.counts, states)].map((item) => (
              <Chip key={item.state} label={item.state === "all" ? t("ui.supplement.saved.all") : t(rowLabel(item.state))} count={item.count}
                pressed={state === item.state} onClick={() => setState(state === item.state ? "all" : item.state)} />
            ))} />
        )}
        <ReadState read={query} skeleton="list">
          {() => <DataList label={title} rows={listed} rowId={idOf} columns={columns} dense height="page"
            rowClass={(row) => cn(row.uncertain && "bg-doubt-soft", row.state !== "used" && "text-muted-foreground")}
            empty={<p className="py-6 text-center text-body text-muted-foreground">{t("ui.supplement.saved.no_rows")}</p>} />}
        </ReadState>
      </div>
    </Card>
  );
}
const idOf = (row: { id: string }) => row.id;

function DividendRows() {
  const { t } = useTranslation();
  const rows = useQuery({
    queryKey: ["supplement-rows"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/dividends/rows", { signal })),
  });
  const columns = useMemo((): ListColumn<SavedRow>[] => [
    { id: "ticker", head: t("ui.supplement.col.ticker"), min: 60, cell: (row) => <span className="font-semibold">{row.symbol}</span> },
    { id: "status", head: t("ui.supplement.col.status"), min: 150, priority: 0, wrap: true,
      cell: (row) => <span data-state={row.state}><Status tone={rowTone(row.state)} uncertain={row.uncertain}>{t(rowLabel(row.state))}</Status></span> },
    { id: "ex_date", head: t("ui.supplement.col.ex_date"), min: 84, priority: 0, cell: (row) => row.ex_date },
    { id: "amount", head: t("ui.supplement.col.amount"), min: 84, numeric: true, priority: 2, cell: (row) => amount(row.amount) },
    { id: "currency", head: t("ui.supplement.col.currency"), min: 48, priority: 5, cell: (row) => row.currency },
    { id: "adjusted", head: t("ui.supplement.col.adjusted"), min: 76, numeric: true, priority: 1, cell: (row) => amount(row.adjusted_amount) },
    { id: "kind", head: t("ui.supplement.col.kind"), min: 64, priority: 5, cell: (row) => t(`ui.supplement.kind.${row.kind}`) },
    { id: "source", head: t("ui.supplement.col.source"), min: 110, priority: 3, cell: (row) => <SourceLink source={row.source} url={row.url} /> },
    { id: "note", head: t("ui.supplement.col.note"), min: 110, priority: 4, cell: (row) => row.note },
    { id: "actions", label: t("ui.supplement.col.actions"), head: <span className="sr-only">{t("ui.supplement.col.actions")}</span>,
      min: 136, priority: 0, wrap: true, cell: (row) => <RowActions kind="dividends" id={row.id} enabled={row.enabled}
        confirm={t("ui.supplement.saved.delete_row_confirm", { ticker: row.symbol, date: row.ex_date })} /> },
  ], [t]);
  return <SavedRows name="supplement.rows" title={t("ui.supplement.saved.rows")} query={rows} states={ROW_STATES} columns={columns} />;
}

/** The imports of one kind, read once for the saved view. */
export function useImports(kind: Kind) {
  return useQuery({
    queryKey: ["supplement-imports", kind],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/{kind}/imports", {
      params: { path: { kind } }, signal,
    })),
  });
}

/** Everything saved from the AI's dividend answers: whole imports, confirmed ranges and each row. */
export function SavedView({ gaps }: { gaps: Schemas["DividendGap"][] }) {
  const { t } = useTranslation();
  const imports = useImports("dividends");
  const texts: ImportTexts = {
    language: (item) => t(`ui.supplement.saved.language_${item.language === "en" ? "en" : "zh"}`),
    rows: (item) => t("ui.supplement.saved.import_rows", {
      rows: item.rows.dividend_supplement ?? 0, none: item.rows.supplement_none ?? 0,
    }),
    body: (item) => t("ui.supplement.saved.delete_body", {
      time: formatLocal(item.created_at), rows: item.rows.dividend_supplement ?? 0,
      none: item.rows.supplement_none ?? 0,
    }),
  };
  return <>
    <div className={PAIR}>
      <Imports kind="dividends" imports={imports} texts={texts} />
      <ConfirmedNone gaps={gaps} />
    </div>
    <DividendRows />
  </>;
}
