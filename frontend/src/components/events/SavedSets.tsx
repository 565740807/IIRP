import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle, Pencil, Play, Table2, Trash2, X } from "lucide-react";
import { askedFrom, stillAt } from "@/lib/askedFrom";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { eventsJson, useEventSets, type EventKind } from "@/lib/events";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { IconButton } from "@/components/ui/icon-button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Part } from "@/components/events/InputParts";
import { PreviewDialog } from "@/components/events/PreviewDialog";
import { requireReferences, requireTickers } from "@/lib/tickerReview";

/**
 * Saved sets of this kind: open one to analyze, rename, edit sessions or delete. ``card``: a block
 * of its own, beside the form.
 */
export function SavedSets({ card = false, kind, n, benchmark, sectorBenchmark, referenceEdit, current, onAnalysis }: {
  card?: boolean; kind: EventKind; n: number; benchmark: string | null; sectorBenchmark: string | null;
  referenceEdit: number; current: string | null; onAnalysis: (id: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const sets = useEventSets(kind);
  const [selected, setSelected] = useState<string | null>(current);
  useEffect(() => setSelected((value) => current ?? value), [current]);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [preview, setPreview] = useState(false);
  const detail = useQuery({
    queryKey: ["event-set", selected],
    enabled: !!selected && preview,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/events/sets/{set_id}", { params: { path: { set_id: selected! } }, signal })),
  });
  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["event-sets", kind] });
    void queryClient.invalidateQueries({ queryKey: ["event-set"] });
  };
  const analyze = useMutation({
    mutationFn: async (id: string) => {
      const saved = queryClient.getQueryData<Schemas["EventSetOutput"]>(["event-set", id])
        ?? sets.data?.items.find(item => item.id === id);
      const path = { params: { path: { set_id: id } } };
      const tickers = saved?.tickers
        ?? (await unwrap(client.GET("/api/v1/events/sets/{set_id}", path))).tickers;
      await requireTickers(queryClient, tickers.join(", "), 1000);
      const references = await requireReferences(queryClient, benchmark, sectorBenchmark);
      const body = { request_id: crypto.randomUUID(), n, ...references };
      return unwrap(client.POST("/api/v1/events/sets/{set_id}/analyses", { ...path, body }));
    },
    onMutate: askedFrom,
    onSuccess: (created, _set, from) => {
      if (stillAt(from)) onAnalysis(created.analysis_id);
    },
  });
  // A corrected, preset or cleared benchmark makes an earlier benchmark error stale.
  useEffect(() => {
    if (!analyze.isPending) analyze.reset();
  }, [benchmark, sectorBenchmark, referenceEdit]);
  const update = useMutation({
    mutationFn: ({ id, ...body }: { id: string; title?: string; text?: string }) =>
      unwrap(client.PUT("/api/v1/events/sets/{set_id}", { params: { path: { set_id: id } }, body: { ...body, language: i18n.language.startsWith("zh") ? "zh" : "en" } })),
    onSuccess: (data, variables) => {
      invalidate();
      queryClient.setQueryData(["event-set", variables.id], data);
      setRenaming(null);
      if (variables.text) {
        setPreview(false);
        analyze.mutate(variables.id);
      }
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(client.DELETE("/api/v1/events/sets/{set_id}", { params: { path: { set_id: id } } })),
    onSuccess: () => {
      setSelected(null);
      invalidate();
    },
  });
  const items = sets.data?.items ?? [];
  const error = sets.error ?? detail.error ?? analyze.error ?? update.error ?? remove.error;
  const Frame = card ? Card : Part;
  return (
    <Frame title={t("ui.events.step.saved", { count: items.length })}>
      {sets.isLoading && <Skeleton className="h-10 w-full" />}
      {sets.data && !items.length && (
        <p className="text-caption text-muted-foreground">{t("ui.events.saved.empty")}</p>
      )}
      <ul data-condition-field="events" aria-label={t("ui.events.step.saved", { count: items.length })}
        className="max-h-80 space-y-1 overflow-y-auto">
        {items.map((item) => {
          const active = item.id === selected;
          return (
            <li key={item.id} data-event-set={item.id} data-selected={active || undefined}
              className={cn("rounded-control", active && "bg-muted")}>
              {renaming === item.id ? (
                <form className="flex gap-1.5 p-1.5" onSubmit={(event) => {
                  event.preventDefault();
                  const title = new FormData(event.currentTarget).get("title")?.toString().trim();
                  if (title) update.mutate({ id: item.id, title });
                }}>
                  <Input name="title" defaultValue={item.title} maxLength={200} autoFocus
                    aria-label={t("ui.events.saved.rename")} className="min-w-0 flex-1" />
                  <Button size="control" type="submit" disabled={update.isPending}>{t("ui.save")}</Button>
                  <IconButton label={t("ui.cancel")} onClick={() => setRenaming(null)}><X /></IconButton>
                </form>
              ) : (
                <Button variant="ghost" aria-expanded={active} onClick={() => setSelected(active ? null : item.id)}
                  className="h-auto min-h-control w-full flex-col items-start gap-0 rounded-control px-2.5 py-1.5 text-left font-normal whitespace-normal">
                  <span className="text-table font-medium [overflow-wrap:anywhere]">{item.title}</span>
                  <span className="text-caption text-muted-foreground [overflow-wrap:anywhere]">
                    {t("ui.events.saved.meta", { tickers: item.tickers.join(", "), count: item.event_count, first: item.first_date?.slice(0, 4), last: item.last_date?.slice(0, 4) })}
                  </span>
                </Button>
              )}
              {active && renaming !== item.id && (
                <div className="flex flex-wrap items-center gap-1.5 px-2.5 pt-0.5 pb-2">
                  <Button size="control" onClick={() => analyze.mutate(item.id)} disabled={analyze.isPending}>
                    {analyze.isPending ? <LoaderCircle className="motion-safe:animate-spin" /> : <Play />}
                    {t("ui.events.saved.analyze", { n })}
                  </Button>
                  <Button size="control" variant="outline" onClick={() => setPreview(true)}>
                    <Table2 />{t("ui.events.saved.events")}
                  </Button>
                  <IconButton label={t("ui.events.saved.rename")} onClick={() => setRenaming(item.id)}><Pencil /></IconButton>
                  <IconButton label={t("ui.events.saved.delete")} className="text-destructive"
                    onClick={() => window.confirm(t("ui.events.saved.delete_confirm", { title: item.title })) && remove.mutate(item.id)}>
                    <Trash2 />
                  </IconButton>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {error && <p role="alert" className="text-table text-destructive">{error.message}</p>}
      {selected && detail.data && (
        <PreviewDialog
          kind={kind}
          open={preview}
          onOpenChange={setPreview}
          title={detail.data.title}
          events={detail.data.events}
          saving={update.isPending}
          error={update.error}
          onSave={(events) => update.mutate({ id: selected, text: eventsJson(events) })}
        />
      )}
    </Frame>
  );
}
